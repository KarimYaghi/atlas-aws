"""CloudTrail timeline lookup + cache (Phase 6 spec Section 4).

NOT a collector, deliberately: `cloudtrail:LookupEvents` is slow, hard
rate-limited (2 requests/second per account/region), and time-ranged rather
than snapshot-shaped. It runs on demand and caches to `cloudtrail_events`;
already-fetched windows (tracked in `cloudtrail_fetch_windows`) never re-hit
AWS — only the gaps are fetched.

Correlation is the point: event resource names are matched against node ids
and names in the latest graph. Matches are CANDIDATES — correlation by name
and timestamp is a heuristic, and every consumer must present it as such
rather than asserting causation.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.aws.errors import RoleAssumptionError
from atlas.aws.sessions import SessionFactory, client_for
from atlas.config import get_settings
from atlas.core.graph import GraphStore
from atlas.core.registry import Account
from atlas.db.models import CloudTrailEventRow, CloudTrailFetchWindowRow, NodeRow
from atlas.logging import get_logger

log = get_logger(__name__)

PAGE_SIZE = 50
# hard limit is 2 LookupEvents/s per account/region; pace under it (the boto
# config's adaptive retries handle the occasional throttle on top)
PACE_SECONDS = 0.55
HISTORY_DAYS = 90  # the Event history horizon — nothing older exists to fetch
# CloudTrail delivers events with up to ~15 minutes of latency; a window is
# only recorded as "fetched" up to now-margin so the freshest slice refetches
# next time instead of being missed forever
DELIVERY_MARGIN = timedelta(minutes=15)
# hard cap on rows pulled from the cache before post-filtering
QUERY_CAP = 2000

ATLAS_SESSION_PREFIX = "atlas-enablement-"


class TimelineEvent(BaseModel):
    event_id: str
    event_time: datetime
    event_name: str
    event_source: str
    region: str
    username: str = ""
    user_arn: str = ""
    source_ip: str = ""
    error_code: str | None = None
    resources: list[dict[str, str]] = Field(default_factory=list)
    # CANDIDATE matches against the latest graph — heuristic, not proof
    matched_node_ids: list[str] = Field(default_factory=list)
    # set when the change was made by ATLAS itself (Phase 5 executor session
    # name atlas-enablement-{alias}-{plan_id[:8]}) — closes the audit loop
    atlas_plan_prefix: str | None = None


class RegionFailure(BaseModel):
    region: str
    error: str


class TimelineResult(BaseModel):
    account_alias: str
    since: datetime
    until: datetime
    events: list[TimelineEvent] = Field(default_factory=list)
    region_failures: list[RegionFailure] = Field(default_factory=list)  # soft, per P5
    # which collection the candidate matches were computed against
    correlated_collection_id: str | None = None
    clamped_to_history: bool = False  # since predated the 90-day horizon


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; normalize to UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _merge(windows: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    tolerance = timedelta(seconds=1)
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1] + tolerance:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def compute_gaps(
    covered: list[tuple[datetime, datetime]], since: datetime, until: datetime
) -> list[tuple[datetime, datetime]]:
    """Sub-ranges of [since, until] not covered by any fetched window."""
    gaps: list[tuple[datetime, datetime]] = []
    cursor = since
    for start, end in _merge(covered):
        if end <= cursor:
            continue
        if start > until:
            break
        if start > cursor:
            gaps.append((cursor, min(start, until)))
        cursor = max(cursor, end)
        if cursor >= until:
            return gaps
    if cursor < until:
        gaps.append((cursor, until))
    return gaps


def _fetch_range_sync(client: Any, start: datetime, end: datetime) -> list[dict[str, Any]]:
    """Paginate LookupEvents for one gap. Runs in a worker thread; paces to
    stay under the 2 req/s hard limit. ReadOnly=false always — without it the
    result drowns in Describe calls, most of them ATLAS's own."""
    events: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {
            "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
            "StartTime": start,
            "EndTime": end,
            "MaxResults": PAGE_SIZE,
        }
        if token:
            kwargs["NextToken"] = token
        response = client.lookup_events(**kwargs)
        events.extend(response.get("Events", []))
        token = response.get("NextToken")
        if not token:
            return events
        time.sleep(PACE_SECONDS)


