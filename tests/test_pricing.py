"""Pricing service + cache + search endpoint (spec Section 4)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.ai.pricing import PricingService, parse_query
from atlas.config import get_settings
from atlas.db import engine as engine_module
from atlas.db.models import PricingCacheRow

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _product(instance_type: str = "t3.large", usd: str = "0.0832000000", unit: str = "Hrs") -> str:
    return json.dumps({
        "product": {"attributes": {
            "instanceType": instance_type, "vcpu": "2", "memory": "8 GiB",
            "operatingSystem": "Linux", "location": "US East (N. Virginia)",
        }},
        "terms": {"OnDemand": {"t": {"priceDimensions": {"d": {
            "unit": unit, "pricePerUnit": {"USD": usd},
            "description": f"$0.0832 per On Demand Linux {instance_type} Instance Hour",
        }}}}},
    })


class FakePricing:
    def __init__(self, price_list: list[str]) -> None:
        self.price_list = price_list
        self.calls = 0

    def get_products(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {"PriceList": self.price_list}

    def describe_services(self, **kwargs: Any) -> dict[str, Any]:
        # answers the route's availability probe
        return {"Services": [{"ServiceCode": "AmazonEC2"}]}


# --- parse_query -------------------------------------------------------------


def test_parse_query_ec2() -> None:
    p = parse_query("t3.large", "us-east-1")
    assert p.service_code == "AmazonEC2"
    assert p.filters["instanceType"] == "t3.large"
    assert p.region == "us-east-1"


def test_parse_query_region_token() -> None:
    p = parse_query("m5.xlarge eu-west-1", "us-east-1")
    assert p.region == "eu-west-1"
    assert p.filters["instanceType"] == "m5.xlarge"


def test_parse_query_rds_and_ebs() -> None:
    assert parse_query("db.r6g.large", "us-east-1").service_code == "AmazonRDS"
    ebs = parse_query("gp3", "us-east-1")
    assert ebs.filters["volumeApiName"] == "gp3"
    assert ebs.filters["productFamily"] == "Storage"


# --- service + cache ---------------------------------------------------------


async def test_get_ec2_price_caches(db_session: AsyncSession) -> None:
    client = FakePricing([_product()])
    svc = PricingService(db_session, client)
    assert await svc.get_ec2_price("t3.large", "us-east-1") == pytest.approx(0.0832)
    assert client.calls == 1
    # second call served from cache — client not hit again
    assert await svc.get_ec2_price("t3.large", "us-east-1") == pytest.approx(0.0832)
    assert client.calls == 1
    rows = (await db_session.scalars(select(PricingCacheRow))).all()
    assert len(rows) == 1


async def test_stale_cache_refetches(db_session: AsyncSession) -> None:
    db_session.add(PricingCacheRow(
        cache_key="ec2:t3.large:us-east-1:Linux", service_code="AmazonEC2",
        region="us-east-1", payload={"products": []},
        fetched_at=datetime.now(UTC) - timedelta(days=8),
    ))
    await db_session.commit()
    client = FakePricing([_product()])
    svc = PricingService(db_session, client)
    assert await svc.get_ec2_price("t3.large", "us-east-1") == pytest.approx(0.0832)
    assert client.calls == 1  # stale entry ignored, live API hit


async def test_search_computes_monthly(db_session: AsyncSession) -> None:
    svc = PricingService(db_session, FakePricing([_product()]))
    results = await svc.search("AmazonEC2", "us-east-1", {"instanceType": "t3.large"})
    assert len(results) == 1
    assert results[0].price_usd == pytest.approx(0.0832)
    assert results[0].monthly_usd == pytest.approx(0.0832 * 730, rel=1e-3)


async def test_no_client_returns_none(db_session: AsyncSession) -> None:
    svc = PricingService(db_session, None)
    assert not svc.available
    assert await svc.get_ec2_price("t3.large", "us-east-1") is None


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.routes import pricing as pricing_route

    monkeypatch.setattr(pricing_route, "_client", FakePricing([_product()]))
    monkeypatch.setattr(pricing_route, "_availability", None)  # reset cached probe
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def test_pricing_search_endpoint(client: AsyncClient) -> None:
    resp = await client.get(
        "/api/v1/pricing/search", params={"q": "t3.large", "region": "us-east-1"}, headers=AUTH
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["label"] == "EC2 t3.large"
    assert body["available"] is True
    assert body["results"][0]["price_usd"] == pytest.approx(0.0832)

    # requires auth
    assert (await client.get("/api/v1/pricing/search", params={"q": "x"})).status_code == 401
