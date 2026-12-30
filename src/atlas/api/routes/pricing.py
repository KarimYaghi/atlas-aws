"""Pricing API (spec Section 4).

- GET  /pricing/search        — freeform lookup (kept for the get_pricing agent tool)
- GET  /pricing/ec2/options   — dropdown catalogs for the EC2 explorer UI
- POST /pricing/ec2/quote     — multi-select quote across purchase options
"""

import asyncio
import threading
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from atlas.ai.ec2_pricing import Ec2PricingExplorer, Ec2QuoteRequest
from atlas.ai.pricing import (
    PriceResult,
    PricingClient,
    PricingService,
    build_ec2_client,
    build_pricing_client,
    build_savingsplans_client,
    parse_query,
    probe_pricing,
)
from atlas.api.deps import DbSession

router = APIRouter(tags=["pricing"])

# one process-wide set of base-session clients (thread-safe for calls)
_client: PricingClient | None = build_pricing_client()
_sp_client: Any | None = build_savingsplans_client()

# regional EC2 clients for spot, created on demand
_ec2_clients: dict[str, Any] = {}
_ec2_lock = threading.Lock()

# lazily probed once per process; (available, reason)
_availability: tuple[bool, str | None] | None = None


def _ec2_client_for(region: str) -> Any | None:
    with _ec2_lock:
        if region not in _ec2_clients:
            _ec2_clients[region] = build_ec2_client(region)
        return _ec2_clients[region]


async def _available() -> tuple[bool, str | None]:
    # cache a positive probe for the process lifetime; re-probe while negative
    # so fixing credentials doesn't require an API restart
    global _availability
    if _availability is None or not _availability[0]:
        _availability = await asyncio.get_running_loop().run_in_executor(
            None, probe_pricing, _client
        )
    return _availability


@router.get("/pricing/search")
async def search_pricing(
    db: DbSession,
    q: Annotated[str, Query(description="e.g. 't3.large me-central-1'")],
    region: str = "us-east-1",
) -> dict[str, object]:
    parsed = parse_query(q, region)
    service = PricingService(db, _client)
    available, _reason = await _available()
    results: list[PriceResult] = []
    if available:
        results = await service.search(parsed.service_code, parsed.region, parsed.filters)
    return {
        "query": q,
        "label": parsed.label,
        "region": parsed.region,
        "available": available,
        "results": [r.model_dump() for r in results],
    }


@router.get("/pricing/ec2/options")
async def ec2_pricing_options(db: DbSession) -> dict[str, object]:
    available, reason = await _available()
    explorer = Ec2PricingExplorer(PricingService(db, _client), _sp_client, _ec2_client_for)
    options = await explorer.options() if available else None
    body = options.model_dump() if options else {}
    body["available"] = available
    body["reason"] = reason
    return body


@router.post("/pricing/ec2/quote")
async def ec2_pricing_quote(db: DbSession, req: Ec2QuoteRequest) -> dict[str, object]:
    available, reason = await _available()
    if not available:
        raise HTTPException(status_code=503, detail=reason or "pricing not configured")
    explorer = Ec2PricingExplorer(PricingService(db, _client), _sp_client, _ec2_client_for)
    try:
        result = await explorer.quote(req)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return result.model_dump()
