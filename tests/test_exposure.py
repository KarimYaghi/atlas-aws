"""Exposure computation + endpoint (spec Section 3).

Exposed requires ALL of: world-open SG ingress, a public IP / internet-facing,
and a subnet route to an IGW. Removing any one must clear the finding.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.analysis.exposure import compute_exposure
from atlas.config import get_settings
from atlas.core.registry import Account, AccountRegistry
from atlas.db import engine as engine_module
from atlas.db.models import CollectionRunRow
from tests.conftest import NOW
from tests.fixtures.network import NetworkFixture, nacl_allow_all

CID = "run-exp"


def _public_subnet(fx: NetworkFixture) -> None:
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("pub", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-pub", "vpc-a")
    fx.associate_rtb("pub", "rtb-pub")
    igw = fx.igw("igw-a", "vpc-a")
    fx.route("rtb-pub", "0.0.0.0/0", igw)
    fx.nacl("nacl-pub", ["pub"], nacl_allow_all())


def _private_subnet(fx: NetworkFixture) -> None:
    fx.subnet("priv", "vpc-a", "10.0.2.0/24")
    fx.route_table("rtb-priv", "vpc-a")
    fx.associate_rtb("priv", "rtb-priv")  # no IGW route


def test_public_ssh_is_exposed_admin() -> None:
    fx = NetworkFixture()
    _public_subnet(fx)
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=22, to_port=22)
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10", public_ip="1.2.3.4")

    report = compute_exposure(fx.g, CID, computed_at=NOW)
    assert len(report.resources) == 1
    res = report.resources[0]
    assert res.node_id == fx.instance_id("web")
    assert res.severity == "open_admin"
    assert res.public_ip == "1.2.3.4"
    assert res.open_ports[0].from_port == 22
    assert res.path[0] == "0.0.0.0/0"
    assert "sg-web" in res.path[1] and "22" in res.path[1]
    assert res.sg_rule_ids


def test_no_public_ip_not_exposed() -> None:
    fx = NetworkFixture()
    _public_subnet(fx)
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=443, to_port=443)
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10")  # no public IP

    report = compute_exposure(fx.g, CID, computed_at=NOW)
    assert report.resources == []


def test_no_igw_route_not_exposed() -> None:
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    _private_subnet(fx)
    fx.nacl("nacl-priv", ["priv"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=443, to_port=443)
    # public IP but the subnet has no route to an IGW → not reachable from outside
    fx.instance("web", "priv", ["sg-web"], "10.0.2.10", public_ip="1.2.3.4")

    report = compute_exposure(fx.g, CID, computed_at=NOW)
    assert report.resources == []


def test_service_port_severity() -> None:
    fx = NetworkFixture()
    _public_subnet(fx)
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=443, to_port=443)
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10", public_ip="1.2.3.4")

    report = compute_exposure(fx.g, CID, computed_at=NOW)
    assert report.resources[0].severity == "open_service"


def test_internet_facing_alb_exposed() -> None:
    fx = NetworkFixture()
    _public_subnet(fx)
    fx.sg("sg-alb", "vpc-a")
    fx.allow_ingress("sg-alb", "0.0.0.0/0", protocol="tcp", from_port=443, to_port=443)
    fx.load_balancer("edge", ["pub"], ["sg-alb"], lb_type="application", scheme="internet-facing")

    report = compute_exposure(fx.g, CID, computed_at=NOW)
    assert len(report.resources) == 1
    assert report.resources[0].resource_type == "load-balancer"
    assert report.resources[0].severity == "open_service"


# --- API ---------------------------------------------------------------------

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


async def test_exposure_endpoint(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    fx = NetworkFixture()
    _public_subnet(fx)
    fx.sg("sg-web", "vpc-a")
    fx.allow_ingress("sg-web", "0.0.0.0/0", protocol="tcp", from_port=22, to_port=22)
    fx.instance("web", "pub", ["sg-web"], "10.0.1.10", public_ip="1.2.3.4")
    nodes, edges = fx.to_rows("run-exp-api", NOW)
    async with db_sessionmaker() as db:
        await AccountRegistry(db).add(
            Account(alias=ALIAS, account_id="123456789012", role_arn="arn:x", regions=["us-east-1"])
        )
        db.add(CollectionRunRow(id="run-exp-api", account_alias=ALIAS, status="success",
                                started_at=NOW, finished_at=NOW))
        for row in (*nodes, *edges):
            db.add(row)
        await db.commit()

    resp = await client.get(f"/api/v1/accounts/{ALIAS}/exposure", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["collection_id"] == "run-exp-api"
    assert len(body["resources"]) == 1
    assert body["resources"][0]["severity"] == "open_admin"

    # unknown account → 404; missing auth → 401
    assert (await client.get("/api/v1/accounts/nope/exposure", headers=AUTH)).status_code == 404
    assert (await client.get(f"/api/v1/accounts/{ALIAS}/exposure")).status_code == 401
