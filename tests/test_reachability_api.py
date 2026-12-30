"""Reachability API: POST /accounts/{alias}/reachability end-to-end."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.db import engine as engine_module
from atlas.db.models import CollectionRunRow
from tests.conftest import NOW
from tests.fixtures.network import NetworkFixture, nacl_allow_all

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ALIAS = "acme"
RUN = "run-reach"


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def _seed(db_sessionmaker: async_sessionmaker[AsyncSession], fx: NetworkFixture) -> None:
    nodes, edges = fx.to_rows(RUN, NOW)
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias=ALIAS, account_id="123456789012", role_arn="arn:x", regions=["us-east-1"])
        )
        db.add(CollectionRunRow(id=RUN, account_alias=ALIAS, status="success",
                                started_at=NOW, finished_at=NOW))
        for row in (*nodes, *edges):
            db.add(row)
        await db.commit()


def _reachable_fixture() -> NetworkFixture:
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.sg("sg-db", "vpc-a")
    fx.allow_ingress("sg-db", "sg-web", protocol="tcp", from_port=5432, to_port=5432)
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    fx.instance("db", "sub-a1", ["sg-db"], "10.0.1.20")
    return fx


async def test_reachable_verdict(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    fx = _reachable_fixture()
    await _seed(db_sessionmaker, fx)
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability",
        json={"source_id": fx.instance_id("web"), "destination_id": fx.instance_id("db"),
              "protocol": "tcp", "port": 5432},
        headers=AUTH,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"] == "reachable"
    assert body["collection_id"] == RUN
    assert body["source"]["id"] == fx.instance_id("web")
    assert any(c["check"] == "sg_ingress" and c["status"] == "pass" for c in body["checks"])


async def test_blocked_verdict_carries_fix(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    fx = _reachable_fixture()
    await _seed(db_sessionmaker, fx)
    # ask for a port nobody permits → blocked, with a fix
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability",
        json={"source_id": fx.instance_id("web"), "destination_id": fx.instance_id("db"),
              "protocol": "tcp", "port": 3306},
        headers=AUTH,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["verdict"] == "blocked"
    assert body["blockers"]
    assert any("authorize-security-group-ingress" in f["cli"] for f in body["fixes"])


async def test_port_required_for_tcp(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker, _reachable_fixture())
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability",
        json={"source_id": "x", "destination_id": "y", "protocol": "tcp"},
        headers=AUTH,
    )
    assert resp.status_code == 422


async def test_unknown_account_404(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/accounts/nope/reachability",
        json={"source_id": "x", "destination_id": "y", "protocol": "icmp"},
        headers=AUTH,
    )
    assert resp.status_code == 404


async def test_requires_auth(client: AsyncClient) -> None:
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability",
        json={"source_id": "x", "destination_id": "y", "protocol": "icmp"},
    )
    assert resp.status_code == 401


# --- analyzer escalation -----------------------------------------------------


async def test_verify_maps_analyzer_verdict(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fx = _reachable_fixture()
    await _seed(db_sessionmaker, fx)

    captured: dict[str, str] = {}

    def fake_run(account, region, source_eni, dest_eni, query):  # type: ignore[no-untyped-def]
        captured["source_eni"] = source_eni
        captured["dest_eni"] = dest_eni
        return {"Status": "succeeded", "NetworkPathFound": True,
                "NetworkInsightsAnalysisId": "nia-1", "ForwardPathComponents": []}

    from atlas.api.routes import reachability as reach_route

    monkeypatch.setattr(reach_route, "run_network_insights", fake_run)
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability/verify",
        json={"source_id": fx.instance_id("web"), "destination_id": fx.instance_id("db"),
              "protocol": "tcp", "port": 5432},
        headers=AUTH,
    )
    assert resp.status_code == 200
    assert resp.json()["verdict"] == "reachable"
    # instances resolved to their ENIs before the AWS call
    assert captured["source_eni"] == "eni-web"
    assert captured["dest_eni"] == "eni-db"


async def test_verify_rejects_icmp(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker, _reachable_fixture())
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability/verify",
        json={"source_id": "x", "destination_id": "y", "protocol": "icmp"},
        headers=AUTH,
    )
    assert resp.status_code == 422


async def test_verify_422_when_endpoint_has_no_eni(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    fx = _reachable_fixture()
    fx.db_instance("orders", ["sub-a1"], ["sg-db"])  # RDS: no ENI node
    await _seed(db_sessionmaker, fx)
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability/verify",
        json={"source_id": fx.instance_id("web"), "destination_id": fx.db_id("orders"),
              "protocol": "tcp", "port": 5432},
        headers=AUTH,
    )
    assert resp.status_code == 422
    assert "no ENI" in resp.json()["error"]["message"]


async def test_verify_maps_aws_error_to_502(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AWS ClientError (e.g. missing tiros:CreateQuery) surfaces as a clean 502."""
    from botocore.exceptions import ClientError

    fx = _reachable_fixture()
    await _seed(db_sessionmaker, fx)

    def fake_run(account, region, source_eni, dest_eni, query):  # type: ignore[no-untyped-def]
        raise ClientError(
            {"Error": {"Code": "NetworkInsights.AccessDenied",
                       "Message": "You are not authorized to perform tiros:CreateQuery"}},
            "StartNetworkInsightsAnalysis",
        )

    from atlas.api.routes import reachability as reach_route

    monkeypatch.setattr(reach_route, "run_network_insights", fake_run)
    resp = await client.post(
        f"/api/v1/accounts/{ALIAS}/reachability/verify",
        json={"source_id": fx.instance_id("web"), "destination_id": fx.instance_id("db"),
              "protocol": "tcp", "port": 5432},
        headers=AUTH,
    )
    assert resp.status_code == 502
    assert "tiros:CreateQuery" in resp.json()["error"]["message"]
