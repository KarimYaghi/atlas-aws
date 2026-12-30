"""CloudTrail timeline: gap-only fetching, cache, correlation (Phase 6 spec 4)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.aws.errors import RoleAssumptionError
from atlas.core.registry import Account
from atlas.db.models import CloudTrailEventRow, CollectionRunRow
from atlas.timeline import lookup as lookup_module
from atlas.timeline.lookup import TimelineService, compute_gaps
from tests.conftest import NOW
from tests.fixtures.network import NetworkFixture

ACCOUNT = Account(
    alias="acme", account_id="123456789012", role_arn="arn:x", regions=["us-east-1"]
)
SINCE = NOW - timedelta(hours=2)


# --- gap computation ----------------------------------------------------------


def _t(minutes: int) -> datetime:
    return NOW + timedelta(minutes=minutes)


def test_gaps_empty_coverage_is_whole_range() -> None:
    assert compute_gaps([], _t(0), _t(60)) == [(_t(0), _t(60))]


def test_gaps_full_coverage_is_empty() -> None:
    assert compute_gaps([(_t(-10), _t(70))], _t(0), _t(60)) == []


def test_gaps_partial_coverage() -> None:
    covered = [(_t(10), _t(20)), (_t(30), _t(40))]
    assert compute_gaps(covered, _t(0), _t(60)) == [
        (_t(0), _t(10)),
        (_t(20), _t(30)),
        (_t(40), _t(60)),
    ]


def test_gaps_merges_touching_windows() -> None:
    covered = [(_t(0), _t(30)), (_t(30), _t(60))]
    assert compute_gaps(covered, _t(0), _t(60)) == []


# --- fakes ---------------------------------------------------------------------


def _event(
    eid: str,
    *,
    name: str = "AuthorizeSecurityGroupIngress",
    username: str = "karim",
    resources: tuple[str, ...] = (),
    minutes_ago: int = 30,
) -> dict[str, Any]:
    return {
        "EventId": eid,
        "EventName": name,
        "EventTime": NOW - timedelta(minutes=minutes_ago),
        "EventSource": "ec2.amazonaws.com",
        "Username": username,
        "Resources": [
            {"ResourceType": "AWS::EC2::Instance", "ResourceName": r} for r in resources
        ],
        "CloudTrailEvent": json.dumps(
            {
                "userIdentity": {"arn": f"arn:aws:iam::123456789012:user/{username}"},
                "sourceIPAddress": "203.0.113.7",
            }
        ),
    }


class FakeCloudTrail:
    def __init__(self, pages: list[list[dict[str, Any]]]) -> None:
        self.pages = pages
        self.calls = 0

    def lookup_events(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        assert kwargs["LookupAttributes"] == [
            {"AttributeKey": "ReadOnly", "AttributeValue": "false"}
        ]
        index = int(kwargs.get("NextToken", 0))
        page: dict[str, Any] = {"Events": self.pages[index]}
        if index + 1 < len(self.pages):
            page["NextToken"] = str(index + 1)
        return page


class FakeSession:
    def __init__(self, client: FakeCloudTrail) -> None:
        self._client = client

    def client(self, service: str, config: Any = None) -> FakeCloudTrail:
        assert service == "cloudtrail"
        return self._client


class FakeFactory:
    def __init__(self, client: FakeCloudTrail | None, *, fail: bool = False) -> None:
        self._client = client
        self._fail = fail
        self.sessions_built = 0

    def get_session(self, account: Account, region: str) -> FakeSession:
        if self._fail or self._client is None:
            raise RoleAssumptionError("cannot assume role", api="sts:AssumeRole")
        self.sessions_built += 1
        return FakeSession(self._client)


def _service(db: AsyncSession, factory: FakeFactory) -> TimelineService:
    return TimelineService(db, factory)  # type: ignore[arg-type]


# --- fetch + cache -------------------------------------------------------------


async def test_fetch_caches_and_never_rehits_covered_window(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lookup_module, "PACE_SECONDS", 0)
    client = FakeCloudTrail([[_event("e1"), _event("e2", minutes_ago=45)]])
    factory = FakeFactory(client)
    service = _service(db_session, factory)

    result = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW)
    assert [e.event_id for e in result.events] == ["e1", "e2"]
    assert result.region_failures == []
    assert client.calls == 1

    # same window again: fully covered -> zero AWS calls, served from cache
    result2 = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW)
    assert [e.event_id for e in result2.events] == ["e1", "e2"]
    assert client.calls == 1


async def test_pagination_and_dedupe(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lookup_module, "PACE_SECONDS", 0)
    # e2 appears on both pages — must be stored once
    client = FakeCloudTrail([[_event("e1"), _event("e2")], [_event("e2"), _event("e3")]])
    service = _service(db_session, FakeFactory(client))

    result = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW)
    assert client.calls == 2  # followed NextToken
    assert sorted(e.event_id for e in result.events) == ["e1", "e2", "e3"]
    count = await db_session.scalar(select(func.count()).select_from(CloudTrailEventRow))
    assert count == 3


async def test_region_failure_is_soft(db_session: AsyncSession) -> None:
    service = _service(db_session, FakeFactory(None, fail=True))
    result = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW)
    assert result.events == []
    assert len(result.region_failures) == 1
    assert result.region_failures[0].region == "us-east-1"
    assert "assume" in result.region_failures[0].error


async def test_filters_and_atlas_badge(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lookup_module, "PACE_SECONDS", 0)
    client = FakeCloudTrail([
        [
            _event("e1", name="CreateDetector", username="atlas-enablement-acme-166d1c2e"),
            _event("e2", name="RunInstances"),
        ]
    ])
    service = _service(db_session, FakeFactory(client))

    result = await service.get_timeline(
        ACCOUNT, since=SINCE, until=NOW, event_name="CreateDetector"
    )
    assert [e.event_id for e in result.events] == ["e1"]
    event = result.events[0]
    assert event.atlas_plan_prefix == "166d1c2e"  # ATLAS badge closes the audit loop
    assert event.user_arn.endswith("atlas-enablement-acme-166d1c2e")

    result = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW, username="karim")
    assert {e.event_id for e in result.events} == {"e2"}
    assert result.events[0].atlas_plan_prefix is None


async def test_correlation_matches_arn_tails_as_candidates(
    db_sessionmaker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lookup_module, "PACE_SECONDS", 0)
    fx = NetworkFixture()
    fx.vpc("vpc-a", "10.0.0.0/16")
    fx.subnet("pub", "vpc-a", "10.0.1.0/24")
    fx.sg("sg-web", "vpc-a")
    fx.instance("i-0abc", "pub", ["sg-web"], "10.0.1.10")
    nodes, edges = fx.to_rows("run-tl", NOW)
    async with db_sessionmaker() as db:
        db.add(CollectionRunRow(id="run-tl", account_alias="acme", status="success",
                                started_at=NOW, finished_at=NOW))
        for row in (*nodes, *edges):
            db.add(row)
        await db.commit()

    async with db_sessionmaker() as db:
        client = FakeCloudTrail([
            [
                _event("e1", resources=("i-0abc",)),  # matches the instance ARN tail
                _event("e2", resources=("i-unknown",)),
            ]
        ])
        service = _service(db, FakeFactory(client))
        result = await service.get_timeline(ACCOUNT, since=SINCE, until=NOW)
        assert result.correlated_collection_id == "run-tl"
        by_id = {e.event_id: e for e in result.events}
        assert by_id["e1"].matched_node_ids == [fx.instance_id("i-0abc")]
        assert by_id["e2"].matched_node_ids == []

        # resource_id filter narrows to candidate-matched events
        filtered = await service.get_timeline(
            ACCOUNT, since=SINCE, until=NOW, resource_id=fx.instance_id("i-0abc")
        )
        assert [e.event_id for e in filtered.events] == ["e1"]


async def test_since_clamps_to_history_horizon(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lookup_module, "PACE_SECONDS", 0)
    client = FakeCloudTrail([[]])
    service = _service(db_session, FakeFactory(client))
    ancient = datetime(2020, 1, 1, tzinfo=UTC)
    result = await service.get_timeline(ACCOUNT, since=ancient, until=NOW)
    assert result.clamped_to_history is True
    assert result.since > ancient

@pytest.fixture(autouse=True)
def timeline_clock(monkeypatch):
    """Keep the fixed test events inside the rolling CloudTrail history window."""
    class ClockMeta(type):
        def __instancecheck__(cls, value):
            return isinstance(value, datetime)

    class TestClock(datetime, metaclass=ClockMeta):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(days=1)).astimezone(tz)
    monkeypatch.setattr(lookup_module, "datetime", TestClock)
