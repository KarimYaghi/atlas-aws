"""GraphStore query behavior against a seeded snapshot."""

from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.core.graph import GraphStore, NoCollectionError, NodeNotFoundError
from atlas.core.registry import Account, AccountRegistry
from atlas.core.schema import RelationType
from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow
from tests.conftest import NOW

ALIAS = "acme"
RUN_OLD, RUN_NEW = "run-old", "run-new"


def _node_row(
    node_id: str, collection_id: str, service: str = "ec2",
    resource_type: str = "instance", name: str = "", state: str | None = "running",
    tags: dict | None = None, region: str = "us-east-1",
) -> NodeRow:
    return NodeRow(
        id=node_id, collection_id=collection_id, account_id="123456789012",
        region=region, service=service, resource_type=resource_type,
        name=name or node_id, state=state, tags=tags or {}, properties={"raw": True},
        collected_at=NOW,
    )


def _edge_row(
    source: str, relation: RelationType, target: str, collection_id: str,
    properties: dict | None = None,
) -> EdgeRow:
    return EdgeRow(
        id=f"{source}|{relation.value}|{target}", collection_id=collection_id,
        source_id=source, target_id=target, relation=relation.value,
        properties=properties or {}, collected_at=NOW,
    )


@pytest.fixture
async def seeded(db_sessionmaker: async_sessionmaker[AsyncSession]) -> async_sessionmaker:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias=ALIAS, account_id="123456789012", role_arn="arn:x")
        )
        db.add(CollectionRunRow(
            id=RUN_OLD, account_alias=ALIAS, status="success",
            started_at=NOW - timedelta(hours=2), finished_at=NOW - timedelta(hours=2),
        ))
        db.add(CollectionRunRow(
            id=RUN_NEW, account_alias=ALIAS, status="partial",
            started_at=NOW, finished_at=NOW,
        ))
        db.add(CollectionRunRow(
            id="run-running", account_alias=ALIAS, status="running",
            started_at=NOW + timedelta(minutes=5),
        ))
        # old run has a node that must NOT surface in "current graph" queries
        db.add(_node_row("i-old", RUN_OLD, name="old-instance"))
        # new run: instance in subnet, secured by sg, plus a dangling edge
        db.add(_node_row("i-1", RUN_NEW, name="web-1", tags={"env": "prod"}))
        db.add(_node_row("subnet-1", RUN_NEW, service="vpc", resource_type="subnet",
                         name="public-a", state=None))
        db.add(_node_row("sg-1", RUN_NEW, service="ec2", resource_type="security-group",
                         name="web-sg", state=None))
        db.add(_edge_row("i-1", RelationType.IN_SUBNET, "subnet-1", RUN_NEW))
        db.add(_edge_row("i-1", RelationType.SECURED_BY, "sg-1", RUN_NEW))
        db.add(_edge_row("i-1", RelationType.LAUNCHED_FROM, "ami-external", RUN_NEW,
                         {"dangling": True}))
        await db.commit()
    return db_sessionmaker


async def test_latest_collection_skips_running(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        run = await GraphStore(db).latest_collection(ALIAS)
        assert run is not None and run.id == RUN_NEW  # partial counts, running doesn't


async def test_get_nodes_filters(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        store = GraphStore(db)
        page = await store.get_nodes(ALIAS)
        assert {n.id for n in page.items} == {"i-1", "subnet-1", "sg-1"}
        assert page.total == 3

        assert (await store.get_nodes(ALIAS, service="vpc")).items[0].id == "subnet-1"
        assert (await store.get_nodes(ALIAS, resource_type="instance")).items[0].id == "i-1"
        assert (await store.get_nodes(ALIAS, state="running")).items[0].id == "i-1"
        assert (await store.get_nodes(ALIAS, tag=("env", "prod"))).items[0].id == "i-1"
        assert (await store.get_nodes(ALIAS, name_contains="web")).total == 2
        empty = await store.get_nodes(ALIAS, service="rds")
        assert empty.total == 0 and empty.items == []

        paged = await store.get_nodes(ALIAS, limit=2, offset=2)
        assert paged.total == 3 and len(paged.items) == 1


async def test_node_detail_membership(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        detail = await GraphStore(db).get_node("i-1", ALIAS)
        assert detail.node.name == "web-1"
        by_relation = {e.relation: e for e in detail.outbound}
        assert by_relation[RelationType.IN_SUBNET].peer is not None
        assert by_relation[RelationType.IN_SUBNET].peer.name == "public-a"
        assert by_relation[RelationType.SECURED_BY].peer.name == "web-sg"
        # dangling edge surfaces with peer=None but keeps the reference id
        dangling = by_relation[RelationType.LAUNCHED_FROM]
        assert dangling.peer is None and dangling.peer_id == "ami-external"

        subnet_detail = await GraphStore(db).get_node("subnet-1", ALIAS)
        assert subnet_detail.inbound[0].peer.id == "i-1"


async def test_get_graph_and_networkx(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        store = GraphStore(db)
        payload = await store.get_graph(ALIAS)
        assert payload.collection_id == RUN_NEW
        assert len(payload.nodes) == 3
        # dangling edge excluded from the payload → NetworkX loads cleanly
        assert len(payload.edges) == 2
        graph = store.to_networkx(payload)
        assert graph.number_of_nodes() == 3
        assert graph.number_of_edges() == 2
        assert graph.has_edge("i-1", "subnet-1")

        vpc_only = await store.get_graph(ALIAS, services=["vpc"])
        assert [n.id for n in vpc_only.nodes] == ["subnet-1"]
        assert vpc_only.edges == []


async def test_errors(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        store = GraphStore(db)
        with pytest.raises(NodeNotFoundError):
            await store.get_node("i-old", ALIAS)  # only in the superseded run


async def test_no_collection(db_sessionmaker: async_sessionmaker) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias="fresh", account_id="123456789012", role_arn="arn:x")
        )
        store = GraphStore(db)
        assert await store.latest_collection("fresh") is None
        with pytest.raises(NoCollectionError):
            await store.get_nodes("fresh")
        assert (await store.summary("fresh"))["last_run"] is None


async def test_summary(seeded: async_sessionmaker) -> None:
    async with seeded() as db:
        summary = await GraphStore(db).summary(ALIAS)
        assert summary["last_run"]["id"] == RUN_NEW
        assert summary["by_service"] == {"ec2": 2, "vpc": 1}
        assert summary["by_type"]["ec2:instance"] == 1
        assert summary["by_region"] == {"us-east-1": 3}
