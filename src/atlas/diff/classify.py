"""Significance classification (Phase 6 spec 2.3) — deterministic, in Python,
from the relation type and the property path. This is what makes the diff
useful: the UI and the digest sort by it, security first, cosmetic collapsed.
"""

from __future__ import annotations

import re
from typing import Any

from atlas.core.schema import INTERNET_NODE_ID
from atlas.diff.models import SIGNIFICANCE_RANK, PropertyChange, Significance

# any path touching these substrings is security-relevant regardless of type:
# SG rule sets, NACL entries, IAM/bucket policies, public addressing
_SECURITY_HINTS = ("IpPermissions", "PublicIp", "Policy", "PubliclyAccessible")

# NACL rule entries live under properties.Entries
_SECURITY_TYPE_PATHS: dict[str, tuple[str, ...]] = {
    "network-acl": ("properties.Entries",),
}

_INDEX_RE = re.compile(r"\[\d+\]")

_SECURITY_RELATIONS = {"ALLOWS", "SECURED_BY", "USES_ROLE"}
_STRUCTURAL_RELATIONS = {"MEMBER_OF", "ATTACHED_TO", "TARGETS"}


def classify_property_change(resource_type: str, path: str) -> Significance:
    if path == "name" or path == "tags" or path.startswith("tags."):
        return Significance.COSMETIC
    if any(hint in path for hint in _SECURITY_HINTS):
        return Significance.SECURITY
    for prefix in _SECURITY_TYPE_PATHS.get(resource_type, ()):
        if path.startswith(prefix):
            return Significance.SECURITY
    if path == "state":
        return Significance.STATE
    # last plain segment (indices stripped) ending in State/Status, or health
    # fields, are lifecycle motion rather than configuration
    tail = _INDEX_RE.sub("", path).rsplit(".", 1)[-1]
    if tail.endswith(("State", "Status", "state", "status")) or "Health" in tail:
        return Significance.STATE
    return Significance.CONFIG


def classify_node_changes(resource_type: str, changes: list[PropertyChange]) -> Significance:
    """A changed node carries the most severe of its property changes."""
    best = Significance.COSMETIC
    for change in changes:
        sig = classify_property_change(resource_type, change.path)
        if SIGNIFICANCE_RANK[sig] < SIGNIFICANCE_RANK[best]:
            best = sig
    return best


def classify_edge_change(
    relation: str,
    change: str,
    *,
    source_id: str,
    target_resource_type: str | None,
    properties_before: dict[str, Any] | None,
    properties_after: dict[str, Any] | None,
) -> Significance:
    # ALLOWS from cidr:0.0.0.0/0 is SECURITY always, regardless of port —
    # subsumed by the relation rule below, spelled out for the reader
    if relation == "ALLOWS" and source_id == INTERNET_NODE_ID:
        return Significance.SECURITY
    if relation in _SECURITY_RELATIONS:
        return Significance.SECURITY
    if relation == "ROUTES_TO":
        # a subnet just became public
        if change == "added" and target_resource_type == "internet-gateway":
            return Significance.SECURITY
        # a route going blackhole is a silent outage cause — deserves prominence
        before_state = (properties_before or {}).get("state")
        after_state = (properties_after or {}).get("state")
        if "blackhole" in (before_state, after_state):
            return Significance.STATE
        return Significance.STATE if change == "modified" else Significance.STRUCTURAL
    if relation in _STRUCTURAL_RELATIONS:
        # a modified TARGETS/ATTACHED_TO edge is a property flip (health_state,
        # attachment status), not a membership change
        return Significance.STATE if change == "modified" else Significance.STRUCTURAL
    return Significance.CONFIG if change == "modified" else Significance.STRUCTURAL
