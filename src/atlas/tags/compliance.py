"""Tag compliance computation (Phase 6 spec Section 5).

Scope carefully: not everything is taggable and not everything should be
judged. Default security groups, main route tables, service-linked roles, and
synthetic nodes are excluded — a compliance view that reports 60% because it
counts things nobody can tag will be ignored.

Value drift is the cheap, disproportionately useful part: `prod` / `Prod` /
`PROD` on the same key is the single most common reason cost allocation
reports are wrong at an MSP, and it is one case-insensitive GROUP BY away.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from atlas.core.schema import Node
from atlas.tags.policy import PolicySource, TagPolicy


class Offender(BaseModel):
    node_id: str
    name: str
    resource_type: str
    service: str
    region: str
    missing: list[str] = Field(default_factory=list)
    invalid: dict[str, str] = Field(default_factory=dict)  # key -> off-policy value


class KeyCoverage(BaseModel):
    key: str
    present: int
    coverage_pct: float


class DriftVariant(BaseModel):
    value: str  # the raw spelling
    count: int
    sample_names: list[str] = Field(default_factory=list)


class KeyDrift(BaseModel):
    key: str
    canonical: str  # the case-insensitive group ("prod")
    variants: list[DriftVariant]  # >1 distinct raw spellings


class TagComplianceReport(BaseModel):
    account_alias: str
    collection_id: str
    policy: TagPolicy | None = None
    policy_source: PolicySource | None = None
    in_scope: int = 0
    excluded: int = 0
    compliant: int = 0
    coverage_pct: float = 0.0
    per_key: list[KeyCoverage] = Field(default_factory=list)
    per_service: dict[str, float] = Field(default_factory=dict)
    offenders: list[Offender] = Field(default_factory=list)
    drift: list[KeyDrift] = Field(default_factory=list)


def _is_excluded(node: Node) -> bool:
    """Things nobody can (or should) tag — judged, they poison the number."""
    if node.service in ("network", "account-config"):
        return True  # synthetic nodes: cidr/ip/aws-service, service-status probes
    props: dict[str, Any] = node.properties
    if node.resource_type == "security-group" and props.get("GroupName") == "default":
        return True  # AWS-managed default SG, cannot be deleted or renamed
    if node.resource_type == "route-table" and any(
        (assoc or {}).get("Main") for assoc in props.get("Associations", []) or []
    ):
        return True  # the VPC's main route table
    if node.resource_type == "role":
        path = str(props.get("Path", ""))
        if "/aws-service-linked-role/" in path or node.name.startswith("AWSServiceRole"):
            return True  # service-linked roles are AWS-managed
    return False


def compute_tag_compliance(
    account_alias: str,
    collection_id: str,
    nodes: list[Node],
    policy: TagPolicy | None,
    policy_source: PolicySource | None,
) -> TagComplianceReport:
    report = TagComplianceReport(
        account_alias=account_alias,
        collection_id=collection_id,
        policy=policy,
        policy_source=policy_source,
    )
    if policy is None or not policy.required_keys:
        return report  # nothing to judge against — say so, don't invent a score

    applies_to = set(policy.applies_to_types)
    scoped: list[Node] = []
    excluded = 0
    for node in nodes:
        if node.resource_type not in applies_to:
            continue
        if _is_excluded(node):
            excluded += 1
            continue
        scoped.append(node)

    report.in_scope = len(scoped)
    report.excluded = excluded
    if not scoped:
        return report

    key_present: dict[str, int] = dict.fromkeys(policy.required_keys, 0)
    service_totals: dict[str, int] = {}
    service_ok: dict[str, int] = {}
    # drift: key -> lower(value) -> raw value -> (count, sample names)
    drift_groups: dict[str, dict[str, dict[str, tuple[int, list[str]]]]] = {}

    for node in scoped:
        missing: list[str] = []
        invalid: dict[str, str] = {}
        for key in policy.required_keys:
            value = node.tags.get(key, "").strip()
            if not value:
                missing.append(key)
                continue
            key_present[key] += 1
            allowed = policy.allowed_values.get(key)
            if allowed and value not in allowed:
                invalid[key] = value
            variants = drift_groups.setdefault(key, {}).setdefault(value.lower(), {})
            count, samples = variants.get(value, (0, []))
            if len(samples) < 5:
                samples.append(node.name or node.id)
            variants[value] = (count + 1, samples)
        service_totals[node.service] = service_totals.get(node.service, 0) + 1
        if not missing and not invalid:
            report.compliant += 1
            service_ok[node.service] = service_ok.get(node.service, 0) + 1
        else:
            report.offenders.append(
                Offender(
                    node_id=node.id,
                    name=node.name,
                    resource_type=node.resource_type,
                    service=node.service,
                    region=node.region,
                    missing=missing,
                    invalid=invalid,
                )
            )

    report.coverage_pct = round(100.0 * report.compliant / len(scoped), 1)
    report.per_key = [
        KeyCoverage(
            key=key,
            present=count,
            coverage_pct=round(100.0 * count / len(scoped), 1),
        )
        for key, count in key_present.items()
    ]
    report.per_service = {
        service: round(100.0 * service_ok.get(service, 0) / total, 1)
        for service, total in sorted(service_totals.items())
    }
    report.offenders.sort(key=lambda o: (o.service, o.resource_type, o.name))

    for key, groups in sorted(drift_groups.items()):
        for canonical, variants in sorted(groups.items()):
            if len(variants) < 2:
                continue  # one consistent spelling — no drift
            report.drift.append(
                KeyDrift(
                    key=key,
                    canonical=canonical,
                    variants=[
                        DriftVariant(value=raw, count=count, sample_names=samples)
                        for raw, (count, samples) in sorted(variants.items())
                    ],
                )
            )
    return report
