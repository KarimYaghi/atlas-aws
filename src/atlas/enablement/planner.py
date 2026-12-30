"""Plan builder (spec 5.1, 5.3, 5.4). ZERO mutating AWS calls — asserted by test.

There is no "dry run" (AWS has none for these APIs); this is a terraform-style
plan: the exact calls, rendered for a human, plus an iam:SimulatePrincipalPolicy
pre-check that proves the enablement role can make them. Prerequisites that need
real infrastructure (S3 buckets, bucket policies) are the human's job — a failed
validation returns the exact CLI and policy JSON instead of creating the plan.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.aws.sessions import BOTO_CONFIG
from atlas.core.registry import Account
from atlas.db.models import EnablementPlanRow
from atlas.enablement.definitions import DEFINITIONS, PlannedCall
from atlas.enablement.probes import PROBES, ProbeResult
from atlas.logging import get_logger

log = get_logger(__name__)

PLAN_TTL = timedelta(minutes=10)

# boto3 client name -> IAM action prefix
_IAM_PREFIX = {
    "guardduty": "guardduty",
    "config": "config",
    "cloudtrail": "cloudtrail",
    "securityhub": "securityhub",
    "inspector2": "inspector2",
    "accessanalyzer": "access-analyzer",
    "iam": "iam",
}


class PermissionCheck(BaseModel):
    action: str  # IAM action name, e.g. "guardduty:CreateDetector"
    result: Literal["allowed", "denied", "unknown"]
    detail: str | None = None


class Plan(BaseModel):
    id: str
    account_alias: str
    region: str
    service_key: str
    calls: list[PlannedCall]
    probe_at_plan_time: ProbeResult  # what S5 compares against before apply
    permission_check: list[PermissionCheck]
    warnings: list[str] = Field(default_factory=list)
    cost_note: str = ""
    # the collection whose graph informed this plan's assessment — `atlas
    # prune` (Phase 6) never deletes a run an audit row references
    collection_id: str | None = None
    expires_at: datetime
    created_at: datetime


class PlanningError(Exception):
    """Plan cannot be created for a stated reason (422)."""


class PrerequisiteNotMetError(Exception):
    """Real infrastructure is missing — hand the human the exact commands."""

    def __init__(
        self, message: str, fix_cli: list[str], required_bucket_policy: dict[str, Any] | None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.fix_cli = fix_cli
        self.required_bucket_policy = required_bucket_policy


def iam_action_name(call: PlannedCall) -> str:
    pascal = "".join(part.capitalize() for part in call.action.split("_"))
    # AWS spells it CreateServiceLinkedRole, capitalize() would give ...Linkedrole
    special = {"create_service_linked_role": "CreateServiceLinkedRole"}
    return f"{_IAM_PREFIX[call.service]}:{special.get(call.action, pascal)}"


# --- the blocking AWS side (runs in a thread; read role ONLY) -------------------


def plan_aws_side(
    read_session: boto3.Session,
    account: Account,
    service_key: str,
    region: str,
    fields: dict[str, Any],
) -> tuple[list[PlannedCall], ProbeResult, list[PermissionCheck], list[str]]:
    """Probe + prerequisites + permission simulation. Read-only by construction:
    the session holds AtlasReadOnlyRole credentials, which cannot mutate."""
    definition = DEFINITIONS[service_key]
    assert definition.plan is not None  # enforced by the route

    probe = PROBES[service_key](read_session, region)
    if probe.status in ("enabled", "partial"):
        raise PlanningError(
            f"{definition.display_name} is already enabled in {region} "
            f"({probe.detail}) — modifying an enabled service is out of scope"
        )
    if probe.status == "unknown":
        raise PlanningError(
            f"cannot plan while detection is unknown: {probe.detail}"
        )
    for dep in definition.depends_on:
        dep_probe = PROBES[dep](read_session, region)
        if dep_probe.status != "enabled":
            raise PlanningError(
                f"enable {DEFINITIONS[dep].display_name} first — "
                f"{definition.display_name} depends on it "
                f"(currently {dep_probe.status} in {region})"
            )

    calls = definition.plan(fields, region, account.account_id)
    warnings: list[str] = [
        f"ATLAS cannot disable services — turning {definition.display_name} off "
        "later is a manual console action",
    ]

    # prerequisites (spec 5.4): buckets are the human's job
    if service_key == "config":
        warnings += _validate_bucket(
            read_session, str(fields.get("bucket_name") or ""),
            "config.amazonaws.com", account.account_id, region, service_key,
        )
        calls = _prune_existing_slr(read_session, calls)
    elif service_key == "cloudtrail":
        warnings += _validate_bucket(
            read_session, str(fields.get("bucket_name") or ""),
            "cloudtrail.amazonaws.com", account.account_id, region, service_key,
        )

    checks = _simulate(read_session, account, calls, warnings)
    return calls, probe, checks, warnings


def _simulate(
    read_session: boto3.Session,
    account: Account,
    calls: list[PlannedCall],
    warnings: list[str],
) -> list[PermissionCheck]:
    """iam:SimulatePrincipalPolicy against the enablement role (spec 5.3).
    Simulation is a courtesy, not a gate — a denied simulate call marks every
    check unknown and warns, it does not block the plan."""
    actions = list(dict.fromkeys(iam_action_name(c) for c in calls))
    iam = read_session.client("iam", config=BOTO_CONFIG)
    try:
        resp = iam.simulate_principal_policy(
            PolicySourceArn=account.enablement_role_arn, ActionNames=actions
        )
    except (ClientError, BotoCoreError) as err:
        warnings.append(
            "permission pre-check unavailable "
            f"({type(err).__name__}) — the plan may still fail at apply time"
        )
        return [PermissionCheck(action=a, result="unknown") for a in actions]

    decisions = {
        r.get("EvalActionName"): str(r.get("EvalDecision", ""))
        for r in resp.get("EvaluationResults", [])
    }
    checks: list[PermissionCheck] = []
    for action in actions:
        decision = decisions.get(action, "")
        if decision == "allowed":
            checks.append(PermissionCheck(action=action, result="allowed"))
        elif decision in ("explicitDeny", "implicitDeny"):
            checks.append(
                PermissionCheck(action=action, result="denied", detail=decision)
            )
        else:
            checks.append(PermissionCheck(action=action, result="unknown"))
    return checks


def _prune_existing_slr(
    read_session: boto3.Session, calls: list[PlannedCall]
) -> list[PlannedCall]:
    """Drop create_service_linked_role when the role already exists — the call
    would fail mid-sequence and stop the apply for no reason."""
    iam = read_session.client("iam", config=BOTO_CONFIG)
    try:
        iam.get_role(RoleName="AWSServiceRoleForConfig")
    except (ClientError, BotoCoreError):
        return calls  # missing (or unknowable) -> keep the call
    return [c for c in calls if c.action != "create_service_linked_role"]


def _validate_bucket(
    read_session: boto3.Session,
    bucket: str,
    service_principal: str,
    account_id: str,
    region: str,
    service_key: str,
) -> list[str]:
    """Bucket exists + policy admits the service principal (spec 5.4). Failure
    raises with the exact CLI + policy JSON; a cross-region bucket is only a
    warning (delivery works cross-region; same-region is the recommendation)."""
    if not bucket:
        raise PlanningError("bucket_name is required")
    policy_doc = _required_bucket_policy(bucket, service_principal, account_id)
    fix_cli = [
        f"aws s3api create-bucket --bucket {bucket} --region {region}"
        + (f" --create-bucket-configuration LocationConstraint={region}"
           if region != "us-east-1" else ""),
        f"aws s3api put-bucket-policy --bucket {bucket} --policy '"
        + json.dumps(policy_doc) + "'",
    ]
    s3 = read_session.client("s3", config=BOTO_CONFIG)
    try:
        location = s3.get_bucket_location(Bucket=bucket)
    except (ClientError, BotoCoreError) as err:
        code = ""
        if isinstance(err, ClientError):
            code = str(err.response.get("Error", {}).get("Code", ""))
        if code in ("NoSuchBucket", "404", "NotFound"):
            raise PrerequisiteNotMetError(
                f"bucket {bucket} does not exist — create it and attach the "
                f"{service_key} delivery policy first",
                fix_cli, policy_doc,
            ) from err
        raise PrerequisiteNotMetError(
            f"cannot verify bucket {bucket} ({code or type(err).__name__})",
            fix_cli, policy_doc,
        ) from err

    warnings: list[str] = []
    bucket_region = str(location.get("LocationConstraint") or "us-east-1")
    if bucket_region != region:
        warnings.append(
            f"bucket {bucket} is in {bucket_region}, not {region} — delivery "
            "works cross-region but same-region is the recommendation"
        )

    try:
        policy_raw = s3.get_bucket_policy(Bucket=bucket)["Policy"]
    except (ClientError, BotoCoreError) as err:
        raise PrerequisiteNotMetError(
            f"bucket {bucket} has no bucket policy — {service_principal} needs "
            "PutObject before the plan can be created",
            [fix_cli[1]], policy_doc,
        ) from err

    if not _policy_admits(policy_raw, service_principal):
        raise PrerequisiteNotMetError(
            f"bucket {bucket}'s policy does not allow {service_principal} to "
            "write — attach the required statements first",
            [fix_cli[1]], policy_doc,
        )
    return warnings


def _policy_admits(policy_raw: str, service_principal: str) -> bool:
    try:
        policy = json.loads(policy_raw)
    except (json.JSONDecodeError, TypeError):
        return False
    for stmt in policy.get("Statement", []) or []:
        if str(stmt.get("Effect")) != "Allow":
            continue
        principal = stmt.get("Principal") or {}
        services = principal.get("Service") if isinstance(principal, dict) else None
        if isinstance(services, str):
            services = [services]
        if not services or service_principal not in services:
            continue
        actions = stmt.get("Action") or []
        if isinstance(actions, str):
            actions = [actions]
        if any(a in ("s3:PutObject", "s3:*", "*") for a in actions):
            return True
    return False


def _required_bucket_policy(
    bucket: str, service_principal: str, account_id: str
) -> dict[str, Any]:
    service = service_principal.split(".", 1)[0]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": f"Atlas{service.capitalize()}AclCheck",
                "Effect": "Allow",
                "Principal": {"Service": service_principal},
                "Action": "s3:GetBucketAcl",
                "Resource": f"arn:aws:s3:::{bucket}",
            },
            {
                "Sid": f"Atlas{service.capitalize()}Write",
                "Effect": "Allow",
                "Principal": {"Service": service_principal},
                "Action": "s3:PutObject",
                "Resource": f"arn:aws:s3:::{bucket}/AWSLogs/{account_id}/*",
                "Condition": {
                    "StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control"}
                },
            },
        ],
    }


# --- assembly + storage -----------------------------------------------------------


def assemble_plan(
    account: Account,
    service_key: str,
    region: str,
    calls: list[PlannedCall],
    probe: ProbeResult,
    checks: list[PermissionCheck],
    warnings: list[str],
    collection_id: str | None = None,
) -> Plan:
    definition = DEFINITIONS[service_key]
    now = datetime.now(UTC)
    return Plan(
        id=str(uuid.uuid4()),
        account_alias=account.alias,
        region=region,
        service_key=service_key,
        calls=calls,
        probe_at_plan_time=probe,
        permission_check=checks,
        warnings=warnings,
        cost_note=definition.cost_model,
        collection_id=collection_id,
        expires_at=now + PLAN_TTL,
        created_at=now,
    )


async def store_plan(db: AsyncSession, plan: Plan) -> None:
    db.add(
        EnablementPlanRow(
            id=plan.id,
            account_alias=plan.account_alias,
            region=plan.region,
            service_key=plan.service_key,
            plan_json=plan.model_dump(mode="json"),
            status="pending",
            created_at=plan.created_at,
            expires_at=plan.expires_at,
        )
    )
    await db.commit()
    log.info(
        "enablement_plan_created",
        plan_id=plan.id,
        account=plan.account_alias,
        region=plan.region,
        service=plan.service_key,
        calls=len(plan.calls),
    )


async def load_plan(db: AsyncSession, plan_id: str) -> tuple[Plan, EnablementPlanRow] | None:
    row = await db.get(EnablementPlanRow, plan_id)
    if row is None:
        return None
    return Plan.model_validate(row.plan_json), row


def plan_expired(row: EnablementPlanRow, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return now >= expires
