"""Diff API + GraphStore.diff DB round trip (Phase 6 spec 2.4)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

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


def _scenario(fx: NetworkFixture, *, world_ssh: bool) -> None:
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("pub", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-pub", "vpc-a")
    fx.associate_rtb("pub", "rtb-pub")
    igw = fx.igw("igw-a", "vpc-a")
    fx.route("rtb-pub", "0.0.0.0/0", igw)
    fx.nacl("nacl-pub", ["pub"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10", public_ip="1.2.3.4")
    if world_ssh:
        fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=22, to_port=22)


async def _seed(db_sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Two runs an hour apart: run-1 clean, run-2 with a world-open SSH rule."""
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias=ALIAS, account_id="123456789012", role_arn="arn:x",
                    regions=["us-east-1"])
        )
        for run_id, offset, world_ssh in (("run-1", 0, False), ("run-2", 1, True)):
            fx = NetworkFixture()
            _scenario(fx, world_ssh=world_ssh)
            nodes, edges = fx.to_rows(run_id, NOW + timedelta(hours=offset))
            db.add(CollectionRunRow(
                id=run_id, account_alias=ALIAS, status="success",
                started_at=NOW + timedelta(hours=offset),
                finished_at=NOW + timedelta(hours=offset, minutes=5),
            ))
            for row in (*nodes, *edges):
                db.add(row)
        await db.commit()


async def test_runs_endpoint_lists_newest_first(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    resp = await client.get(f"/api/v1/accounts/{ALIAS}/runs", headers=AUTH)
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert [r["id"] for r in runs] == ["run-2", "run-1"]


async def test_diff_explicit_pair(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    resp = await client.get(
        f"/api/v1/accounts/{ALIAS}/diff", params={"a": "run-1", "b": "run-2"}, headers=AUTH
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["run_a"]["id"] == "run-1" and body["run_b"]["id"] == "run-2"
    added = body["added_edges"]
    assert any(e["relation"] == "ALLOWS" and e["significance"] == "security" for e in added)
    newly = body["exposure_delta"]["newly_exposed"]
    assert len(newly) == 1 and newly[0]["severity"] == "open_admin"


async def test_diff_auto_orders_runs(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    resp = await client.get(
        f"/api/v1/accounts/{ALIAS}/diff", params={"a": "run-2", "b": "run-1"}, headers=AUTH
    )
    assert resp.status_code == 200
    body = resp.json()
    # a is always the older run regardless of argument order
    assert body["run_a"]["id"] == "run-1" and body["run_b"]["id"] == "run-2"


async def test_diff_since_window_defaults_b_to_latest(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    # a very wide window resolves a to the oldest run at/before that time
    resp = await client.get(
        f"/api/v1/accounts/{ALIAS}/diff",
        params={"since": (NOW + timedelta(minutes=1)).isoformat()},
        headers=AUTH,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["run_a"]["id"] == "run-1" and body["run_b"]["id"] == "run-2"


async def test_diff_errors(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await _seed(db_sessionmaker)
    base = f"/api/v1/accounts/{ALIAS}/diff"
    # no params at all
    assert (await client.get(base, headers=AUTH)).status_code == 422
    # unparseable since
    resp = await client.get(base, params={"since": "yesterday-ish"}, headers=AUTH)
    assert resp.status_code == 422
    # unknown run id
    resp = await client.get(base, params={"a": "run-404"}, headers=AUTH)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "run_not_found"
    # run from another account
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias="other", account_id="222222222222", role_arn="arn:y", regions=[])
        )
        db.add(CollectionRunRow(id="run-other", account_alias="other", status="success",
                                started_at=NOW, finished_at=NOW))
        await db.commit()
    resp = await client.get(base, params={"a": "run-other"}, headers=AUTH)
    assert resp.status_code == 404
    # unknown account / missing auth
    assert (await client.get("/api/v1/accounts/nope/diff", headers=AUTH)).status_code == 404
    assert (await client.get(base)).status_code == 401
