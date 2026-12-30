"""Exposure API (spec Section 3).

GET /accounts/{alias}/exposure lists resources open to the internet, with the
open ports, the SG rule refs, and the path from 0.0.0.0/0. Computed on demand
from the latest graph and cached per collection_id — an immutable snapshot, so
the cache never goes stale within a collection.
"""

from collections import OrderedDict
from datetime import UTC, datetime

from fastapi import APIRouter

from atlas.analysis.exposure import compute_exposure
from atlas.analysis.models import ExposureReport
from atlas.api.deps import DbSession
from atlas.core.graph import GraphStore
from atlas.core.registry import AccountRegistry

router = APIRouter(tags=["exposure"])

_CACHE: "OrderedDict[str, ExposureReport]" = OrderedDict()
_CACHE_MAX = 32


@router.get("/accounts/{alias}/exposure")
async def get_exposure(alias: str, db: DbSession) -> ExposureReport:
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    store = GraphStore(db)
    payload = await store.get_graph(alias)  # NoCollectionError → 404
    cached = _CACHE.get(payload.collection_id)
    if cached is not None:
        _CACHE.move_to_end(payload.collection_id)
        return cached
    graph = store.to_networkx(payload)
    report = compute_exposure(graph, payload.collection_id, computed_at=datetime.now(UTC))
    _CACHE[payload.collection_id] = report
    _CACHE.move_to_end(payload.collection_id)
    while len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return report
