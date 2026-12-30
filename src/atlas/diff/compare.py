"""Diff comparator (Phase 6 spec Section 2).

Pure in-memory set comparison over two already-fetched snapshots — dicts keyed
by id, no per-node queries — so two 2k-node collections diff well under a
second. Edges compare by id (which encodes source, relation, target, and the
Phase 1 qualifier), so most edge changes are add/remove; `modified` exists
only for edges whose properties moved (TARGETS health, ROUTES_TO state).
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from typing import Any, Literal

from atlas.analysis.exposure import compute_exposure
from atlas.analysis.models import ExposedResource
from atlas.core.graph import CollectionRun, GraphPayload, payload_to_networkx
from atlas.core.schema import Edge, Node
from atlas.diff.classify import classify_edge_change, classify_node_changes
from atlas.diff.models import (
    SIGNIFICANCE_RANK,
    DiffSummary,
    EdgeChange,
    ExposureChange,
    ExposureDelta,
    GraphDiff,
    NodeChange,
    PropertyChange,
    Significance,
)
from atlas.diff.noise import IGNORED_PATHS, strip_noise

_MISSING = object()


def _same_multiset(a: list[Any], b: list[Any]) -> bool:
    """Order-insensitive list equality via canonical JSON of the elements."""
    if len(a) != len(b):
        return False
    canon_a = sorted(json.dumps(item, sort_keys=True, default=str) for item in a)
    canon_b = sorted(json.dumps(item, sort_keys=True, default=str) for item in b)
    return canon_a == canon_b


def compute_diff(
    run_a: CollectionRun,
    run_b: CollectionRun,
    payload_a: GraphPayload,
    payload_b: GraphPayload,
    *,
    include_noise: bool = False,
) -> GraphDiff:
    nodes_a = {n.id: n for n in payload_a.nodes}
    nodes_b = {n.id: n for n in payload_b.nodes}

    added_nodes = sorted(
        (nodes_b[i] for i in nodes_b.keys() - nodes_a.keys()),
        key=lambda n: (n.resource_type, n.name),
    )
    removed_nodes = sorted(
        (nodes_a[i] for i in nodes_a.keys() - nodes_b.keys()),
        key=lambda n: (n.resource_type, n.name),
    )

    ignored_applied: set[str] = set()
    changed_nodes: list[NodeChange] = []
    for node_id in nodes_a.keys() & nodes_b.keys():
        before, after = nodes_a[node_id], nodes_b[node_id]
        changes = _compare_nodes(before, after, include_noise, ignored_applied)
        if changes:
            changed_nodes.append(
                NodeChange(
                    node_id=node_id,
                    name=after.name or before.name,
                    resource_type=after.resource_type,
                    region=after.region,
                    changes=changes,
                    significance=classify_node_changes(after.resource_type, changes),
                )
            )
    changed_nodes.sort(
        key=lambda c: (SIGNIFICANCE_RANK[c.significance], c.resource_type, c.name)
    )

    added_edges, removed_edges, modified_edges = _compare_edges(
        payload_a, payload_b, nodes_a, nodes_b
    )

    exposure_delta = _exposure_delta(payload_a, payload_b)

    warnings = [
        f"run {run.id} is partial — resources its failed collectors missed "
        "appear as removals/additions, not real change"
        for run in (run_a, run_b)
        if run.status == "partial"
    ]

    return GraphDiff(
        account_alias=run_b.account_alias,
        run_a=run_a,
        run_b=run_b,
        added_nodes=added_nodes,
        removed_nodes=removed_nodes,
        changed_nodes=changed_nodes,
        added_edges=added_edges,
        removed_edges=removed_edges,
        modified_edges=modified_edges,
        exposure_delta=exposure_delta,
        summary=_summarize(
            added_nodes, removed_nodes, changed_nodes,
            added_edges, removed_edges, modified_edges,
        ),
        ignored_paths_applied=sorted(ignored_applied),
        warnings=warnings,
    )


# --- nodes -------------------------------------------------------------------


def _view(node: Node) -> dict[str, Any]:
    """The comparable surface of a node. `collected_at`/`collection_id`
    (GLOBAL_IGNORED) differ on every run by construction and are excluded
    structurally; id/arn/service/type are identity, not state."""
    return {
        "name": node.name,
        "state": node.state,
        "tags": node.tags,
        "properties": node.properties,
    }


def _compare_nodes(
    before: Node, after: Node, include_noise: bool, ignored_applied: set[str]
) -> list[PropertyChange]:
    view_a, view_b = _view(before), _view(after)
    if not include_noise and before.resource_type in IGNORED_PATHS:
        # deep-copy only when a filter can actually fire — comparison itself
        # never mutates, so clean types diff against the original dicts
        view_a, view_b = copy.deepcopy(view_a), copy.deepcopy(view_b)
        ignored_applied.update(strip_noise(before.resource_type, view_a))
        ignored_applied.update(strip_noise(before.resource_type, view_b))
    changes: list[PropertyChange] = []
    _compare_values("", view_a, view_b, changes)
    return changes


def _compare_values(path: str, a: Any, b: Any, out: list[PropertyChange]) -> None:
    if a == b:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            child = f"{path}.{key}" if path else str(key)
            _compare_values(child, a.get(key, _MISSING), b.get(key, _MISSING), out)
        return
    if isinstance(a, list) and isinstance(b, list):
        # AWS returns many arrays (NACL associations, SG rules) in
        # nondeterministic order — found live by the double-collect test.
        # Same elements in a different order is NOT a change.
        if _same_multiset(a, b):
            return
        if len(a) == len(b):
            # same length: element-wise for precise paths; length changes
            # report the whole list once (a per-index dump is noise)
            for i, (av, bv) in enumerate(zip(a, b, strict=True)):
                _compare_values(f"{path}[{i}]", av, bv, out)
            return
    out.append(
        PropertyChange(
            path=path,
            before=None if a is _MISSING else a,
            after=None if b is _MISSING else b,
        )
    )


# --- edges -------------------------------------------------------------------


def _compare_edges(
    payload_a: GraphPayload,
    payload_b: GraphPayload,
    nodes_a: dict[str, Node],
    nodes_b: dict[str, Node],
) -> tuple[list[EdgeChange], list[EdgeChange], list[EdgeChange]]:
    # dangling edges (endpoint not collected) are excluded — a cross-account
    # AMI reference appearing and disappearing is not signal (spec 2.2)
    edges_a = {
        e.id: e for e in payload_a.edges if e.source_id in nodes_a and e.target_id in nodes_a
    }
    edges_b = {
        e.id: e for e in payload_b.edges if e.source_id in nodes_b and e.target_id in nodes_b
    }

    names: dict[str, str] = {}
    types: dict[str, str] = {}
    for pool in (nodes_a, nodes_b):  # b wins on overlap
        for node in pool.values():
            names[node.id] = node.name
            types[node.id] = node.resource_type

    def make(edge: Edge, change: Literal["added", "removed", "modified"]) -> EdgeChange:
        before = dict(edge.properties) if change in ("removed", "modified") else None
        after = dict(edge.properties) if change in ("added", "modified") else None
        return EdgeChange(
            edge_id=edge.id,
            relation=edge.relation.value,
            source_id=edge.source_id,
            target_id=edge.target_id,
            source_name=names.get(edge.source_id, _tail(edge.source_id)),
            target_name=names.get(edge.target_id, _tail(edge.target_id)),
            change=change,
            properties_before=before,
            properties_after=after,
            significance=classify_edge_change(
                edge.relation.value,
                change,
                source_id=edge.source_id,
                target_resource_type=types.get(edge.target_id),
                properties_before=before,
                properties_after=after,
            ),
        )

    added = [make(edges_b[i], "added") for i in edges_b.keys() - edges_a.keys()]
    removed = [make(edges_a[i], "removed") for i in edges_a.keys() - edges_b.keys()]
    modified: list[EdgeChange] = []
    for edge_id in edges_a.keys() & edges_b.keys():
        ea, eb = edges_a[edge_id], edges_b[edge_id]
        if ea.properties == eb.properties:
            continue
        change = make(eb, "modified")
        change.properties_before = dict(ea.properties)
        change.significance = classify_edge_change(
            eb.relation.value,
            "modified",
            source_id=eb.source_id,
            target_resource_type=types.get(eb.target_id),
            properties_before=change.properties_before,
            properties_after=change.properties_after,
        )
        modified.append(change)

    def order(items: list[EdgeChange]) -> list[EdgeChange]:
        return sorted(
            items,
            key=lambda e: (SIGNIFICANCE_RANK[e.significance], e.relation, e.source_name),
        )

    return order(added), order(removed), order(modified)


def _tail(node_id: str) -> str:
    return node_id.rsplit("/", 1)[-1].rsplit(":", 1)[-1]


# --- exposure delta (spec Section 3) ------------------------------------------


def _exposure_delta(payload_a: GraphPayload, payload_b: GraphPayload) -> ExposureDelta:
    now = datetime.now(UTC)
    report_a = compute_exposure(
        payload_to_networkx(payload_a), payload_a.collection_id, computed_at=now
    )
    report_b = compute_exposure(
        payload_to_networkx(payload_b), payload_b.collection_id, computed_at=now
    )
    exposed_a = {r.node_id: r for r in report_a.resources}
    exposed_b = {r.node_id: r for r in report_b.resources}

    newly = [exposed_b[i] for i in exposed_b.keys() - exposed_a.keys()]
    closed = [exposed_a[i] for i in exposed_a.keys() - exposed_b.keys()]
    changed: list[ExposureChange] = []
    for node_id in exposed_a.keys() & exposed_b.keys():
        before, after = exposed_a[node_id], exposed_b[node_id]
        if _exposure_key(before) != _exposure_key(after):
            changed.append(
                ExposureChange(
                    node_id=node_id,
                    name=after.name,
                    resource_type=after.resource_type,
                    before=before,
                    after=after,
                )
            )

    severity_rank = {"open_admin": 0, "open_service": 1, "open_other": 2}
    newly.sort(key=lambda r: (severity_rank.get(r.severity, 3), r.name))
    closed.sort(key=lambda r: (severity_rank.get(r.severity, 3), r.name))
    changed.sort(key=lambda c: (severity_rank.get(c.after.severity, 3), c.name))
    return ExposureDelta(
        newly_exposed=newly, no_longer_exposed=closed, changed_exposure=changed
    )


def _exposure_key(resource: ExposedResource) -> tuple[str, tuple[str, ...]]:
    """Exposure identity: severity + the exact set of world-open rules."""
    return (resource.severity, tuple(sorted(p.rule_ref for p in resource.open_ports)))


# --- summary -------------------------------------------------------------------


def _summarize(
    added_nodes: list[Node],
    removed_nodes: list[Node],
    changed_nodes: list[NodeChange],
    added_edges: list[EdgeChange],
    removed_edges: list[EdgeChange],
    modified_edges: list[EdgeChange],
) -> DiffSummary:
    by_significance: dict[str, int] = {}
    by_type: dict[str, int] = {}

    def bump(significance: Significance, type_key: str) -> None:
        by_significance[significance.value] = by_significance.get(significance.value, 0) + 1
        by_type[type_key] = by_type.get(type_key, 0) + 1

    for node in added_nodes + removed_nodes:
        bump(Significance.STRUCTURAL, node.resource_type)
    for change in changed_nodes:
        bump(change.significance, change.resource_type)
    for edge in added_edges + removed_edges + modified_edges:
        bump(edge.significance, f"edge:{edge.relation}")

    return DiffSummary(
        total_changes=sum(by_significance.values()),
        nodes_added=len(added_nodes),
        nodes_removed=len(removed_nodes),
        nodes_changed=len(changed_nodes),
        edges_added=len(added_edges),
        edges_removed=len(removed_edges),
        edges_modified=len(modified_edges),
        by_significance=by_significance,
        by_type=by_type,
    )
