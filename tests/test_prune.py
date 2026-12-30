"""Retention (Phase 6 spec Section 8, acceptance 8): 5 runs, keep 2 → exactly
3 named; never the latest successful; never a run referenced by an audit row
or a recommendation."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import (
    CollectionRunRow,
    EnablementAuditRow,
    NodeRow,
    RecommendationRow,
)
from atlas.db.prune import execute_prune, plan_prune
from tests.conftest import NOW

ALIAS = "acme"


def _run_row(run_id: str, hours: int, status: str = "success") -> CollectionRunRow:
    return CollectionRunRow(
        id=run_id, account_alias=ALIAS, status=status,
        started_at=NOW + timedelta(hours=hours),
        finished_at=NOW + timedelta(hours=hours, minutes=5),
    )


def _node(run_id: str, n: int) -> NodeRow:
    return NodeRow(
        id=f"arn:aws:ec2:us-east-1:123456789012:instance/i-{n}", collection_id=run_id,
        account_id="123456789012", region="us-east-1", service="ec2",
        resource_type="instance", name=f"i-{n}", tags={}, properties={},
        collected_at=NOW,
    )


async def _seed_five_runs(db: AsyncSession) -> None:
    for index in range(1, 6):  # run-1 oldest … run-5 newest
        db.add(_run_row(f"run-{index}", hours=index))
        db.add(_node(f"run-{index}", index))
    await db.commit()


async def test_keep_2_names_exactly_the_3_oldest(db_session: AsyncSession) -> None:
    await _seed_five_runs(db_session)
    plan = await plan_prune(db_session, keep=2)
    assert sorted(c.run_id for c in plan.candidates) == ["run-1", "run-2", "run-3"]
    assert plan.kept == 2
    assert all(c.nodes == 1 for c in plan.candidates)


async def test_latest_successful_survives_even_with_keep_1(
    db_session: AsyncSession,
) -> None:
    # newest two runs failed: the latest SUCCESSFUL run (run-3) must survive
    # even though keep=1 only covers the newest failed run
    for index, status in ((1, "success"), (2, "success"), (3, "success"),
                          (4, "error"), (5, "error")):
        db_session.add(_run_row(f"run-{index}", hours=index, status=status))
    await db_session.commit()
    plan = await plan_prune(db_session, keep=1)
    named = {c.run_id for c in plan.candidates}
    assert "run-3" not in named  # latest successful, protected
    assert "run-5" not in named  # newest, inside keep
    assert named == {"run-1", "run-2", "run-4"}


async def test_referenced_runs_survive(db_session: AsyncSession) -> None:
    await _seed_five_runs(db_session)
    db_session.add(RecommendationRow(
        id="rec-1", collection_id="run-2", account_alias=ALIAS, lens="cost",
        dedup_key="k", payload={}, first_seen=NOW, created_at=NOW,
    ))
    db_session.add(EnablementAuditRow(
        id="aud-1", plan_id="p-1", account_alias=ALIAS, region="us-east-1",
        service_key="guardduty", plan_json={"collection_id": "run-1"},
        confirmation=f"{ALIAS}/us-east-1", caller="t", status="applied",
        results_json=[], started_at=NOW,
    ))
    await db_session.commit()
    plan = await plan_prune(db_session, keep=2)
    # run-1 (audit) and run-2 (recommendation) are protected → only run-3 goes
    assert [c.run_id for c in plan.candidates] == ["run-3"]


async def test_execute_deletes_candidates_and_nothing_else(
    db_session: AsyncSession,
) -> None:
    await _seed_five_runs(db_session)
    plan = await plan_prune(db_session, keep=2)
    deleted = await execute_prune(db_session, plan)
    assert deleted == 3
    remaining_runs = set((await db_session.scalars(select(CollectionRunRow.id))).all())
    assert remaining_runs == {"run-4", "run-5"}
    node_count = await db_session.scalar(select(func.count()).select_from(NodeRow))
    assert node_count == 2  # only the kept runs' nodes remain
