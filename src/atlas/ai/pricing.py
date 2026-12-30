"""Pricing explorer over the AWS Price List Query API (spec Section 4).

The Price List API lives in us-east-1 and reads from the CALLER (the
atlas-operator user), never an assumed role — so it uses the base boto3 session.
Results are cached in Postgres with a 7-day TTL; a cache miss hits the live API,
parses the on-demand USD price, and stores it. The boto3 client is injectable so
tests never touch AWS.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import PricingCacheRow

CACHE_TTL = timedelta(days=7)
HOURS_PER_MONTH = 730


class PricingClient(Protocol):
    """The slice of the boto3 pricing client we use (lets tests inject a fake)."""

    def get_products(self, **kwargs: Any) -> dict[str, Any]: ...


class PriceResult(BaseModel):
    service_code: str
    description: str
    unit: str  # e.g. "Hrs", "GB-Mo"
    price_usd: float
    monthly_usd: float | None = None
    region: str
    attributes: dict[str, str] = Field(default_factory=dict)


class PricingService:
    def __init__(self, db: AsyncSession, client: PricingClient | None) -> None:
        self._db = db
        self._client = client

    @property
    def available(self) -> bool:
        return self._client is not None

    @property
    def client(self) -> PricingClient | None:
        return self._client

    # -- typed getters (used by the advisor for real-priced estimates) -----
    async def get_ec2_price(
        self, instance_type: str, region: str, os: str = "Linux"
    ) -> float | None:
        rows = await self._query(
            "AmazonEC2",
            region,
            {
                "instanceType": instance_type,
                "operatingSystem": os,
                "tenancy": "Shared",
                "preInstalledSw": "NA",
                "capacitystatus": "Used",
            },
            f"ec2:{instance_type}:{region}:{os}",
        )
        return _first_price(rows)

    async def get_ebs_price(self, volume_type: str, region: str) -> float | None:
        """Per GB-month price for a volume API name (gp3, gp2, io1, ...)."""
        rows = await self._query(
            "AmazonEC2",
            region,
            {"productFamily": "Storage", "volumeApiName": volume_type},
            f"ebs:{volume_type}:{region}",
        )
        return _first_price(rows)

    async def get_rds_price(
        self, instance_class: str, region: str, engine: str = "PostgreSQL"
    ) -> float | None:
        rows = await self._query(
            "AmazonRDS",
            region,
            {
                "instanceType": instance_class,
                "databaseEngine": engine,
                "deploymentOption": "Single-AZ",
            },
            f"rds:{instance_class}:{region}:{engine}",
        )
        return _first_price(rows)

    async def get_nat_price(self, region: str) -> float | None:
        rows = await self._query(
            "AmazonEC2",
            region,
            {"productFamily": "NAT Gateway", "group": "NGW:NatGateway"},
            f"nat:{region}",
        )
        return _first_price(rows)

    # -- generic search (UI tab + get_pricing agent tool) ------------------
    async def search(
        self, service_code: str, region: str, filters: dict[str, str], limit: int = 20
    ) -> list[PriceResult]:
        key = f"search:{service_code}:{region}:" + json.dumps(filters, sort_keys=True)
        rows = await self._query(service_code, region, filters, key)
        results: list[PriceResult] = []
        for product in rows[:limit]:
            priced = _extract(product)
            if priced is None:
                continue
            unit, price, desc = priced
            monthly = round(price * HOURS_PER_MONTH, 2) if _is_hourly(unit) else None
            results.append(
                PriceResult(
                    service_code=service_code,
                    description=desc,
                    unit=unit,
                    price_usd=price,
                    monthly_usd=monthly,
                    region=region,
                    attributes=_slim_attrs(product),
                )
            )
        return results

    # -- cache + live query ------------------------------------------------
    async def _query(
        self, service_code: str, region: str, filters: dict[str, str], cache_key: str
    ) -> list[dict[str, Any]]:
        cached = await self.get_cached(cache_key)
        if cached is not None:
            return cached
        products = await self.live_query(service_code, region, filters)
        await self.put_cache(cache_key, service_code, region, products)
        return products

    async def get_cached(self, cache_key: str) -> list[dict[str, Any]] | None:
        """Fresh cached products for a key, or None on miss/stale.

        Public so the EC2 explorer can batch cache reads sequentially (one
        shared AsyncSession is not safe for concurrent awaits) and run only
        the live AWS calls concurrently.
        """
        cached = await self._db.get(PricingCacheRow, cache_key)
        if cached is not None and _fresh(cached.fetched_at):
            payload = cached.payload or {}
            products = payload.get("products")
            return products if isinstance(products, list) else []
        return None

    async def live_query(
        self, service_code: str, region: str, filters: dict[str, str]
    ) -> list[dict[str, Any]]:
        if self._client is None:
            return []
        aws_filters = [{"Type": "TERM_MATCH", "Field": "regionCode", "Value": region}]
        aws_filters += [
            {"Type": "TERM_MATCH", "Field": field, "Value": value}
            for field, value in filters.items()
        ]

        def _call() -> list[str]:
            assert self._client is not None
            resp = self._client.get_products(
                ServiceCode=service_code, Filters=aws_filters, MaxResults=100
            )
            price_list = resp.get("PriceList", [])
            return [str(p) for p in price_list]

        try:
            raw = await asyncio.get_running_loop().run_in_executor(None, _call)
        except Exception:
            return []
        products: list[dict[str, Any]] = []
        for item in raw:
            try:
                products.append(json.loads(item))
            except (json.JSONDecodeError, TypeError):
                continue
        return products

    async def put_cache(
        self, cache_key: str, service_code: str, region: str, products: list[dict[str, Any]]
    ) -> None:
        row = await self._db.get(PricingCacheRow, cache_key)
        now = datetime.now(UTC)
        if row is None:
            self._db.add(
                PricingCacheRow(
                    cache_key=cache_key,
                    service_code=service_code,
                    region=region,
                    payload={"products": products},
                    fetched_at=now,
                )
            )
        else:
            row.payload = {"products": products}
            row.fetched_at = now
        await self._db.commit()


# --- parsing helpers --------------------------------------------------------


def _fresh(fetched_at: datetime) -> bool:
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - fetched_at < CACHE_TTL


def _extract(product: dict[str, Any]) -> tuple[str, float, str] | None:
    """(unit, price_usd, description) from a product's first on-demand USD dim."""
    on_demand = (product.get("terms") or {}).get("OnDemand") or {}
    for term in on_demand.values():
        for dim in (term.get("priceDimensions") or {}).values():
            usd = (dim.get("pricePerUnit") or {}).get("USD")
            if usd is None:
                continue
            try:
                price = float(usd)
            except (TypeError, ValueError):
                continue
            if price <= 0:  # skip $0 free-tier / placeholder dimensions
                continue
            return str(dim.get("unit", "")), price, str(dim.get("description", ""))
    return None


