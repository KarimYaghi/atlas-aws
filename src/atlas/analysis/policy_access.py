"""IAM policy-access graph (operator-requested full-collection feature).

Turns the Allow *resource patterns* the IAM collector extracted for each
principal (users, roles) into concrete ``CAN_ACCESS`` edges to the resource
nodes those patterns match — "which user/role can actually reach which
server/bucket/table". Runs as a post-merge pass over the whole node set,
because matching a pattern needs every resource that any collector produced.

This is intentionally *coarse* attribute-based matching, not a full IAM
evaluation engine: it does not resolve conditions, permission boundaries, SCP
denies, or resource policies. It answers "a policy grants this principal an
Allow on a resource ARN that matches this concrete resource" — the 80% signal
an operator wants on the diagram, and it says so rather than implying proof.
"""

import re
from datetime import datetime

from atlas.core.schema import Edge, Node, RelationType, make_edge_id

# Principals we draw access FROM.
_PRINCIPAL_TYPES = {"role", "iam-user"}
# Node services that are never CAN_ACCESS *targets* (principals, policies, and
# synthetic helper nodes) — access to "a server", not to IAM/network scaffolding.
_NON_TARGET_SERVICES = {"iam", "network", "account-config", "organizations"}
# Guards against admin-policy blow-up: skip principals with an unwieldy pattern
# set, and cap edges per principal.
_MAX_PATTERNS = 400
_MAX_EDGES_PER_PRINCIPAL = 80


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """AWS ARN wildcard (`*` any run, `?` one char) → anchored regex."""
    escaped = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    return re.compile(f"^{escaped}$")


def _matches(pattern: str, arn: str) -> bool:
    if pattern == "*" or not arn:
        return False
    if pattern == arn:
        return True
    # object-level pattern (arn:aws:s3:::bucket/*) covers the container node
    if pattern.endswith("/*") and arn == pattern[:-2]:
        return True
    return bool(_pattern_to_regex(pattern).fullmatch(arn))


def policy_access_edges(
    nodes: list[Node], collected_at: datetime, collection_id: str
) -> list[Edge]:
    """CAN_ACCESS edges from principals to the resource nodes their Allow
    resource patterns match. Deduped; capped per principal."""
    targets = [
        n
        for n in nodes
        if n.arn and n.service not in _NON_TARGET_SERVICES and n.resource_type != "cidr"
    ]
    edges: list[Edge] = []
    seen: set[str] = set()

    for principal in nodes:
        if principal.service != "iam" or principal.resource_type not in _PRINCIPAL_TYPES:
            continue
        patterns = principal.properties.get("access_patterns")
        if not isinstance(patterns, list) or not patterns or len(patterns) > _MAX_PATTERNS:
            continue
        pats = [p for p in patterns if isinstance(p, str) and p != "*"]
        count = 0
        for target in targets:
            if target.id == principal.id:
                continue
            if any(_matches(p, target.id) for p in pats):
                edge_id = make_edge_id(principal.id, RelationType.CAN_ACCESS, target.id)
                if edge_id in seen:
                    continue
                seen.add(edge_id)
                edges.append(
                    Edge(
                        id=edge_id,
                        source_id=principal.id,
                        target_id=target.id,
                        relation=RelationType.CAN_ACCESS,
                        properties={"basis": "policy-resource-match"},
                        collected_at=collected_at,
                        collection_id=collection_id,
                    )
                )
                count += 1
                if count >= _MAX_EDGES_PER_PRINCIPAL:
                    break
    return edges
