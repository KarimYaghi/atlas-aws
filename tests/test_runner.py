"""Runner behavior: fail-soft (P5), dedupe, dangling-edge pass, stats."""

from typing import ClassVar

import boto3
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.collectors.base import (
    CollectionContext,
    CollectionResult,
    CollectionRunner,
    Collector,
    CollectorRegistry,
)
from atlas.core.registry import Account
from atlas.core.schema import Edge, Node, RelationType, make_edge_id
from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow


def _node(ctx: CollectionContext, node_id: str, service: str = "fake") -> Node:
    return Node(
        id=node_id,
        account_id="123456789012",
        region="us-east-1",
        service=service,
        resource_type="thing",
        name=node_id,
        collected_at=ctx.collected_at,
        collection_id=ctx.run_id,
    )


class GoodCollector(Collector):
    service: ClassVar[str] = "fake"
    regional: ClassVar[bool] = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        nodes = [_node(ctx, "node-a"), _node(ctx, "node-b")]
        edges = [
            Edge(
                id=make_edge_id("node-a", RelationType.CONTAINS, "node-b"),
                source_id="node-a",
                target_id="node-b",
                relation=RelationType.CONTAINS,
                collected_at=ctx.collected_at,
                collection_id=ctx.run_id,
            ),
            # Points at a node no collector emits → must be flagged dangling.
            Edge(
                id=make_edge_id("node-a", RelationType.ATTACHED_TO, "node-missing"),
                source_id="node-a",
                target_id="node-missing",
                relation=RelationType.ATTACHED_TO,
                collected_at=ctx.collected_at,
                collection_id=ctx.run_id,
            ),
        ]
        return CollectionResult(nodes=nodes, edges=edges)


class GlobalDuplicateCollector(Collector):
    """Emits node-a again (global) — runner must dedupe by id."""

    service: ClassVar[str] = "fakeglobal"
    regional: ClassVar[bool] = False

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        assert region == "global"
        return CollectionResult(nodes=[_node(ctx, "node-a", service="fakeglobal")])


class BrokenCollector(Collector):
    service: ClassVar[str] = "broken"
    regional: ClassVar[bool] = True

    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult:
        raise RuntimeError("permissions missing for this service")


ACCOUNT = Account(
    alias="acme",
    account_id="123456789012",
    role_arn="arn:aws:iam::123456789012:role/AtlasReadOnlyRole",
    regions=["us-east-1"],
)


async def _register_account(db_sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    from atlas.core.registry import AccountRegistry

    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(ACCOUNT)


async def test_run_fail_soft_dedupe_and_dangling(
    moto_aws: None, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _register_account(db_sessionmaker)
    registry = CollectorRegistry()
    registry.register(GoodCollector)
    registry.register(GlobalDuplicateCollector)
    registry.register(BrokenCollector)

    runner = CollectionRunner(db_sessionmaker, registry=registry, max_workers=4)
    run_id = await runner.run(ACCOUNT)

    async with db_sessionmaker() as db:
        run = await db.get(CollectionRunRow, run_id)
        assert run is not None
        assert run.status == "partial"  # broken collector recorded, run not aborted
        assert run.finished_at is not None
        assert run.stats["nodes"] == 2  # node-a deduped
        assert run.stats["edges"] == 2
        assert run.stats["duration_s"] >= 0
        assert len(run.errors) == 1
        assert run.errors[0]["service"] == "broken"
        assert "permissions missing" in run.errors[0]["message"]

        nodes = (await db.scalars(select(NodeRow))).all()
        assert {n.id for n in nodes} == {"node-a", "node-b"}

        edges = (await db.scalars(select(EdgeRow))).all()
        by_target = {e.target_id: e for e in edges}
        assert by_target["node-missing"].properties.get("dangling") is True
        assert "dangling" not in by_target["node-b"].properties


async def test_run_all_good_is_success(
    moto_aws: None, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _register_account(db_sessionmaker)
    registry = CollectorRegistry()
    registry.register(GoodCollector)

    runner = CollectionRunner(db_sessionmaker, registry=registry)
    run_id = await runner.run(ACCOUNT)

    async with db_sessionmaker() as db:
        run = await db.get(CollectionRunRow, run_id)
        assert run is not None
        assert run.status == "success"
        assert run.stats["per_service"] == {"fake": {"nodes": 2}}
