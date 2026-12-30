"""Graph diff API (Phase 6 spec 2.4).

GET /accounts/{alias}/runs           — run list for the diff picker
GET /accounts/{alias}/diff?a=&b=     — explicit run pair
GET /accounts/{alias}/diff?since=... — latest vs newest run at or before since

`b` defaults to the latest finished run. `since` accepts an ISO timestamp or a
shorthand window (24h / 7d / 30m / 2w).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException

from atlas.api.deps import DbSession
from atlas.core.graph import GraphStore, NoCollectionError
from atlas.core.registry import AccountRegistry
from atlas.core.timewindow import parse_since as _parse_since
from atlas.diff.models import GraphDiff

router = APIRouter(tags=["diff"])


def parse_since(value: str) -> datetime:
    """ISO 8601 timestamp, or a relative window like '24h' / '7d' (422 otherwise)."""
    parsed = _parse_since(value)
    if parsed is None:
        raise HTTPException(
            422, f"cannot parse since={value!r}: use ISO 8601 or a window like 24h / 7d"
        )
    return parsed


@router.get("/accounts/{alias}/runs")
async def list_runs(alias: str, db: DbSession, limit: int = 50) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    runs = await GraphStore(db).list_runs(alias, limit=min(limit, 200))
    return {"runs": [r.model_dump(mode="json") for r in runs]}


@router.get("/accounts/{alias}/diff")
async def get_diff(
    alias: str,
    db: DbSession,
    a: str | None = None,
    b: str | None = None,
    since: str | None = None,
    include_noise: bool = False,
) -> GraphDiff:
    await AccountRegistry(db).get(alias)
    store = GraphStore(db)

    if a is None:
        if since is None:
            raise HTTPException(422, "provide ?a=<run id> or ?since=<time / window>")
        when = parse_since(since)
        run_a = await store.run_at_or_before(alias, when)
        if run_a is None:
            raise NoCollectionError(
                f"no collection for {alias!r} at or before {when.isoformat()}"
            )
        a = run_a.id
    if b is None:
        latest = await store.latest_collection(alias)
        if latest is None:
            raise NoCollectionError(f"no successful collection for account {alias!r}")
        b = latest.id

    return await store.diff(alias, a, b, include_noise=include_noise)
