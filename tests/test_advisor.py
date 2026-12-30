"""Advisor extracts + LLM pass + storage (spec Section 3), mocked LLM + pricing."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.ai.advisor import Advisor, _Index, build_cleansing_extract, build_cost_extract
from atlas.ai.pricing import PricingService
from atlas.config import get_settings
from atlas.core.graph import GraphStore
from atlas.core.schema import RelationType as R
from atlas.db import engine as engine_module
from atlas.db.models import RecommendationRow
from tests.fixtures.network import NetworkFixture, nacl_allow_all
from tests.test_tools import _seed

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _ebs_product(price: float) -> str:
    return json.dumps({
        "product": {"attributes": {"volumeApiName": "x"}},
        "terms": {"OnDemand": {"t": {"priceDimensions": {"d": {
            "unit": "GB-Mo", "pricePerUnit": {"USD": str(price)}, "description": "EBS",
        }}}}},
    })


class MapPricing:
    """Fake pricing client that returns a price based on the filter values."""

    def __init__(self, prices: dict[tuple[str, str], float]) -> None:
        self.prices = prices

    def get_products(self, **kwargs: Any) -> dict[str, Any]:
        for f in kwargs.get("Filters", []):
            hit = self.prices.get((f["Field"], f["Value"]))
            if hit is not None:
                return {"PriceList": [_ebs_product(hit)]}
        return {"PriceList": []}


def _graph_with_waste() -> NetworkFixture:
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("sub-a1", "vpc-a", "10.0.1.0/24")
    fx.route_table("rtb-a1", "vpc-a")
    fx.associate_rtb("sub-a1", "rtb-a1")
    fx.nacl("nacl-a1", ["sub-a1"], nacl_allow_all())
    fx.sg("sg-web", "vpc-a")
    fx.instance("web", "sub-a1", ["sg-web"], "10.0.1.10")
    # a gp2 volume, unattached
    fx.node("vol-1", "ec2", "volume", name="data-vol", state="available",
            properties={"VolumeType": "gp2", "Size": 100})
    # an unassociated EIP
    fx.node("eip-1", "ec2", "eip", name="spare-ip", properties={"PublicIp": "1.2.3.4"})
    # an old snapshot
    old = (datetime.now(UTC) - timedelta(days=200)).isoformat()
    fx.node("snap-1", "ec2", "snapshot", name="old-snap",
            properties={"VolumeSize": 100, "StartTime": old})
    # a target group with a single healthy target (SPOF)
    fx.node("tg-1", "elbv2", "target-group", name="web-tg")
    fx.edge("tg-1", R.TARGETS, fx.instance_id("web"), {"health_state": "healthy"})
    return fx


async def _payload(db: AsyncSession, alias: str = "acme"):
    return await GraphStore(db).get_graph(alias)


# --- deterministic extracts + real pricing ----------------------------------


async def test_cost_extract_prices_gp2_to_gp3(db_session: AsyncSession) -> None:
    await _seed(db_session, _graph_with_waste())
    idx = _Index(await _payload(db_session))
    pricing = PricingService(db_session, MapPricing({
        ("volumeApiName", "gp2"): 0.10, ("volumeApiName", "gp3"): 0.08,
    }))
    extract = await build_cost_extract(idx, pricing)
    vol = next(v for v in extract["volumes"] if v["id"] == "vol-1")
    assert vol["type"] == "gp2" and vol["attached"] is False
    # (0.10 - 0.08) * 100 GB = 2.00/mo, computed in Python from real prices
    assert vol["gp2_to_gp3_monthly_savings_usd"] == pytest.approx(2.0)


async def test_cleansing_extract_finds_waste(db_session: AsyncSession) -> None:
    await _seed(db_session, _graph_with_waste())
    idx = _Index(await _payload(db_session))
    extract = build_cleansing_extract(idx)
    assert {v["id"] for v in extract["unattached_volumes"]} == {"vol-1"}
    assert {e["id"] for e in extract["unassociated_eips"]} == {"eip-1"}
    assert {s["id"] for s in extract["snapshots_over_90d"]} == {"snap-1"}


# --- LLM pass + storage + dedupe --------------------------------------------


def _fake_llm(recs: list[dict[str, Any]]) -> Any:
    text = json.dumps(recs)

    class FakeCreate:
        def __init__(self) -> None:
            self.calls = 0

        async def create(self, **kwargs: Any) -> NS:
            self.calls += 1
            return NS(content=[NS(type="text", text=text)],
                      usage=NS(input_tokens=100, output_tokens=50))

    return NS(messages=FakeCreate())


def _rec(title: str, ids: list[str]) -> dict[str, Any]:
    return {"title": title, "category": "cost", "severity": "medium",
            "resource_ids": ids, "rationale": "because", "action_cli": "aws ec2 ...",
            "monthly_estimate_usd": 2.0}


async def test_advise_stores_and_dedupes(db_session: AsyncSession) -> None:
    await _seed(db_session, _graph_with_waste())
    client = _fake_llm([_rec("Migrate gp2 to gp3", ["vol-1"])])
    pricing = PricingService(db_session, MapPricing({
        ("volumeApiName", "gp2"): 0.10, ("volumeApiName", "gp3"): 0.08,
    }))
    advisor = Advisor(db_session, client, pricing, model="m", max_tokens_per_turn=2000)

    out = await advisor.advise("acme")
    assert out["counts"] == {"cost": 1, "optimization": 1, "cleansing": 1}
    rows = (await db_session.scalars(select(RecommendationRow))).all()
    assert len(rows) == 3  # one per lens (same rec, different lens key)
    first_seen = {r.lens: r.first_seen for r in rows}

    # a second run must dedupe in place and preserve first_seen
    await advisor.advise("acme")
    rows2 = (await db_session.scalars(select(RecommendationRow))).all()
    assert len(rows2) == 3
    assert {r.lens: r.first_seen for r in rows2} == first_seen


async def test_advise_drops_invalid_items(db_session: AsyncSession) -> None:
    await _seed(db_session, _graph_with_waste())
    # one valid, one missing required fields → dropped defensively
    client = _fake_llm([
        _rec("Valid", ["vol-1"]),
        {"title": "bad", "severity": "nope"},  # invalid severity + missing fields
    ])
    advisor = Advisor(db_session, client, PricingService(db_session, None),
                      model="m", max_tokens_per_turn=2000)
    out = await advisor.advise("acme")
    assert out["counts"]["cost"] == 1  # invalid dropped


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    monkeypatch.setenv("ATLAS_ANTHROPIC_API_KEY", "sk-test")
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def test_advise_and_get_endpoints(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with db_sessionmaker() as db:
        await _seed(db, _graph_with_waste())
    from atlas.api.routes import advisor as advisor_route

    monkeypatch.setattr(
        advisor_route, "_anthropic_client",
        lambda key: _fake_llm([_rec("Migrate gp2 to gp3", ["vol-1"])]),
    )
    monkeypatch.setattr(advisor_route, "_pricing_client", None)

    resp = await client.post("/api/v1/accounts/acme/advise", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json()["counts"]["cost"] == 1

    got = await client.get("/api/v1/accounts/acme/recommendations", headers=AUTH)
    assert got.status_code == 200
    body = got.json()
    assert body["count"] == 3
    assert any(r["title"] == "Migrate gp2 to gp3" for r in body["recommendations"])
