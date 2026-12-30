"""CloudTrail timeline API (Phase 6 spec Section 4).

GET /accounts/{alias}/timeline — cached-first LookupEvents, correlated to the
latest graph. Matches are candidates, not proof; region failures are soft and
reported in the payload.
"""

from __future__ import annotations

from fastapi import APIRouter

from atlas.api.deps import DbSession
from atlas.api.routes.diff import parse_since
from atlas.core.registry import AccountRegistry
from atlas.timeline.lookup import TimelineResult, TimelineService

router = APIRouter(tags=["timeline"])


@router.get("/accounts/{alias}/timeline")
async def get_timeline(
    alias: str,
    db: DbSession,
    since: str = "24h",
    until: str | None = None,
    resource_id: str | None = None,
    event_name: str | None = None,
    username: str | None = None,
    region: str | None = None,
    limit: int = 200,
) -> TimelineResult:
    account = await AccountRegistry(db).get(alias)  # 404 on unknown alias
    service = TimelineService(db)
    return await service.get_timeline(
        account,
        since=parse_since(since),
        until=parse_since(until) if until else None,
        resource_id=resource_id,
        event_name=event_name,
        username=username,
        region=region,
        limit=min(limit, 500),
    )
