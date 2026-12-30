"""EC2 pricing explorer: catalogs, quote math, SP/spot filtering, API routes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.ai.ec2_pricing import (
    MAX_COMBOS,
    Ec2PricingExplorer,
    Ec2QuoteRequest,
)
from atlas.ai.pricing import PricingService
from atlas.config import get_settings
from atlas.db import engine as engine_module

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _product(
    instance_type: str = "t3.large",
    os: str = "Linux",
    od_usd: str = "0.10",
    license_model: str = "No License required",
    reserved: bool = True,
) -> str:
    terms: dict[str, Any] = {
        "OnDemand": {"od": {"priceDimensions": {"d": {
            "unit": "Hrs", "pricePerUnit": {"USD": od_usd},
            "description": f"On Demand {os} {instance_type}",
        }}}},
    }
    if reserved:
        terms["Reserved"] = {
            # 1yr standard No Upfront: hourly only
            "r1": {
                "termAttributes": {
                    "LeaseContractLength": "1yr", "OfferingClass": "standard",
                    "PurchaseOption": "No Upfront",
                },
                "priceDimensions": {"h": {"unit": "Hrs", "pricePerUnit": {"USD": "0.06"}}},
            },
            # 3yr standard All Upfront: quantity only
            "r3": {
                "termAttributes": {
                    "LeaseContractLength": "3yr", "OfferingClass": "standard",
                    "PurchaseOption": "All Upfront",
                },
                "priceDimensions": {
                    "q": {"unit": "Quantity", "pricePerUnit": {"USD": "1051.20"}},
                    "h": {"unit": "Hrs", "pricePerUnit": {"USD": "0"}},
                },
            },
        }
    return json.dumps({
        "product": {"attributes": {
            "instanceType": instance_type, "vcpu": "2", "memory": "8 GiB",
            "operatingSystem": os, "licenseModel": license_model,
        }},
        "terms": terms,
    })


class FakePricingClient:
    def __init__(self, price_list: list[str] | None = None) -> None:
        self.price_list = price_list or [_product()]
        self.product_calls = 0
        self.attr_calls = 0

    def get_products(self, **kwargs: Any) -> dict[str, Any]:
        self.product_calls += 1
        return {"PriceList": self.price_list}

    def get_attribute_values(self, **kwargs: Any) -> dict[str, Any]:
        self.attr_calls += 1
        values = {
            "instanceType": ["t3.large", "t3.micro", "m5.large", "u-6tb1.metal"],
            "regionCode": ["us-east-1", "eu-west-1"],
            "operatingSystem": ["Linux", "NA", "Windows", "RHEL"],
        }[kwargs["AttributeName"]]
        return {"AttributeValues": [{"Value": v} for v in values]}

    def describe_services(self, **kwargs: Any) -> dict[str, Any]:
        return {"Services": [{"ServiceCode": "AmazonEC2"}]}


def _sp_result(
    usage: str = "BoxUsage:t3.large",
    os: str = "Linux/UNIX",
    tenancy: str = "shared",
    plan_type: str = "Compute",
    duration: int = 31536000,
    payment: str = "No Upfront",
    rate: str = "0.05",
    operation: str = "RunInstances",
) -> dict[str, Any]:
    return {
        "usageType": usage,
        "operation": operation,
        "rate": rate,
        "savingsPlanOffering": {
            "planType": plan_type, "durationSeconds": duration, "paymentOption": payment,
        },
        "properties": [
            {"name": "instanceType", "value": usage.split(":", 1)[-1]},
            {"name": "region", "value": "us-east-1"},
            {"name": "productDescription", "value": os},
            {"name": "tenancy", "value": tenancy},
        ],
    }


class FakeSpClient:
    def __init__(self, results: list[dict[str, Any]]) -> None:
        self.results = results
        self.calls = 0

    def describe_savings_plans_offering_rates(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {"searchResults": self.results}


class FakeEc2Client:
    def __init__(self, history: list[dict[str, Any]]) -> None:
        self.history = history

    def describe_spot_price_history(self, **kwargs: Any) -> dict[str, Any]:
        return {"SpotPriceHistory": self.history}


def _explorer(
    db: AsyncSession,
    pricing: FakePricingClient | None = None,
    sp: FakeSpClient | None = None,
    ec2: FakeEc2Client | None = None,
) -> Ec2PricingExplorer:
    return Ec2PricingExplorer(
        PricingService(db, pricing or FakePricingClient()),
        sp,
        lambda region: ec2,
    )


# --- options ------------------------------------------------------------------


async def test_options_catalogs_and_cache(db_session: AsyncSession) -> None:
    client = FakePricingClient()
    explorer = _explorer(db_session, pricing=client)
    opts = await explorer.options()
    assert opts.families == ["m5", "t3", "u-6tb1"]
    assert opts.types_by_family["t3"] == ["t3.large", "t3.micro"]
    # NA dropped, OS_MAP order kept
    assert opts.operating_systems == ["Linux", "Windows", "RHEL"]
    assert opts.regions == ["eu-west-1", "us-east-1"]
    assert "spot" in opts.purchase_options

    calls = client.attr_calls
    again = await explorer.options()  # second read comes from pricing_cache
    assert client.attr_calls == calls
    assert again.families == opts.families


# --- quote: on-demand + reserved ------------------------------------------------


async def test_quote_od_and_reserved_math(db_session: AsyncSession) -> None:
    explorer = _explorer(db_session)
    res = await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"], operating_systems=["Linux"],
        regions=["us-east-1"],
        purchase_options=["on_demand", "reserved_1y", "reserved_3y"],
    ))
    by_option = {r.option: r for r in res.rows}
    od = by_option["on_demand"]
    assert od.effective_hourly_usd == pytest.approx(0.10)
    assert od.monthly_usd == pytest.approx(73.0)
    assert od.vcpu == "2" and od.memory == "8 GiB"
    assert od.savings_pct is None

    r1 = by_option["reserved_1y"]
    assert r1.payment_option == "No Upfront"
    assert r1.effective_hourly_usd == pytest.approx(0.06)
    assert r1.savings_pct == pytest.approx(40.0)

    r3 = by_option["reserved_3y"]  # 1051.20 upfront / 26280h = 0.04/h
    assert r3.upfront_usd == pytest.approx(1051.20)
    assert r3.effective_hourly_usd == pytest.approx(0.04)
    assert r3.savings_pct == pytest.approx(60.0)


async def test_quote_picks_all_in_license_model(db_session: AsyncSession) -> None:
    # BYOL and "Infrastructure" exclude the Windows license — the bundled
    # "No License required" product is the true all-in hourly cost
    byol = _product(os="Windows", od_usd="0.05", license_model="Bring your own license")
    infra = _product(
        os="Windows", od_usd="0.1664", license_model="License Included - Infrastructure"
    )
    bundled = _product(os="Windows", od_usd="0.24", license_model="No License required")
    explorer = _explorer(db_session, pricing=FakePricingClient([byol, infra, bundled]))
    res = await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"], operating_systems=["Windows"],
        regions=["us-east-1"], purchase_options=["on_demand"],
    ))
    assert res.rows[0].effective_hourly_usd == pytest.approx(0.24)


# --- quote: savings plans -------------------------------------------------------


async def test_quote_savings_plans_filtering(db_session: AsyncSession) -> None:
    sp = FakeSpClient([
        _sp_result(rate="0.05"),
        # ":box" op = rate without the OS license — must be excluded even
        # though it is the cheapest candidate
        _sp_result(rate="0.001", operation="RunInstances:0002:box"),
        _sp_result(usage="UnusedBox:t3.large", rate="0.01"),  # unused bucket: dropped
        _sp_result(usage="DedicatedUsage:t3.large", tenancy="dedicated", rate="0.02"),
        _sp_result(usage="EU-BoxUsage:t3.large", rate="0.04"),  # region prefix ok
        _sp_result(plan_type="EC2Instance", rate="0.045"),  # not requested: dropped
        _sp_result(os="Windows", rate="0.09"),  # OS not requested: dropped
    ])
    explorer = _explorer(db_session, sp=sp)
    res = await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"], operating_systems=["Linux"],
        regions=["us-east-1"], purchase_options=["compute_sp_1y"],
    ))
    sp_rows = [r for r in res.rows if r.option == "compute_sp_1y"]
    assert len(sp_rows) == 1
    row = sp_rows[0]
    assert row.os == "Linux" and row.term == "1yr"
    assert row.effective_hourly_usd == pytest.approx(0.04)  # min of 0.05/0.06/0.04
    assert row.savings_pct == pytest.approx(60.0)  # vs the 0.10 OD baseline

    # cached now — a second identical quote makes no further SP calls
    calls = sp.calls
    await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"], operating_systems=["Linux"],
        regions=["us-east-1"], purchase_options=["compute_sp_1y"],
    ))
    assert sp.calls == calls


async def test_quote_sp_client_missing_notes(db_session: AsyncSession) -> None:
    explorer = _explorer(db_session, sp=None)
    res = await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"], operating_systems=["Linux"],
        regions=["us-east-1"], purchase_options=["compute_sp_1y"],
    ))
    assert not [r for r in res.rows if r.option == "compute_sp_1y"]
    assert any("savings plan" in n for n in res.notes)


# --- quote: spot ----------------------------------------------------------------


async def test_quote_spot_min_az_and_unsupported_os(db_session: AsyncSession) -> None:
    ec2 = FakeEc2Client([
        {"InstanceType": "t3.large", "ProductDescription": "Linux/UNIX",
         "AvailabilityZone": "us-east-1a", "SpotPrice": "0.034"},
        {"InstanceType": "t3.large", "ProductDescription": "Linux/UNIX",
         "AvailabilityZone": "us-east-1d", "SpotPrice": "0.031"},
    ])
    explorer = _explorer(db_session, ec2=ec2)
    res = await explorer.quote(Ec2QuoteRequest(
        instance_types=["t3.large"],
        operating_systems=["Linux", "Ubuntu Pro"],
        regions=["us-east-1"], purchase_options=["spot"],
    ))
    spot_rows = [r for r in res.rows if r.option == "spot"]
    assert len(spot_rows) == 1
    assert spot_rows[0].effective_hourly_usd == pytest.approx(0.031)
    assert spot_rows[0].detail == "us-east-1d"
    assert any("Ubuntu Pro" in n for n in res.notes)


# --- guards ---------------------------------------------------------------------


async def test_quote_combo_cap(db_session: AsyncSession) -> None:
    types = [f"x{i}.large" for i in range(MAX_COMBOS + 1)]
    with pytest.raises(ValueError, match="combinations"):
        await _explorer(db_session).quote(Ec2QuoteRequest(
            instance_types=types, operating_systems=["Linux"],
            regions=["us-east-1"], purchase_options=["on_demand"],
        ))


async def test_quote_unknown_purchase_option(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="unknown purchase options"):
        await _explorer(db_session).quote(Ec2QuoteRequest(
            instance_types=["t3.large"], operating_systems=["Linux"],
            regions=["us-east-1"], purchase_options=["dedicated_host"],
        ))


# --- API ------------------------------------------------------------------------


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("ATLAS_API_TOKEN", TOKEN)
    get_settings.cache_clear()
    engine_module.set_session_factory(db_sessionmaker)
    from atlas.api.routes import pricing as pricing_route

    monkeypatch.setattr(pricing_route, "_client", FakePricingClient())
    monkeypatch.setattr(pricing_route, "_sp_client", FakeSpClient([_sp_result()]))
    monkeypatch.setattr(pricing_route, "_ec2_client_for", lambda region: FakeEc2Client([]))
    monkeypatch.setattr(pricing_route, "_availability", None)
    from atlas.api.main import create_app

    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    get_settings.cache_clear()


async def test_options_endpoint(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/pricing/ec2/options", headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert "t3" in body["families"]
    assert (await client.get("/api/v1/pricing/ec2/options")).status_code == 401


async def test_quote_endpoint_and_cap(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/pricing/ec2/quote", headers=AUTH,
        json={
            "instance_types": ["t3.large"], "operating_systems": ["Linux"],
            "regions": ["us-east-1"],
            "purchase_options": ["on_demand", "compute_sp_1y"],
        },
    )
    assert resp.status_code == 200
    options = {r["option"] for r in resp.json()["rows"]}
    assert options == {"on_demand", "compute_sp_1y"}

    too_many = await client.post(
        "/api/v1/pricing/ec2/quote", headers=AUTH,
        json={
            "instance_types": [f"x{i}.large" for i in range(MAX_COMBOS + 1)],
            "operating_systems": ["Linux"], "regions": ["us-east-1"],
            "purchase_options": ["on_demand"],
        },
    )
    assert too_many.status_code == 422
