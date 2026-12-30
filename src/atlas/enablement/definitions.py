"""Service definitions — declarative assessment metadata (spec Section 4).

One `ServiceDefinition` per service; adding a service is adding a definition,
not an engine change. The `plan` callable stays None in the read-only half —
the plan builder ships separately for review.

Cost honesty: these services bill on usage, not on being switched on. A cost
estimator returns a range WITH ITS BASIS STATED, computed from real Price List
rates and graph counts — or None, in which case the UI shows `cost_model`
prose and the docs link. Never an invented number.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from atlas.ai.pricing import PricingService


class FormField(BaseModel):
    key: str
    label: str
    kind: Literal["text", "select", "checkbox"]
    help: str
    required: bool = True
    default: str | bool | None = None
    options: list[str] = Field(default_factory=list)


class RegionCounts(BaseModel):
    """What actually lives in a region, per the latest graph."""

    total: int = 0
    compute_data: int = 0  # running instances, DBs, functions, volumes, buckets…
    scaffolding: int = 0  # VPCs, subnets, SGs, route tables…
    running_instances: int = 0


class CostEstimate(BaseModel):
    low_usd: float
    high_usd: float
    basis: str  # the arithmetic, spelled out


class PlannedCall(BaseModel):
    """One exact AWS call a plan will make — fully rendered, human-readable
    (spec 5.1). `idempotent` marks calls where an "already exists" error is
    benign (service-linked roles) rather than a failure."""

    service: str  # boto3 client name
    action: str  # boto3 method name, e.g. "create_detector"
    params: dict[str, Any] = Field(default_factory=dict)
    description: str
    idempotent: bool = False


CostEstimator = Callable[[PricingService, str, RegionCounts], Awaitable[CostEstimate | None]]


class ServiceDefinition(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    key: str
    display_name: str
    impact_if_enabled: str
    risk_if_not_enabled: str
    cost_model: str  # prose describing HOW it bills
    cost_estimate: CostEstimator | None = None
    depends_on: list[str] = Field(default_factory=list)
    fields: list[FormField] = Field(default_factory=list)
    # (field values, region, account_id) -> the exact calls; account_id is an
    # addition to the spec signature — Config's recorder needs the SLR ARN
    plan: Callable[[dict[str, Any], str, str], list[PlannedCall]] | None = None
    docs_url: str


# --- cost estimators ----------------------------------------------------------


async def _config_estimate(
    pricing: PricingService, region: str, counts: RegionCounts
) -> CostEstimate | None:
    """AWS Config bills per configuration item recorded. The per-item rate is in
    the Price List; the change rate is not knowable from a static graph, so the
    range states its assumption instead of pretending precision."""
    if counts.total == 0:
        return None
    rate = await _rate_by_usagetype(pricing, "AWSConfig", region, "ConfigurationItemRecorded")
    if rate is None:
        return None
    low = round(counts.total * rate * 2, 2)  # ~2 recorded changes per resource
    high = round(counts.total * rate * 20, 2)  # ~20 changes per resource
    return CostEstimate(
        low_usd=low,
        high_usd=high,
        basis=(
            f"{counts.total} resources in this region x ${rate}/configuration item "
            f"x an assumed 2-20 recorded changes each per month; initial recording "
            f"adds ~${round(counts.total * rate, 2)} once"
        ),
    )


async def _guardduty_estimate(
    pricing: PricingService, region: str, counts: RegionCounts
) -> CostEstimate | None:
    """GuardDuty bills per GB of VPC flow logs / DNS logs analyzed plus per
    CloudTrail event volume. Only the flow-log leg has a graph-stated basis
    (running instances); the estimate says exactly that."""
    if counts.running_instances == 0:
        return None
    # "Paid Data Events Processed" = the per-GB leg (VPC flow logs / DNS logs)
    rate = await _rate_by_usagetype(pricing, "AmazonGuardDuty", region, "PaidEventsAnalyzed-Bytes")
    if rate is None:
        return None
    low = round(counts.running_instances * 1 * rate, 2)  # ~1 GB flow logs / instance
    high = round(counts.running_instances * 10 * rate, 2)  # ~10 GB / instance
    return CostEstimate(
        low_usd=low,
        high_usd=high,
        basis=(
            f"{counts.running_instances} running instance(s) x an assumed 1-10 GB "
            f"of VPC flow logs each per month x ${rate}/GB analyzed; the "
            f"CloudTrail-event component depends on API volume and is not included"
        ),
    )


async def _rate_by_usagetype(
    pricing: PricingService, service_code: str, region: str, usagetype_suffix: str
) -> float | None:
    """First on-demand USD rate whose usagetype ends with the suffix (usagetypes
    carry regional prefixes like `EUW1-`, so TERM_MATCH can't target them)."""
    try:
        results = await pricing.search(service_code, region, {}, limit=100)
    except Exception:
        return None
    for result in results:
        usagetype = result.attributes.get("usagetype", "")
        if usagetype.endswith(usagetype_suffix):
            return result.price_usd
    return None


# --- plan builders (write half, spec 5.1) ---------------------------------------
# Pure functions: (field values, region, account_id) -> exact calls. They never
# touch AWS — validation and permission checks happen in planner.py.


def _plan_guardduty(fields: dict[str, Any], region: str, account_id: str) -> list[PlannedCall]:
    freq = str(fields.get("finding_publishing_frequency") or "SIX_HOURS")
    return [
        PlannedCall(
            service="guardduty",
            action="create_detector",
            params={"Enable": True, "FindingPublishingFrequency": freq},
            description=f"Create a GuardDuty detector with {freq.replace('_', '-').lower()} "
                        "finding frequency",
        ),
    ]


def _plan_config(fields: dict[str, Any], region: str, account_id: str) -> list[PlannedCall]:
    slr_arn = (
        f"arn:aws:iam::{account_id}:role/aws-service-role/"
        "config.amazonaws.com/AWSServiceRoleForConfig"
    )
    bucket = str(fields.get("bucket_name") or "")
    return [
        PlannedCall(
            service="iam",
            action="create_service_linked_role",
            params={"AWSServiceName": "config.amazonaws.com"},
            description="Create the AWS Config service-linked role "
                        "(pruned from the plan when it already exists)",
            idempotent=True,
        ),
        PlannedCall(
            service="config",
            action="put_configuration_recorder",
            params={"ConfigurationRecorder": {
                "name": "default",
                "roleARN": slr_arn,
                "recordingGroup": {
                    "allSupported": True,
                    "includeGlobalResourceTypes": bool(
                        fields.get("include_global_resources", True)
                    ),
                },
            }},
            description="Create recorder 'default' recording all resource types",
            idempotent=True,
        ),
        PlannedCall(
            service="config",
            action="put_delivery_channel",
            params={"DeliveryChannel": {"name": "default", "s3BucketName": bucket}},
            description=f"Deliver configuration snapshots to s3://{bucket}",
            idempotent=True,
        ),
        PlannedCall(
            service="config",
            action="start_configuration_recorder",
            params={"ConfigurationRecorderName": "default"},
            description="Start the configuration recorder",
            idempotent=True,
        ),
    ]


def _plan_cloudtrail(fields: dict[str, Any], region: str, account_id: str) -> list[PlannedCall]:
    name = str(fields.get("trail_name") or "atlas-trail")
    bucket = str(fields.get("bucket_name") or "")
    return [
        PlannedCall(
            service="cloudtrail",
            action="create_trail",
            params={
                "Name": name,
                "S3BucketName": bucket,
                "IsMultiRegionTrail": bool(fields.get("multi_region", True)),
                "EnableLogFileValidation": bool(fields.get("log_file_validation", True)),
            },
            description=f"Create trail {name} delivering to s3://{bucket}",
        ),
        PlannedCall(
            service="cloudtrail",
            action="start_logging",
            params={"Name": name},
            description=f"Start logging on trail {name}",
            idempotent=True,
        ),
    ]


def _plan_securityhub(fields: dict[str, Any], region: str, account_id: str) -> list[PlannedCall]:
    default_standards = bool(fields.get("enable_default_standards", True))
    return [
        PlannedCall(
            service="securityhub",
            action="enable_security_hub",
            params={"EnableDefaultStandards": default_standards},
            description="Enable Security Hub"
                        + (" with the default standards" if default_standards else ""),
        ),
    ]


def _plan_inspector(fields: dict[str, Any], region: str, account_id: str) -> list[PlannedCall]:
    resource_types = [
        rtype
        for flag, rtype in (("scan_ec2", "EC2"), ("scan_ecr", "ECR"), ("scan_lambda", "LAMBDA"))
        if bool(fields.get(flag, True))
    ]
    return [
        PlannedCall(
            service="inspector2",
            action="enable",
            params={"accountIds": [account_id], "resourceTypes": resource_types},
            description=f"Enable Inspector scanning for {', '.join(resource_types)}",
            idempotent=True,
        ),
    ]


def _plan_access_analyzer(
    fields: dict[str, Any], region: str, account_id: str
) -> list[PlannedCall]:
    name = str(fields.get("analyzer_name") or "atlas-account-analyzer")
    return [
        PlannedCall(
            service="accessanalyzer",
            action="create_analyzer",
            params={"analyzerName": name, "type": "ACCOUNT"},
            description=f"Create account-scope analyzer {name}",
        ),
    ]


# --- the six definitions --------------------------------------------------------


DEFINITIONS: dict[str, ServiceDefinition] = {
    d.key: d
    for d in (
        ServiceDefinition(
            key="guardduty",
            display_name="GuardDuty",
            impact_if_enabled=(
                "Continuous threat detection over CloudTrail events, VPC flow logs and "
                "DNS logs — findings for credential exfiltration, crypto-mining, and "
                "anomalous API activity with no agents to deploy."
            ),
            risk_if_not_enabled=(
                "Compromised credentials or instances in this region operate unobserved; "
                "crypto-mining in unused regions is the classic undetected pattern."
            ),
            cost_model=(
                "Usage-based: per million CloudTrail events analyzed plus per GB of VPC "
                "flow logs and DNS logs, with volume discounts. A 30-day free trial "
                "applies per region."
            ),
            cost_estimate=_guardduty_estimate,
            plan=_plan_guardduty,
            fields=[
                FormField(
                    key="finding_publishing_frequency",
                    label="Finding publishing frequency",
                    kind="select",
                    help=(
                        "How often updated findings are exported. Six hours is the "
                        "conservative default; 15 minutes raises EventBridge traffic."
                    ),
                    default="SIX_HOURS",
                    options=["SIX_HOURS", "ONE_HOUR", "FIFTEEN_MINUTES"],
                ),
            ],
            docs_url="https://aws.amazon.com/guardduty/pricing/",
        ),
        ServiceDefinition(
            key="config",
            display_name="AWS Config",
            impact_if_enabled=(
                "Records every resource configuration change as versioned history — "
                "the audit trail for \"what changed and when\", and the substrate for "
                "compliance rules."
            ),
            risk_if_not_enabled=(
                "No configuration history: after an incident there is no record of what "
                "a resource looked like before, and drift goes undetected."
            ),
            cost_model=(
                "Usage-based: per configuration item recorded (only when resources "
                "change), plus per rule evaluation if rules are added later."
            ),
            cost_estimate=_config_estimate,
            plan=_plan_config,
            fields=[
                FormField(
                    key="bucket_name",
                    label="Delivery S3 bucket",
                    kind="text",
                    help=(
                        "An EXISTING bucket for configuration snapshots. ATLAS never "
                        "creates buckets — the plan validates it and hands you the CLI "
                        "if the bucket or its policy is missing."
                    ),
                ),
                FormField(
                    key="include_global_resources",
                    label="Record global resources (IAM)",
                    kind="checkbox",
                    help="Record IAM and other global resource types in this region.",
                    default=True,
                ),
            ],
            docs_url="https://aws.amazon.com/config/pricing/",
        ),
        ServiceDefinition(
            key="cloudtrail",
            display_name="CloudTrail",
            impact_if_enabled=(
                "An immutable log of every management API call — who did what, from "
                "where, when. The first thing any investigation reaches for."
            ),
            risk_if_not_enabled=(
                "API activity in this region is unrecorded; a breach investigation "
                "starts blind and compliance frameworks fail immediately."
            ),
            cost_model=(
                "The first copy of management events in every region is free; the trail "
                "itself bills only S3 storage for delivered logs (data events, if ever "
                "enabled, bill per 100k events)."
            ),
            plan=_plan_cloudtrail,
            fields=[
                FormField(
                    key="trail_name",
                    label="Trail name",
                    kind="text",
                    help="Name for the new trail.",
                    default="atlas-trail",
                ),
                FormField(
                    key="bucket_name",
                    label="Log S3 bucket",
                    kind="text",
                    help=(
                        "An EXISTING bucket with a CloudTrail delivery policy. ATLAS "
                        "never creates buckets or writes bucket policies — the plan "
                        "validates and gives you the exact policy JSON if missing."
                    ),
                ),
                FormField(
                    key="multi_region",
                    label="Multi-region trail",
                    kind="checkbox",
                    help="One trail covering every region — the recommended shape.",
                    default=True,
                ),
                FormField(
                    key="log_file_validation",
                    label="Log file validation",
                    kind="checkbox",
                    help="Tamper-evident digest files. No cost; leave on.",
                    default=True,
                ),
            ],
            docs_url="https://aws.amazon.com/cloudtrail/pricing/",
        ),
        ServiceDefinition(
            key="securityhub",
            display_name="Security Hub",
            impact_if_enabled=(
                "Aggregates findings from GuardDuty, Inspector, Config and partners "
                "into one place, and scores the account against standards like AWS "
                "Foundational Security Best Practices."
            ),
            risk_if_not_enabled=(
                "Findings stay scattered per service and per region; nobody sees the "
                "account-level security posture."
            ),
            cost_model=(
                "Usage-based: per security check per month plus per 10k finding "
                "ingestion events; standards checks dominate the bill."
            ),
            depends_on=["config"],
            plan=_plan_securityhub,
            fields=[
                FormField(
                    key="enable_default_standards",
                    label="Enable default standards",
                    kind="checkbox",
                    help=(
                        "Subscribe to AWS Foundational Security Best Practices at "
                        "enablement. Recommended; each check bills per month."
                    ),
                    default=True,
                ),
            ],
            docs_url="https://aws.amazon.com/security-hub/pricing/",
        ),
        ServiceDefinition(
            key="inspector",
            display_name="Inspector",
            impact_if_enabled=(
                "Continuous vulnerability scanning of EC2 instances, ECR images and "
                "Lambda functions — CVEs and unintended network exposure, ranked by a "
                "risk score."
            ),
            risk_if_not_enabled=(
                "Unpatched CVEs on instances and images go unnoticed until someone "
                "else finds them."
            ),
            cost_model=(
                "Usage-based: per EC2 instance scanned per month, per ECR image "
                "scanned, per Lambda function — prorated by coverage time. 15-day "
                "free trial per region."
            ),
            plan=_plan_inspector,
            fields=[
                FormField(
                    key="scan_ec2", label="Scan EC2 instances", kind="checkbox",
                    help="SSM-based agentless scanning of running instances.",
                    default=True,
                ),
                FormField(
                    key="scan_ecr", label="Scan ECR images", kind="checkbox",
                    help="Scan container images on push and continuously.",
                    default=True,
                ),
                FormField(
                    key="scan_lambda", label="Scan Lambda functions", kind="checkbox",
                    help="Scan function code and dependencies for CVEs.",
                    default=True,
                ),
            ],
            docs_url="https://aws.amazon.com/inspector/pricing/",
        ),
        ServiceDefinition(
            key="access_analyzer",
            display_name="IAM Access Analyzer",
            impact_if_enabled=(
                "Flags every resource policy that grants access outside the account — "
                "public buckets, cross-account roles, shared KMS keys — using provable "
                "reasoning, not pattern matching."
            ),
            risk_if_not_enabled=(
                "Unintended external access to buckets, roles or keys stays invisible "
                "until it is exploited."
            ),
            cost_model=(
                "External access analysis is free. (Unused-access analysis, a separate "
                "paid tier, is not part of this enablement.)"
            ),
            plan=_plan_access_analyzer,
            fields=[
                FormField(
                    key="analyzer_name",
                    label="Analyzer name",
                    kind="text",
                    help="Name for the account-scope analyzer.",
                    default="atlas-account-analyzer",
                ),
            ],
            docs_url="https://aws.amazon.com/iam/access-analyzer/",
        ),
    )
}
