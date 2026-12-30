"""Severity assessment — computed from the graph, not hardcoded (spec Section 4).

A disabled service matters in proportion to what actually lives in the region:
- running compute / data stores present     -> high
- only network scaffolding (default VPC...) -> medium (unused regions are a
  standard blind spot for crypto-mining; enabling costs near zero there)
- nothing at all                            -> low
- dependency unmet (Security Hub w/o Config)-> capped at medium, "enable X first"
- probe unknown                             -> its own finding, missing perm named
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from atlas.core.schema import Node
from atlas.enablement.definitions import DEFINITIONS, CostEstimate, RegionCounts
from atlas.enablement.probes import ProbeResult

Severity = Literal["high", "medium", "low", "none", "unknown"]

# resource types that mean "something real runs or lives here"
_COMPUTE_DATA_TYPES = frozenset(
    {"instance", "db-instance", "function", "volume", "snapshot", "load-balancer", "bucket"}
)
# network scaffolding — present in every region whether used or not
_SCAFFOLDING_TYPES = frozenset(
    {"vpc", "subnet", "route-table", "security-group", "network-acl",
     "internet-gateway", "nat-gateway", "eni", "eip", "cidr"}
)
_SEVERITY_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


class ServiceCell(BaseModel):
    """One (service, region) cell of the matrix."""

    service_key: str
    region: str
    status: Literal["enabled", "disabled", "partial", "unknown"]
    detail: str
    evidence: dict[str, object] = Field(default_factory=dict)
    probe_error: str | None = None
    severity: Severity
    severity_reason: str
    enable_available: bool
    enable_blocked_reason: str | None = None
    dependencies_unmet: list[str] = Field(default_factory=list)
    cost_estimate: CostEstimate | None = None


def region_counts(nodes: list[Node], region: str) -> RegionCounts:
    counts = RegionCounts()
    for node in nodes:
        if node.region != region or node.resource_type == "service-status":
            continue
        counts.total += 1
        if node.resource_type in _COMPUTE_DATA_TYPES:
            # a stopped instance still holds data via its volumes, but "running
            # compute" is what the severity tier names — count both, flag running
            counts.compute_data += 1
            if node.resource_type == "instance" and node.state == "running":
                counts.running_instances += 1
        elif node.resource_type in _SCAFFOLDING_TYPES:
            counts.scaffolding += 1
    return counts


def _region_tier(counts: RegionCounts) -> tuple[Severity, str]:
    if counts.total == 0:
        return "low", "no resources of any kind in this region"
    if counts.compute_data == 0:
        return "medium", (
            "only network scaffolding in this region — unused regions are a "
            "standard blind spot for crypto-mining, and enabling costs near zero "
            "where there is nothing to analyze"
        )
    return "high", (
        f"{counts.compute_data} compute/data resources in this region "
        f"({counts.running_instances} running instance(s))"
    )


def _cap(severity: Severity, ceiling: Severity) -> Severity:
    if severity in ("none", "unknown") or ceiling in ("none", "unknown"):
        return severity
    if _SEVERITY_ORDER[severity] > _SEVERITY_ORDER[ceiling]:
        return ceiling
    return severity


def assess_cell(
    probe: ProbeResult,
    counts: RegionCounts,
    *,
    enablement_role_deployed: bool,
    dependency_status: dict[str, str],  # dep key -> status in the SAME region
) -> ServiceCell:
    definition = DEFINITIONS[probe.service_key]
    deps_unmet = [
        dep for dep in definition.depends_on if dependency_status.get(dep) != "enabled"
    ]

    severity: Severity
    if probe.status == "enabled":
        severity, reason = "none", "already enabled"
    elif probe.status == "unknown":
        severity, reason = "unknown", probe.detail
    else:
        severity, reason = _region_tier(counts)
        if probe.status == "partial":
            severity = _cap(severity, "medium")
            reason = f"partially enabled — {probe.detail}; {reason}"
        if deps_unmet and probe.status == "disabled":
            severity = _cap(severity, "medium")
            names = ", ".join(DEFINITIONS[d].display_name for d in deps_unmet)
            reason = f"{reason}; enable {names} first"

    blocked: str | None = None
    if probe.status == "enabled":
        blocked = "already enabled in this region"
    elif probe.status == "partial":
        blocked = (
            "already enabled (partially) — modifying an enabled service is out of "
            "scope; adjust it in the AWS console"
        )
    elif probe.status == "unknown":
        blocked = f"status unknown — {probe.detail}"
    elif deps_unmet:
        names = ", ".join(DEFINITIONS[d].display_name for d in deps_unmet)
        blocked = f"enable {names} first — {definition.display_name} depends on it"
    elif not enablement_role_deployed:
        blocked = "enablement role not deployed in this account"

    return ServiceCell(
        service_key=probe.service_key,
        region=probe.region,
        status=probe.status,
        detail=probe.detail,
        evidence=dict(probe.evidence),
        probe_error=probe.probe_error,
        severity=severity,
        severity_reason=reason,
        enable_available=blocked is None,
        enable_blocked_reason=blocked,
        dependencies_unmet=deps_unmet,
    )
