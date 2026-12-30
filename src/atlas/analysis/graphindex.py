"""Typed, relation-filtered views over the loaded MultiDiGraph (spec 3.2.4).

The engine does pure in-memory edge walks — no DB. This wraps the raw NetworkX
graph so the pipeline reads `idx.out(node, ALLOWS)` instead of fiddling with
edge keys and the `relation` attribute everywhere. Parallel edges (per-port SG
rules, per-CIDR routes) are preserved because `to_networkx` keys by edge id.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import networkx as nx

from atlas.core.schema import RelationType


@dataclass(frozen=True)
class RelEdge:
    """One directed edge with its properties, from a relation-filtered walk."""

    source: str
    target: str
    props: dict[str, Any]


class GraphIndex:
    def __init__(self, graph: nx.MultiDiGraph[str]) -> None:
        self._g = graph

    def has(self, node_id: str) -> bool:
        return self._g.has_node(node_id)

    def attrs(self, node_id: str) -> dict[str, Any]:
        if not self._g.has_node(node_id):
            return {}
        return dict(self._g.nodes[node_id])

    def resource_type(self, node_id: str) -> str:
        return str(self.attrs(node_id).get("resource_type", ""))

    def name(self, node_id: str) -> str:
        return str(self.attrs(node_id).get("name", "") or node_id)

    def state(self, node_id: str) -> str | None:
        return self.attrs(node_id).get("state")

    def properties(self, node_id: str) -> dict[str, Any]:
        props = self.attrs(node_id).get("properties")
        return dict(props) if isinstance(props, dict) else {}

    def out(self, node_id: str, relation: RelationType) -> list[RelEdge]:
        if not self._g.has_node(node_id):
            return []
        rel = relation.value
        return [
            RelEdge(u, v, _edge_props(data))
            for u, v, data in self._g.out_edges(node_id, data=True)
            if data.get("relation") == rel
        ]

    def inn(self, node_id: str, relation: RelationType) -> list[RelEdge]:
        if not self._g.has_node(node_id):
            return []
        rel = relation.value
        return [
            RelEdge(u, v, _edge_props(data))
            for u, v, data in self._g.in_edges(node_id, data=True)
            if data.get("relation") == rel
        ]

    def targets(self, node_id: str, relation: RelationType) -> list[str]:
        return [e.target for e in self.out(node_id, relation)]

    def sources(self, node_id: str, relation: RelationType) -> list[str]:
        return [e.source for e in self.inn(node_id, relation)]

    def nodes_of_type(self, resource_type: str) -> list[str]:
        return [
            n
            for n, data in self._g.nodes(data=True)
            if data.get("resource_type") == resource_type
        ]

    def all_nodes(self) -> list[str]:
        return list(self._g.nodes)


def _edge_props(data: dict[str, Any]) -> dict[str, Any]:
    """Edge attributes minus the internal `relation` key we key/filter on."""
    return {k: v for k, v in data.items() if k != "relation"}