def _first_price(products: list[dict[str, Any]]) -> float | None:
    for product in products:
        priced = _extract(product)
        if priced is not None:
            return priced[1]
    return None


def _is_hourly(unit: str) -> bool:
    return unit.lower() in ("hrs", "hour", "hours")


def _slim_attrs(product: dict[str, Any]) -> dict[str, str]:
    attrs = (product.get("product") or {}).get("attributes") or {}
    keep = (
        "instanceType", "vcpu", "memory", "operatingSystem", "databaseEngine",
        "volumeApiName", "storageMedia", "usagetype", "location",
    )
    return {k: str(attrs[k]) for k in keep if k in attrs}


_REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d$")
_EC2_RE = re.compile(r"^[a-z]+\d+[a-z\-]*\.[a-z0-9]+$")  # t3.large, m5.xlarge
_EBS_TYPES = {"gp2", "gp3", "io1", "io2", "st1", "sc1", "standard"}


class ParsedQuery(BaseModel):
    service_code: str
    region: str
    filters: dict[str, str]
    label: str


def parse_query(q: str, default_region: str) -> ParsedQuery:
    """Turn freeform input (`t3.large me-central-1`, `db.r6g.large`, `gp3`) into a
    Price List query. Heuristic, search-first — spec Section 4."""
    tokens = q.split()
    region = default_region
    subject: str | None = None
    for tok in tokens:
        low = tok.lower()
        if _REGION_RE.match(low):
            region = low
        else:
            subject = subject or tok
    subject = subject or q.strip()
    sub_low = subject.lower()

    if sub_low.startswith("db."):
        return ParsedQuery(
            service_code="AmazonRDS", region=region,
            filters={"instanceType": subject, "deploymentOption": "Single-AZ"},
            label=f"RDS {subject}",
        )
    if sub_low in _EBS_TYPES:
        return ParsedQuery(
            service_code="AmazonEC2", region=region,
            filters={"productFamily": "Storage", "volumeApiName": sub_low},
            label=f"EBS {sub_low}",
        )
    if _EC2_RE.match(sub_low):
        return ParsedQuery(
            service_code="AmazonEC2", region=region,
            filters={
                "instanceType": subject, "operatingSystem": "Linux",
                "tenancy": "Shared", "preInstalledSw": "NA", "capacitystatus": "Used",
            },
            label=f"EC2 {subject}",
        )
    # fallback: treat the subject as an EC2 instance type
    return ParsedQuery(
        service_code="AmazonEC2", region=region,
        filters={"instanceType": subject, "operatingSystem": "Linux",
                 "tenancy": "Shared", "preInstalledSw": "NA", "capacitystatus": "Used"},
        label=subject,
    )


def _base_session() -> Any:
    """boto3 Session from ATLAS_PRICING_PROFILE, or the default chain if unset."""
    import boto3

    from atlas.config import get_settings

    profile = get_settings().pricing_profile
    if profile:
        return boto3.Session(profile_name=profile)
    return boto3.Session()


def build_pricing_client() -> PricingClient | None:
    """Base-session pricing client in us-east-1 (spec 4). None if creds absent."""
    try:
        from atlas.aws.sessions import BOTO_CONFIG

        return cast(
            PricingClient,
            _base_session().client("pricing", region_name="us-east-1", config=BOTO_CONFIG),
        )
    except Exception:
        return None


def build_savingsplans_client() -> Any | None:
    """Savings Plans client (global API in us-east-1), same base profile."""
    try:
        from atlas.aws.sessions import BOTO_CONFIG

        return _base_session().client("savingsplans", region_name="us-east-1", config=BOTO_CONFIG)
    except Exception:
        return None


def build_ec2_client(region: str) -> Any | None:
    """Regional EC2 client for spot price history, same base profile."""
    try:
        from atlas.aws.sessions import BOTO_CONFIG

        return _base_session().client("ec2", region_name=region, config=BOTO_CONFIG)
    except Exception:
        return None


def probe_pricing(client: Any) -> tuple[bool, str | None]:
    """Cheap live check that the pricing credentials actually work.

    `available` used to mean "a boto3 client object exists", which reported
    True even with no credentials — the UI then showed "No prices found"
    instead of "not configured". One DescribeServices call settles it.
    """
    if client is None:
        return False, "pricing client not initialized (boto3 missing or bad profile)"
    try:
        client.describe_services(ServiceCode="AmazonEC2", MaxResults=1)
        return True, None
    except Exception as err:  # NoCredentialsError, AccessDenied, endpoint errors
        return False, f"pricing credentials not usable: {type(err).__name__}"
