"""GraphStore (spec Section 8): read/query layer over the stored graph.

The graph is the single source of truth (P3) — everything here reads
Postgres; nothing touches AWS APIs.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any

import networkx as nx
from pydantic import BaseModel, Field
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.core.schema import Edge, Node, RelationType
from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow

if TYPE_CHECKING:
    from atlas.diff.models import GraphDiff


class CollectionRun(BaseModel):
    id: str
    account_alias: str
    started_at: datetime
    finished_at: datetime | None = None
    status: str
    stats: dict[str, Any] = Field(default_factory=dict)
    errors: list[Any] = Field(default_factory=list)


class Page(BaseModel):
    items: list[Node]
    total: int
    limit: int
    offset: int


class NodeSummary(BaseModel):
    id: str
    name: str
    service: str
    resource_type: str
    region: str
    state: str | None = None


class RelatedEdge(BaseModel):
    relation: RelationType
    properties: dict[str, Any] = Field(default_factory=dict)
    peer: NodeSummary | None = None  # None → dangling reference
    peer_id: str


class NodeDetail(BaseModel):
    """Node + inbound/outbound edges with peer summaries — answers
    "what does this belong to" in one query (spec Section 8)."""

    node: Node
    outbound: list[RelatedEdge]
    inbound: list[RelatedEdge]


class GraphPayload(BaseModel):
    collection_id: str
    nodes: list[Node]
    edges: list[Edge]


class NoCollectionError(Exception):
    pass


class NodeNotFoundError(Exception):
    pass


class RunNotFoundError(Exception):
    pass


def _row_to_node(row: NodeRow) -> Node:
    return Node(
        id=row.id,
        account_id=row.account_id,
        region=row.region,
        service=row.service,
        resource_type=row.resource_type,
        name=row.name,
        arn=row.arn,
        state=row.state,
        tags=dict(row.tags or {}),
        properties=dict(row.properties or {}),
        collected_at=row.collected_at,
        collection_id=row.collection_id,
    )


def _row_to_edge(row: EdgeRow) -> Edge:
    return Edge(
        id=row.id,
        source_id=row.source_id,
        target_id=row.target_id,
        relation=RelationType(row.relation),
        properties=dict(row.properties or {}),
        collected_at=row.collected_at,
        collection_id=row.collection_id,
    )


def _row_to_run(row: CollectionRunRow) -> CollectionRun:
    return CollectionRun(
        id=row.id,
        account_alias=row.account_alias,
        started_at=row.started_at,
        finished_at=row.finished_at,
        status=row.status,
        stats=dict(row.stats or {}),
        errors=list(row.errors or []),
    )


def _summary(row: NodeRow) -> NodeSummary:
    return NodeSummary(
        id=row.id,
        name=row.name,
        service=row.service,
        resource_type=row.resource_type,
        region=row.region,
        state=row.state,
    )


def payload_to_networkx(payload: GraphPayload) -> "nx.MultiDiGraph[str]":
    """Build the analysis graph from a payload (module-level so the diff
    engine can use it without a GraphStore instance)."""
    graph: nx.MultiDiGraph[str] = nx.MultiDiGraph()
    for node in payload.nodes:
        graph.add_node(
            node.id,
            name=node.name,
            service=node.service,
            resource_type=node.resource_type,
            region=node.region,
            account_id=node.account_id,
            state=node.state,
            tags=node.tags,
            # properties carry the raw metadata the reachability engine needs
            # (SG rules, NACL entries, subnet CIDRs, ENI IPs) — spec 3.2.4.
            properties=node.properties,
            arn=node.arn,
        )
    for edge in payload.edges:
        # Key by edge id, not relation: a node pair can have MANY parallel
        # edges of the same relation (per-port ALLOWS rules, per-CIDR routes).
        # Keying by relation would silently collapse them (spec 5.2 qualifier).
        graph.add_edge(
            edge.source_id,
            edge.target_id,
            key=edge.id,
            relation=edge.relation.value,
            **edge.properties,
        )
    return graph


class GraphStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def latest_collection(self, alias: str) -> CollectionRun | None:
        """Latest finished run — success or partial; partial still inserted
        everything its collectors returned (spec 5.5 versioning model)."""
        stmt = (
            select(CollectionRunRow)
            .where(
                CollectionRunRow.account_alias == alias,
                CollectionRunRow.status.in_(["success", "partial"]),
            )
            .order_by(CollectionRunRow.started_at.desc())
            .limit(1)
        )
        row = (await self._session.scalars(stmt)).first()
        return _row_to_run(row) if row else None

    async def last_run(self, alias: str) -> CollectionRun | None:
        """Most recent run regardless of status — for account listings."""
        stmt = (
            select(CollectionRunRow)
            .where(CollectionRunRow.account_alias == alias)
            .order_by(CollectionRunRow.started_at.desc())
            .limit(1)
        )
        row = (await self._session.scalars(stmt)).first()
        return _row_to_run(row) if row else None

    async def get_run(self, run_id: str) -> CollectionRun | None:
        row = await self._session.get(CollectionRunRow, run_id)
        return _row_to_run(row) if row else None

    async def list_runs(self, alias: str, limit: int = 50) -> list[CollectionRun]:
        """Finished runs, newest first — feeds the diff run picker (spec 2.4)."""
        stmt = (
            select(CollectionRunRow)
            .where(
                CollectionRunRow.account_alias == alias,
                CollectionRunRow.status.in_(["success", "partial"]),
            )
            .order_by(CollectionRunRow.started_at.desc())
            .limit(limit)
        )
        rows = (await self._session.scalars(stmt)).all()
        return [_row_to_run(r) for r in rows]

    async def run_at_or_before(self, alias: str, when: datetime) -> CollectionRun | None:
        """Newest finished run started at or before `when` (diff ?since=)."""
        stmt = (
            select(CollectionRunRow)
            .where(
                CollectionRunRow.account_alias == alias,
                CollectionRunRow.status.in_(["success", "partial"]),
                CollectionRunRow.started_at <= when,
            )
            .order_by(CollectionRunRow.started_at.desc())
            .limit(1)
        )
        row = (await self._session.scalars(stmt)).first()
        return _row_to_run(row) if row else None

    async def running_collection(self, alias: str) -> CollectionRun | None:
        stmt = select(CollectionRunRow).where(
            CollectionRunRow.account_alias == alias,
            CollectionRunRow.status == "running",
        )
        row = (await self._session.scalars(stmt)).first()
        return _row_to_run(row) if row else None

    async def _require_collection_id(self, alias: str) -> str:
        run = await self.latest_collection(alias)
        if run is None:
            raise NoCollectionError(f"no successful collection for account {alias!r}")
        return run.id

    async def get_nodes(
        self,
        alias: str,
        service: str | None = None,
        resource_type: str | None = None,
        region: str | None = None,
        state: str | None = None,
        tag: tuple[str, str] | None = None,
        name_contains: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> Page:
        collection_id = await self._require_collection_id(alias)
        stmt: Select[tuple[NodeRow]] = select(NodeRow).where(
            NodeRow.collection_id == collection_id
        )
        if service:
            stmt = stmt.where(NodeRow.service == service)
        if resource_type:
            stmt = stmt.where(NodeRow.resource_type == resource_type)
        if region:
            stmt = stmt.where(NodeRow.region == region)
        if state:
            stmt = stmt.where(NodeRow.state == state)
        if tag:
            key, value = tag
            stmt = stmt.where(NodeRow.tags[key].as_string() == value)
        if name_contains:
            stmt = stmt.where(NodeRow.name.ilike(f"%{name_contains}%"))

        total = (
            await self._session.scalar(
                select(func.count()).select_from(stmt.subquery())
            )
        ) or 0
        rows = (
            await self._session.scalars(
                stmt.order_by(NodeRow.service, NodeRow.resource_type, NodeRow.name)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return Page(
            items=[_row_to_node(r) for r in rows], total=total, limit=limit, offset=offset
        )

    async def get_node(self, node_id: str, alias: str) -> NodeDetail:
        collection_id = await self._require_collection_id(alias)
        node_row = await self._session.get(NodeRow, (node_id, collection_id))
        if node_row is None:
            raise NodeNotFoundError(f"node {node_id!r} not in latest collection for {alias!r}")

        edge_rows = (
            await self._session.scalars(
                select(EdgeRow).where(
                    EdgeRow.collection_id == collection_id,
                    or_(EdgeRow.source_id == node_id, EdgeRow.target_id == node_id),
                )
            )
        ).all()

        peer_ids = {
            (e.target_id if e.source_id == node_id else e.source_id) for e in edge_rows
        }
        peers: dict[str, NodeSummary] = {}
        if peer_ids:
            peer_rows = (
                await self._session.scalars(
                    select(NodeRow).where(
                        NodeRow.collection_id == collection_id, NodeRow.id.in_(peer_ids)
                    )
                )
            ).all()
            peers = {r.id: _summary(r) for r in peer_rows}

        outbound: list[RelatedEdge] = []
        inbound: list[RelatedEdge] = []
        for e in edge_rows:
            if e.source_id == node_id:
                peer_id = e.target_id
                bucket = outbound
            else:
                peer_id = e.source_id
                bucket = inbound
            bucket.append(
                RelatedEdge(
                    relation=RelationType(e.relation),
                    properties=dict(e.properties or {}),
                    peer=peers.get(peer_id),
                    peer_id=peer_id,
                )
            )
        return NodeDetail(node=_row_to_node(node_row), outbound=outbound, inbound=inbound)

    async def get_graph(self, alias: str, services: list[str] | None = None) -> GraphPayload:
        collection_id = await self._require_collection_id(alias)
        node_stmt = select(NodeRow).where(NodeRow.collection_id == collection_id)
        if services:
            node_stmt = node_stmt.where(NodeRow.service.in_(services))
        node_rows = (await self._session.scalars(node_stmt)).all()
        node_ids = {r.id for r in node_rows}

        edge_rows = (
            await self._session.scalars(
                select(EdgeRow).where(EdgeRow.collection_id == collection_id)
            )
        ).all()
        # only edges with both endpoints present — the payload is always a
        # consistent graph even under a service filter; dangling edges stay
        # queryable via NodeDetail
        edges = [
            _row_to_edge(e)
            for e in edge_rows
            if e.source_id in node_ids and e.target_id in node_ids
        ]
        return GraphPayload(
            collection_id=collection_id,
            nodes=[_row_to_node(r) for r in node_rows],
            edges=edges,
        )

    def to_networkx(self, payload: GraphPayload) -> "nx.MultiDiGraph[str]":
        return payload_to_networkx(payload)

    async def summary(self, alias: str) -> dict[str, Any]:
        """Counts by service/type/region + last run info (spec Section 9)."""
        run = await self.latest_collection(alias)
        if run is None:
            return {"last_run": None, "by_service": {}, "by_type": {}, "by_region": {}}
        counts_stmt = select(
            NodeRow.service, NodeRow.resource_type, NodeRow.region, func.count()
        ).where(NodeRow.collection_id == run.id).group_by(
            NodeRow.service, NodeRow.resource_type, NodeRow.region
        )
        by_service: dict[str, int] = {}
        by_type: dict[str, int] = {}
        by_region: dict[str, int] = {}
        for service, resource_type, region, count in await self._session.execute(counts_stmt):
            by_service[service] = by_service.get(service, 0) + count
            by_type[f"{service}:{resource_type}"] = (
                by_type.get(f"{service}:{resource_type}", 0) + count
            )
            by_region[region] = by_region.get(region, 0) + count
        return {
            "last_run": run.model_dump(mode="json"),
            "by_service": by_service,
            "by_type": by_type,
            "by_region": by_region,
        }

    async def graph_for_run(self, run: CollectionRun) -> GraphPayload:
        """Full graph snapshot for a specific run, dangling edges excluded
        (same consistency rule as get_graph)."""
        node_rows = (
            await self._session.scalars(
                select(NodeRow).where(NodeRow.collection_id == run.id)
            )
        ).all()
        node_ids = {r.id for r in node_rows}
        edge_rows = (
            await self._session.scalars(
                select(EdgeRow).where(EdgeRow.collection_id == run.id)
            )
        ).all()
        return GraphPayload(
            collection_id=run.id,
            nodes=[_row_to_node(r) for r in node_rows],
            edges=[
                _row_to_edge(e)
                for e in edge_rows
                if e.source_id in node_ids and e.target_id in node_ids
            ],
        )

    async def diff(
        self, alias: str, run_a: str, run_b: str, *, include_noise: bool = False
    ) -> "GraphDiff":
        """Compare two collection snapshots (Phase 6 spec Section 2).

        Both runs must belong to `alias`. Runs are auto-ordered so `a` is the
        older snapshot regardless of argument order.
        """
        # local import: atlas.diff imports this module at import time
        from atlas.diff.compare import compute_diff

        a = await self.get_run(run_a)
        b = await self.get_run(run_b)
        for run_id, run in ((run_a, a), (run_b, b)):
            if run is None:
                raise RunNotFoundError(f"unknown collection run {run_id!r}")
            if run.account_alias != alias:
                raise RunNotFoundError(
                    f"run {run_id!r} does not belong to account {alias!r}"
                )
        assert a is not None and b is not None
        if a.started_at > b.started_at:
            a, b = b, a
        payload_a = await self.graph_for_run(a)
        payload_b = await self.graph_for_run(b)
        return compute_diff(a, b, payload_a, payload_b, include_noise=include_noise)
