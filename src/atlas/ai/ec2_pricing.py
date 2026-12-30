"""Filter-driven EC2 pricing explorer: dropdown catalogs + multi-option quotes.

Powers the Pricing tab's family/type/OS/region/purchase-option pickers. Three
read-only AWS APIs, all reached with the base pricing profile
(`ATLAS_PRICING_PROFILE`), never AssumeRole:

- on_demand / reserved_*  -> pricing:GetProducts (terms.OnDemand + terms.Reserved)
- compute_sp_* / ec2_sp_* -> savingsplans:DescribeSavingsPlansOfferingRates
- spot                    -> ec2:DescribeSpotPriceHistory (per region, always live)

GetProducts and Savings Plans responses cache in pricing_cache (7-day TTL);
spot is market data and is fetched live. Cache reads/writes go through the one
shared AsyncSession sequentially — only the AWS calls run concurrently.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import BaseModel, Field

from atlas.ai.pricing import HOURS_PER_MONTH, PricingService, _extract

MAX_COMBOS = 120  # instance_types x operating_systems x regions per request
_LIVE_CONCURRENCY = 8
_SP_PAGE_CAP = 5  # DescribeSavingsPlansOfferingRates pages per region

PURCHASE_OPTIONS: tuple[str, ...] = (
    "on_demand",
    "reserved_1y",
    "reserved_3y",
    "compute_sp_1y",
    "compute_sp_3y",
    "ec2_sp_1y",
    "ec2_sp_3y",
    "spot",
)

# Price List operatingSystem -> (savings-plans productDescription, spot product-description)
# None = that OS is not offered through that channel.
OS_MAP: dict[str, tuple[str | None, str | None]] = {
    "Linux": ("Linux/UNIX", "Linux/UNIX"),
    "Windows": ("Windows", "Windows"),
    "RHEL": ("Red Hat Enterprise Linux", "Red Hat Enterprise Linux"),
    "SUSE": ("SUSE Linux", "SUSE Linux"),
    "Ubuntu Pro": ("Ubuntu Pro", None),
    "Red Hat Enterprise Linux with HA": ("Red Hat Enterprise Linux with HA", None),
}
_SP_OS_REVERSE = {sp: os for os, (sp, _) in OS_MAP.items() if sp is not None}

_TERM_HOURS = {"1yr": 8760.0, "3yr": 26280.0}
_SP_DURATION = {31536000: "1yr", 94608000: "3yr"}
_SP_PLAN_OPTION = {
    ("Compute", "1yr"): "compute_sp_1y",
    ("Compute", "3yr"): "compute_sp_3y",
    ("EC2Instance", "1yr"): "ec2_sp_1y",
    ("EC2Instance", "3yr"): "ec2_sp_3y",
}
# shared-tenancy instance-hour usage, with the regional prefix (EU-, USW2-, ...);
# excludes UnusedBox/DedicatedUsage/HostBoxUsage buckets
_BOX_USAGE_RE = re.compile(r"^(?:[A-Z0-9]+-)?BoxUsage:")


class Ec2Options(BaseModel):
    available: bool
    reason: str | None = None
    families: list[str] = Field(default_factory=list)
    types_by_family: dict[str, list[str]] = Field(default_factory=dict)
    operating_systems: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    purchase_options: list[str] = Field(default_factory=lambda: list(PURCHASE_OPTIONS))


class Ec2QuoteRequest(BaseModel):
    instance_types: list[str] = Field(min_length=1)
    operating_systems: list[str] = Field(min_length=1)
    regions: list[str] = Field(min_length=1)
    purchase_options: list[str] = Field(min_length=1)


class Ec2QuoteRow(BaseModel):
    instance_type: str
    os: str
    region: str
    option: str  # one of PURCHASE_OPTIONS
    term: str | None = None  # "1yr" / "3yr"
    offering_class: str | None = None  # reserved: standard / convertible
    payment_option: str | None = None  # No/Partial/All Upfront
    upfront_usd: float | None = None
    hourly_usd: float | None = None  # recurring hourly component
    effective_hourly_usd: float  # hourly + upfront amortized over the term
    monthly_usd: float  # effective hourly x 730
    savings_pct: float | None = None  # vs on-demand for the same combo
    vcpu: str | None = None
    memory: str | None = None
    detail: str | None = None  # e.g. spot AZ


class Ec2QuoteResponse(BaseModel):
    rows: list[Ec2QuoteRow] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Ec2PricingExplorer:
    """Options catalogs + quotes. All clients injectable so tests never touch AWS."""

    def __init__(
        self,
        svc: PricingService,
        sp_client: Any | None,
        ec2_client_factory: Callable[[str], Any | None],
    ) -> None:
        self._svc = svc
        self._sp = sp_client
        self._ec2_for = ec2_client_factory

    # -- dropdown catalogs ---------------------------------------------------
    async def options(self) -> Ec2Options:
        types = await self._attribute_values("instanceType")
        regions = await self._attribute_values("regionCode")
        os_values = await self._attribute_values("operatingSystem")

        types_by_family: dict[str, list[str]] = {}
        for t in types:
            if "." not in t:
                continue
            family = t.split(".", 1)[0]
            types_by_family.setdefault(family, []).append(t)
        for sizes in types_by_family.values():
            sizes.sort()

        # keep only OSs the explorer knows how to quote, in OS_MAP's order
        known_os = [os for os in OS_MAP if os in set(os_values)]
        return Ec2Options(
            available=True,
            families=sorted(types_by_family),
            types_by_family=types_by_family,
            operating_systems=known_os,
            regions=sorted(regions),
        )

    async def _attribute_values(self, attribute: str) -> list[str]:
        cache_key = f"attr:AmazonEC2:{attribute}"
        cached = await self._svc.get_cached(cache_key)
        if cached is not None:
            return [str(v.get("value", "")) for v in cached if v.get("value")]

        client = cast(Any, self._svc.client)  # GetAttributeValues is off-protocol
        if client is None:
            return []

        def _call() -> list[str]:
            values: list[str] = []
            token: str | None = None
            while True:
                kwargs: dict[str, Any] = {
                    "ServiceCode": "AmazonEC2",
                    "AttributeName": attribute,
                    "MaxResults": 100,
                }
                if token:
                    kwargs["NextToken"] = token
                resp = client.get_attribute_values(**kwargs)
                values += [
                    str(v["Value"]) for v in resp.get("AttributeValues", []) if v.get("Value")
                ]
                token = resp.get("NextToken")
                if not token:
                    return values

        try:
            values = await asyncio.get_running_loop().run_in_executor(None, _call)
        except Exception:
            return []
        await self._svc.put_cache(
            cache_key, "AmazonEC2", "us-east-1", [{"value": v} for v in values]
        )
        return values

    # -- quote -----------------------------------------------------------------
    async def quote(self, req: Ec2QuoteRequest) -> Ec2QuoteResponse:
        bad = [o for o in req.purchase_options if o not in PURCHASE_OPTIONS]
        if bad:
            raise ValueError(f"unknown purchase options: {', '.join(bad)}")
        combos = [
            (t, os, r)
            for t in dict.fromkeys(req.instance_types)
            for os in dict.fromkeys(req.operating_systems)
            for r in dict.fromkeys(req.regions)
        ]
        if len(combos) > MAX_COMBOS:
            raise ValueError(
                f"{len(combos)} type x OS x region combinations exceed the "
                f"limit of {MAX_COMBOS}; narrow the selection"
            )

        selected = set(req.purchase_options)
        notes: list[str] = []
        rows: list[Ec2QuoteRow] = []

        # GetProducts runs for every combo regardless of selection: it carries
        # vCPU/memory and the on-demand baseline used for savings_pct.
        products_by_combo = await self._products_for(combos)
        baseline: dict[tuple[str, str, str], float] = {}
        meta: dict[tuple[str, str, str], tuple[str | None, str | None]] = {}
        for combo, products in products_by_combo.items():
            product = _pick_product(products)
            if product is None:
                continue
            attrs = (product.get("product") or {}).get("attributes") or {}
            meta[combo] = (attrs.get("vcpu"), attrs.get("memory"))
            priced = _extract(product)
            if priced is not None:
                baseline[combo] = priced[1]
            rows += _od_and_reserved_rows(combo, product, selected)

        sp_options = selected & set(_SP_PLAN_OPTION.values())
        if sp_options:
            rows += await self._savings_plan_rows(req, sp_options, notes)
        if "spot" in selected:
            rows += await self._spot_rows(req, notes)

        for row in rows:
            od = baseline.get((row.instance_type, row.os, row.region))
            v, m = meta.get((row.instance_type, row.os, row.region), (None, None))
            row.vcpu, row.memory = v, m
            if od and row.option != "on_demand":
                row.savings_pct = round((1 - row.effective_hourly_usd / od) * 100, 1)

        rows.sort(
            key=lambda r: (r.instance_type, r.region, r.os, r.effective_hourly_usd)
        )
        missing = [
            f"{t} · {os} · {r}"
            for (t, os, r) in combos
            if (t, os, r) not in meta
        ]
        if missing:
            notes.append("no price list entry for: " + "; ".join(missing[:10]))
        return Ec2QuoteResponse(rows=rows, notes=notes)

    async def _products_for(
        self, combos: list[tuple[str, str, str]]
    ) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
        """Cache reads sequential, live GetProducts concurrent, writes sequential."""
        out: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        misses: list[tuple[str, str, str]] = []
        for combo in combos:
            cached = await self._svc.get_cached(_combo_key(combo))
            if cached is not None:
                out[combo] = cached
            else:
                misses.append(combo)

        if misses:
            sem = asyncio.Semaphore(_LIVE_CONCURRENCY)

            async def _fetch(combo: tuple[str, str, str]) -> list[dict[str, Any]]:
                t, os, r = combo
                async with sem:
                    return await self._svc.live_query(
                        "AmazonEC2",
                        r,
                        {
                            "instanceType": t,
                            "operatingSystem": os,
                            "tenancy": "Shared",
                            "preInstalledSw": "NA",
                            "capacitystatus": "Used",
                        },
                    )

            fetched = await asyncio.gather(*(_fetch(c) for c in misses))
            for combo, products in zip(misses, fetched, strict=True):
                out[combo] = products
                await self._svc.put_cache(_combo_key(combo), "AmazonEC2", combo[2], products)
        return out

    async def _savings_plan_rows(
        self, req: Ec2QuoteRequest, sp_options: set[str], notes: list[str]
    ) -> list[Ec2QuoteRow]:
        sp_os = {
            desc: os
            for os in req.operating_systems
            if os in OS_MAP and (desc := OS_MAP[os][0]) is not None
        }
        if not sp_os:
            return []
        plan_types = sorted({o.split("_")[0] for o in sp_options})  # compute / ec2
        api_plan_types = ["Compute" if p == "compute" else "EC2Instance" for p in plan_types]
        types = sorted(dict.fromkeys(req.instance_types))

        results_by_region: dict[str, list[dict[str, Any]] | None] = {}
        pending: list[str] = []
        for region in dict.fromkeys(req.regions):
            key = _sp_key(region, types, sorted(sp_os), api_plan_types)
            cached = await self._svc.get_cached(key)
            if cached is not None:
                results_by_region[region] = cached
            else:
                pending.append(region)

        if pending:
            if self._sp is None:
                notes.append("savings plan rates unavailable: no savingsplans client")
                for region in pending:
                    results_by_region[region] = None
            else:
                sem = asyncio.Semaphore(_LIVE_CONCURRENCY)

                async def _fetch(region: str) -> list[dict[str, Any]] | None:
                    async with sem:
                        try:
                            return await asyncio.get_running_loop().run_in_executor(
                                None, self._sp_region_call, region, types, api_plan_types
                            )
                        except Exception as err:
                            notes.append(
                                f"savings plan rates unavailable in {region}: "
                                f"{type(err).__name__}"
                            )
                            return None

                fetched = await asyncio.gather(*(_fetch(r) for r in pending))
                for region, res in zip(pending, fetched, strict=True):
                    results_by_region[region] = res
                    if res is not None:
                        await self._svc.put_cache(
                            _sp_key(region, types, sorted(sp_os), api_plan_types),
                            "SavingsPlans",
                            region,
                            res,
                        )

        # dedupe (Windows appears under both RunInstances:0002 and :0002:box)
        best: dict[tuple[str, str, str, str, str], Ec2QuoteRow] = {}
        for region, results in results_by_region.items():
            for item in results or []:
                option = _SP_PLAN_OPTION.get(
                    (str(item.get("plan_type")), str(item.get("duration")))
                )
                os = sp_os.get(str(item.get("os")))
                itype = item.get("instance_type")
                if option is None or option not in sp_options or os is None or not itype:
                    continue
                try:
                    rate = float(item.get("rate", ""))
                except (TypeError, ValueError):
                    continue
                if rate <= 0:
                    continue
                payment = item.get("payment")
                row = Ec2QuoteRow(
                    instance_type=str(itype),
                    os=os,
                    region=region,
                    option=option,
                    term=str(item.get("duration")),
                    payment_option=str(payment) if payment else None,
                    hourly_usd=rate,
                    effective_hourly_usd=rate,
                    monthly_usd=round(rate * HOURS_PER_MONTH, 2),
                )
                key2 = (row.instance_type, row.os, region, option, row.payment_option or "")
                if key2 not in best or rate < best[key2].effective_hourly_usd:
                    best[key2] = row
        return list(best.values())

    def _sp_region_call(
        self, region: str, types: list[str], plan_types: list[str]
    ) -> list[dict[str, Any]]:
        assert self._sp is not None
        slim: list[dict[str, Any]] = []
        token = ""
        for _ in range(_SP_PAGE_CAP):
            kwargs: dict[str, Any] = {
                "savingsPlanTypes": plan_types,
                "products": ["EC2"],
                "serviceCodes": ["AmazonEC2"],
                "filters": [
                    {"name": "instanceType", "values": types},
                    {"name": "region", "values": [region]},
                    {"name": "tenancy", "values": ["shared"]},
                ],
                "maxResults": 1000,
            }
            if token:
                kwargs["nextToken"] = token
            resp = self._sp.describe_savings_plans_offering_rates(**kwargs)
            for item in resp.get("searchResults", []):
                usage = str(item.get("usageType", ""))
                if not _BOX_USAGE_RE.match(usage):
                    continue
                # ":box"-suffixed operations are the box-usage component WITHOUT
                # the OS license (e.g. Windows :box == the Linux rate) — keeping
                # them would understate every licensed-OS savings plan rate
                if str(item.get("operation", "")).endswith(":box"):
                    continue
                props = {p["name"]: p["value"] for p in item.get("properties", [])}
                if props.get("tenancy") != "shared":
                    continue
                offering = item.get("savingsPlanOffering") or {}
                duration = _SP_DURATION.get(int(offering.get("durationSeconds", 0)))
                if duration is None:
                    continue
                slim.append(
                    {
                        "instance_type": props.get("instanceType"),
                        "os": props.get("productDescription"),
                        "plan_type": offering.get("planType"),
                        "duration": duration,
                        "payment": offering.get("paymentOption"),
                        "rate": item.get("rate"),
                    }
                )
            token = str(resp.get("nextToken") or "")
            if not token:
                break
        return slim

    async def _spot_rows(self, req: Ec2QuoteRequest, notes: list[str]) -> list[Ec2QuoteRow]:
        spot_os = {
            desc: os
            for os in req.operating_systems
            if os in OS_MAP and (desc := OS_MAP[os][1]) is not None
        }
        skipped = [os for os in req.operating_systems if OS_MAP.get(os, (None, None))[1] is None]
        if skipped:
            notes.append("spot not offered for: " + ", ".join(skipped))
        if not spot_os:
            return []
        types = sorted(dict.fromkeys(req.instance_types))
        descriptions = sorted(k for k in spot_os)

        def _fetch(region: str) -> list[dict[str, Any]]:
            client = self._ec2_for(region)
            if client is None:
                raise RuntimeError("no ec2 client")
            resp = client.describe_spot_price_history(
                InstanceTypes=types,
                ProductDescriptions=descriptions,
                StartTime=datetime.now(UTC),
            )
            return list(resp.get("SpotPriceHistory", []))

        sem = asyncio.Semaphore(_LIVE_CONCURRENCY)

        async def _fetch_region(region: str) -> tuple[str, list[dict[str, Any]] | None]:
            async with sem:
                try:
                    hist = await asyncio.get_running_loop().run_in_executor(
                        None, _fetch, region
                    )
                    return region, hist
                except Exception as err:
                    notes.append(f"spot prices unavailable in {region}: {type(err).__name__}")
                    return region, None

        regions = list(dict.fromkeys(req.regions))
        rows: list[Ec2QuoteRow] = []
        for region, hist in await asyncio.gather(*(_fetch_region(r) for r in regions)):
            if hist is None:
                continue
            cheapest: dict[tuple[str, str], tuple[float, str]] = {}
            for entry in hist:
                os = spot_os.get(str(entry.get("ProductDescription")))
                itype = str(entry.get("InstanceType", ""))
                if os is None or itype not in types:
                    continue
                try:
                    price = float(entry.get("SpotPrice", ""))
                except (TypeError, ValueError):
                    continue
                key = (itype, os)
                az = str(entry.get("AvailabilityZone", ""))
                if key not in cheapest or price < cheapest[key][0]:
                    cheapest[key] = (price, az)
            for (itype, os), (price, az) in cheapest.items():
                rows.append(
                    Ec2QuoteRow(
                        instance_type=itype,
                        os=os,
                        region=region,
                        option="spot",
                        hourly_usd=price,
                        effective_hourly_usd=price,
                        monthly_usd=round(price * HOURS_PER_MONTH, 2),
                        detail=az,
                    )
                )
        return rows


# --- pure helpers -------------------------------------------------------------


def _combo_key(combo: tuple[str, str, str]) -> str:
    t, os, r = combo
    return f"ec2:{t}:{r}:{os}"  # same key shape get_ec2_price uses — shared cache


def _sp_key(region: str, types: list[str], sp_os: list[str], plan_types: list[str]) -> str:
    # "sp2": v1 cache entries included ":box" license-free rates — never reuse them
    return f"sp2:{region}:{','.join(plan_types)}:{','.join(types)}:{','.join(sp_os)}"


# Windows (2025 catalog) ships three variants: "No License required" is the
# classic all-in price; "License Included - Infrastructure" is the infra-only
# component (license billed separately) and BYOL excludes the license — both
# would understate the true hourly cost.
_LICENSE_RANK = {
    "No License required": 0,
    "License Included": 1,
    "License Included - Infrastructure": 3,
    "Bring your own license": 4,
}


def _pick_product(products: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The priced product whose license model reflects the all-in hourly cost."""
    best: dict[str, Any] | None = None
    best_rank = 99
    for product in products:
        if _extract(product) is None:
            continue
        attrs = (product.get("product") or {}).get("attributes") or {}
        rank = _LICENSE_RANK.get(str(attrs.get("licenseModel")), 2)
        if rank < best_rank:
            best, best_rank = product, rank
    return best


