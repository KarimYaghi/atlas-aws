"""API tests: token auth, account CRUD, collect flow, resources, graph."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.core.schema import RelationType
from atlas.db import engine as engine_module
from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow
from tests.conftest import NOW

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)

    from atlas.api.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
async def seeded_account(db_sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(
                alias="acme",
                account_id="123456789012",
                role_arn="arn:aws:iam::123456789012:role/AtlasReadOnlyRole",
                regions=["us-east-1"],
            )
        )
        db.add(CollectionRunRow(id="run-1", account_alias="acme", status="success",
                                started_at=NOW, finished_at=NOW,
                                stats={"nodes": 2, "edges": 1}))
        db.add(NodeRow(id="i-1", collection_id="run-1", account_id="123456789012",
                       region="us-east-1", service="ec2", resource_type="instance",
                       name="web-1", state="running", tags={"env": "prod"},
                       properties={}, collected_at=NOW))
        db.add(NodeRow(id="arn:aws:ec2:us-east-1:123456789012:subnet/subnet-1",
                       collection_id="run-1", account_id="123456789012",
                       region="us-east-1", service="vpc", resource_type="subnet",
                       name="public-a", tags={}, properties={}, collected_at=NOW))
        db.add(EdgeRow(id="e1", collection_id="run-1", source_id="i-1",
                       target_id="arn:aws:ec2:us-east-1:123456789012:subnet/subnet-1",
                       relation=RelationType.IN_SUBNET.value, properties={},
                       collected_at=NOW))
        await db.commit()


async def test_healthz_open_everything_else_locked(client: AsyncClient) -> None:
    assert (await client.get("/healthz")).status_code == 200
    resp = await client.get("/api/v1/accounts")
    assert resp.status_code == 401
    resp = await client.get("/api/v1/accounts", headers={"Authorization": "Bearer wrong"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "http_error"


async def test_account_crud(client: AsyncClient) -> None:
    payload = {
        "alias": "acme",
        "account_id": "123456789012",
        "role_arn": "arn:aws:iam::123456789012:role/AtlasReadOnlyRole",
        "regions": ["us-east-1", "eu-west-1"],
        "client_name": "ACME Corp",
    }
    resp = await client.post("/api/v1/accounts", json=payload, headers=AUTH)
    assert resp.status_code == 201
    assert resp.json()["alias"] == "acme"

    resp = await client.post("/api/v1/accounts", json=payload, headers=AUTH)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "account_exists"

    resp = await client.get("/api/v1/accounts", headers=AUTH)
    assert resp.status_code == 200
    listing = resp.json()
    assert len(listing) == 1
    assert listing[0]["account"]["alias"] == "acme"
    assert listing[0]["last_run"] is None

    resp = await client.delete("/api/v1/accounts/acme", headers=AUTH)
    assert resp.status_code == 204
    resp = await client.delete("/api/v1/accounts/acme", headers=AUTH)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "account_not_found"


async def test_resources_and_filters(client: AsyncClient, seeded_account: None) -> None:
    resp = await client.get("/api/v1/accounts/acme/resources", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json()["total"] == 2

    resp = await client.get(
        "/api/v1/accounts/acme/resources",
        params={"service": "ec2", "type": "instance", "tag": "env:prod", "q": "web"},
        headers=AUTH,
    )
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == "i-1"

    resp = await client.get(
        "/api/v1/accounts/acme/resources", params={"tag": "badformat"}, headers=AUTH
    )
    assert resp.status_code == 422

    resp = await client.get("/api/v1/accounts/nope/resources", headers=AUTH)
    assert resp.status_code == 404


async def test_node_detail_with_arn_path(client: AsyncClient, seeded_account: None) -> None:
    arn = "arn:aws:ec2:us-east-1:123456789012:subnet/subnet-1"
    resp = await client.get(f"/api/v1/accounts/acme/resources/{arn}", headers=AUTH)
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["node"]["name"] == "public-a"
    assert detail["inbound"][0]["peer"]["id"] == "i-1"
    assert detail["inbound"][0]["relation"] == "IN_SUBNET"

    resp = await client.get("/api/v1/accounts/acme/resources/i-unknown", headers=AUTH)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "node_not_found"


async def test_graph_and_summary(client: AsyncClient, seeded_account: None) -> None:
    resp = await client.get("/api/v1/accounts/acme/graph", headers=AUTH)
    assert resp.status_code == 200
    payload = resp.json()
    assert len(payload["nodes"]) == 2
    assert len(payload["edges"]) == 1

    resp = await client.get(
        "/api/v1/accounts/acme/graph", params={"services": "vpc"}, headers=AUTH
    )
    assert [n["service"] for n in resp.json()["nodes"]] == ["vpc"]

    resp = await client.get("/api/v1/accounts/acme/summary", headers=AUTH)
    summary = resp.json()
    assert summary["by_service"] == {"ec2": 1, "vpc": 1}
    assert summary["last_run"]["id"] == "run-1"


async def test_collect_flow_and_409(
    client: AsyncClient, seeded_account: None, moto_aws: None
) -> None:
    resp = await client.post("/api/v1/accounts/acme/collect", headers=AUTH)
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]

    # immediately visible as a run
    resp = await client.get(f"/api/v1/runs/{run_id}", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json()["status"] in {"running", "success", "partial"}

    # second start while running → 409
    resp2 = await client.post("/api/v1/accounts/acme/collect", headers=AUTH)
    if resp.json()["status"] == "running":
        assert resp2.status_code == 409

    # wait for the background task to finish
    import asyncio

    from atlas.api.routes.collect import _background_tasks

    for _ in range(100):
        if not _background_tasks:
            break
        await asyncio.sleep(0.1)

    resp = await client.get(f"/api/v1/runs/{run_id}", headers=AUTH)
    assert resp.json()["status"] in {"success", "partial"}
    assert resp.json()["stats"]["nodes"] > 0

    resp = await client.get("/api/v1/runs/nope", headers=AUTH)
    assert resp.status_code == 404