def _tails(value: str) -> set[str]:
    """Candidate short forms of a node id: ARN tail after '/' and after ':'."""
    return {value, value.rsplit("/", 1)[-1], value.rsplit(":", 1)[-1]}


class TimelineService:
    def __init__(self, db: AsyncSession, factory: SessionFactory | None = None) -> None:
        self._db = db
        self._factory = factory or SessionFactory()

    async def get_timeline(
        self,
        account: Account,
        *,
        since: datetime,
        until: datetime | None = None,
        resource_id: str | None = None,
        event_name: str | None = None,
        username: str | None = None,
        region: str | None = None,
        limit: int = 200,
    ) -> TimelineResult:
        now = datetime.now(UTC)
        until = min(until or now, now)
        horizon = now - timedelta(days=HISTORY_DAYS)
        clamped = since < horizon
        since = max(since, horizon)

        regions = [region] if region else (account.regions or get_settings().default_region_list)
        failures: list[RegionFailure] = []
        for reg in regions:
            try:
                await self._ensure_window(account, reg, since, until)
            except (ClientError, BotoCoreError, RoleAssumptionError) as err:
                # a region timing out is a soft failure recorded in the
                # response (P5) — cached events still serve
                log.warning("timeline_region_failed", region=reg, error=str(err))
                failures.append(RegionFailure(region=reg, error=str(err)))

        collection_id, index = await self._node_index(account.alias)
        events = await self._query(
            account.alias, since, until,
            event_name=event_name, username=username, region=region,
        )
        timeline: list[TimelineEvent] = []
        for row in events:
            event = self._to_event(row, index)
            if resource_id and resource_id not in event.matched_node_ids:
                continue
            timeline.append(event)
            if len(timeline) >= limit:
                break
        return TimelineResult(
            account_alias=account.alias,
            since=since,
            until=until,
            events=timeline,
            region_failures=failures,
            correlated_collection_id=collection_id,
            clamped_to_history=clamped,
        )

    # -- fetch + cache -------------------------------------------------------

    async def _ensure_window(
        self, account: Account, region: str, since: datetime, until: datetime
    ) -> None:
        rows = (
            await self._db.scalars(
                select(CloudTrailFetchWindowRow).where(
                    CloudTrailFetchWindowRow.account_alias == account.alias,
                    CloudTrailFetchWindowRow.region == region,
                )
            )
        ).all()
        covered = [(_aware(r.from_ts), _aware(r.to_ts)) for r in rows]
        gaps = compute_gaps(covered, since, until)
        if not gaps:
            return
        session = self._factory.get_session(account, region)
        client = client_for(session, "cloudtrail")
        now = datetime.now(UTC)
        for start, end in gaps:
            raw_events = await asyncio.to_thread(_fetch_range_sync, client, start, end)
            await self._store_events(account.alias, region, raw_events)
            # only mark coverage up to now-margin: CloudTrail delivers late,
            # so the freshest slice must refetch next time rather than being
            # recorded as done and silently missed
            record_to = min(end, now - DELIVERY_MARGIN)
            if record_to > start:
                self._db.add(
                    CloudTrailFetchWindowRow(
                        id=str(uuid.uuid4()),
                        account_alias=account.alias,
                        region=region,
                        from_ts=start,
                        to_ts=record_to,
                    )
                )
            await self._db.commit()
            log.info(
                "timeline_gap_fetched", account=account.alias, region=region,
                start=start.isoformat(), end=end.isoformat(), events=len(raw_events),
            )

    async def _store_events(
        self, alias: str, region: str, raw_events: list[dict[str, Any]]
    ) -> None:
        ids = [str(e.get("EventId")) for e in raw_events if e.get("EventId")]
        existing: set[str] = set()
        if ids:
            existing = set(
                (
                    await self._db.scalars(
                        select(CloudTrailEventRow.event_id).where(
                            CloudTrailEventRow.event_id.in_(ids)
                        )
                    )
                ).all()
            )
        for raw in raw_events:
            event_id = str(raw.get("EventId", ""))
            if not event_id or event_id in existing:
                continue
            existing.add(event_id)
            try:
                detail = json.loads(raw.get("CloudTrailEvent", "{}"))
            except (TypeError, ValueError):
                detail = {}
            event_time = raw.get("EventTime")
            self._db.add(
                CloudTrailEventRow(
                    event_id=event_id,
                    account_alias=alias,
                    region=region,
                    event_time=_aware(event_time) if isinstance(event_time, datetime) else _aware(
                        datetime.fromisoformat(str(event_time))
                    ),
                    event_name=str(raw.get("EventName", ""))[:128],
                    event_source=str(raw.get("EventSource", ""))[:128],
                    username=str(raw.get("Username", "")),
                    user_arn=str((detail.get("userIdentity") or {}).get("arn", "")),
                    source_ip=str(detail.get("sourceIPAddress", ""))[:64],
                    resources=[
                        {
                            "type": str(r.get("ResourceType", "")),
                            "name": str(r.get("ResourceName", "")),
                        }
                        for r in raw.get("Resources", []) or []
                    ],
                    raw=detail,
                )
            )

    # -- query + correlate -----------------------------------------------------

    async def _query(
        self,
        alias: str,
        since: datetime,
        until: datetime,
        *,
        event_name: str | None,
        username: str | None,
        region: str | None,
    ) -> list[CloudTrailEventRow]:
        stmt = (
            select(CloudTrailEventRow)
            .where(
                CloudTrailEventRow.account_alias == alias,
                CloudTrailEventRow.event_time >= since,
                CloudTrailEventRow.event_time <= until,
            )
            .order_by(CloudTrailEventRow.event_time.desc())
            .limit(QUERY_CAP)
        )
        if event_name:
            stmt = stmt.where(CloudTrailEventRow.event_name == event_name)
        if username:
            stmt = stmt.where(CloudTrailEventRow.username.ilike(f"%{username}%"))
        if region:
            stmt = stmt.where(CloudTrailEventRow.region == region)
        return list((await self._db.scalars(stmt)).all())

    async def _node_index(self, alias: str) -> tuple[str | None, dict[str, list[str]]]:
        """ResourceName -> node ids, from the latest graph: full id, name, and
        the ARN tail (CloudTrail reports 'i-abc123', the graph stores ARNs)."""
        run = await GraphStore(self._db).latest_collection(alias)
        if run is None:
            return None, {}
        rows = await self._db.execute(
            select(NodeRow.id, NodeRow.name).where(NodeRow.collection_id == run.id)
        )
        index: dict[str, list[str]] = {}
        for node_id, name in rows:
            keys = _tails(node_id) | ({name} if name else set())
            for key in keys:
                bucket = index.setdefault(key, [])
                if node_id not in bucket:
                    bucket.append(node_id)
        return run.id, index

    def _to_event(
        self, row: CloudTrailEventRow, index: dict[str, list[str]]
    ) -> TimelineEvent:
        matched: list[str] = []
        for resource in row.resources or []:
            for node_id in index.get(str(resource.get("name", "")), []):
                if node_id not in matched:
                    matched.append(node_id)
        username = row.username or ""
        plan_prefix: str | None = None
        if username.startswith(ATLAS_SESSION_PREFIX):
            plan_prefix = username.rsplit("-", 1)[-1]
        return TimelineEvent(
            event_id=row.event_id,
            event_time=_aware(row.event_time),
            event_name=row.event_name,
            event_source=row.event_source,
            region=row.region,
            username=username,
            user_arn=row.user_arn or "",
            source_ip=row.source_ip or "",
            error_code=(row.raw or {}).get("errorCode"),
            resources=[
                {"type": str(r.get("type", "")), "name": str(r.get("name", ""))}
                for r in row.resources or []
            ],
            matched_node_ids=matched,
            atlas_plan_prefix=plan_prefix,
        )