def _od_and_reserved_rows(
    combo: tuple[str, str, str], product: dict[str, Any], selected: set[str]
) -> list[Ec2QuoteRow]:
    t, os, r = combo
    rows: list[Ec2QuoteRow] = []
    if "on_demand" in selected:
        priced = _extract(product)
        if priced is not None:
            _, price, _ = priced
            rows.append(
                Ec2QuoteRow(
                    instance_type=t, os=os, region=r, option="on_demand",
                    hourly_usd=price, effective_hourly_usd=price,
                    monthly_usd=round(price * HOURS_PER_MONTH, 2),
                )
            )

    wanted_terms = {
        term for term, opt in (("1yr", "reserved_1y"), ("3yr", "reserved_3y"))
        if opt in selected
    }
    if not wanted_terms:
        return rows
    reserved = (product.get("terms") or {}).get("Reserved") or {}
    for term in reserved.values():
        ta = term.get("termAttributes") or {}
        length = str(ta.get("LeaseContractLength", ""))
        if length not in wanted_terms:
            continue
        upfront = 0.0
        hourly = 0.0
        for dim in (term.get("priceDimensions") or {}).values():
            usd = (dim.get("pricePerUnit") or {}).get("USD")
            if usd is None:
                continue
            try:
                value = float(usd)
            except (TypeError, ValueError):
                continue
            if str(dim.get("unit", "")).lower() == "quantity":
                upfront += value
            elif _is_hourly_unit(str(dim.get("unit", ""))):
                hourly = value
        effective = hourly + upfront / _TERM_HOURS[length]
        if effective <= 0:
            continue
        rows.append(
            Ec2QuoteRow(
                instance_type=t, os=os, region=r,
                option="reserved_1y" if length == "1yr" else "reserved_3y",
                term=length,
                offering_class=str(ta.get("OfferingClass") or "") or None,
                payment_option=str(ta.get("PurchaseOption") or "") or None,
                upfront_usd=round(upfront, 2) if upfront else None,
                hourly_usd=hourly,
                effective_hourly_usd=round(effective, 6),
                monthly_usd=round(effective * HOURS_PER_MONTH, 2),
            )
        )
    return rows


def _is_hourly_unit(unit: str) -> bool:
    return unit.lower() in ("hrs", "hour", "hours")
