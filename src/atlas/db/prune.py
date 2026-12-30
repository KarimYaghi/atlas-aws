"""Retention (Phase 6 spec Section 8) — tables grow linearly with collections
forever; prune keeps them bounded.

Rules, in order of authority:
- never delete the latest successful (or partial) run for any account;
- never delete a run referenced by a stored recommendation or by an
  enablement audit row's plan;
- keep the newest `keep` runs per account;
- delete in batches with one transaction per collection.

CLI-only and deliberate: there is no POST /prune.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import delete, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.db.models import (
    CollectionRunRow,
    EdgeRow,
    EnablementAuditRow,
    EnablementPlanRow,
    NodeRow,
    RecommendationRow,
)
from atlas.logging import get_logger

log = get_logger(__name__)


class PruneCandidate(BaseModel):
    run_id: str
    account_alias: str
    started_at: datetime
    status: str
    nodes: int


class PrunePlan(BaseModel):
    keep: int
    candidates: list[PruneCandidate]
    kept: int  # runs that stay (newest / protected)


async def _referenced_run_ids(db: AsyncSession) -> set[str]:
    """Run ids that recommendations or enablement plans/audits point at."""
    referenced: set[str] = set(
        (await db.scalars(select(distinct(RecommendationRow.collection_id)))).all()
    )
    # plan_json carries the collection whose graph informed the plan; scan in
    # Python — audit rows are few and the key layout is ours
    for table in (EnablementAuditRow, EnablementPlanRow):
        for plan_json in (await db.scalars(select(table.plan_json))).all():
            collection_id = (plan_json or {}).get("collection_id")
            if collection_id:
                referenced.add(str(collection_id))
    return referenced


async def plan_prune(db: AsyncSession, keep: int) -> PrunePlan:
    """What would be deleted — the default output of `atlas prune`."""
    referenced = await _referenced_run_ids(db)
    node_counts = dict(
        (
            await db.execute(
                select(NodeRow.collection_id, func.count()).group_by(NodeRow.collection_id)
            )
        )
        .tuples()
        .all()
    )

    runs = (
        await db.scalars(
            select(CollectionRunRow).order_by(
                CollectionRunRow.account_alias, CollectionRunRow.started_at.desc()
            )
        )
    ).all()
    by_account: dict[str, list[CollectionRunRow]] = {}
    for run in runs:
        by_account.setdefault(run.account_alias, []).append(run)

    candidates: list[PruneCandidate] = []
    kept = 0
    for account_runs in by_account.values():
        latest_finished = next(
            (r.id for r in account_runs if r.status in ("success", "partial")), None
        )
        for index, run in enumerate(account_runs):  # newest first
            protected = (
                index < keep or run.id == latest_finished or run.id in referenced
            )
            if protected:
                kept += 1
                continue
            candidates.append(
                PruneCandidate(
                    run_id=run.id,
                    account_alias=run.account_alias,
                    started_at=run.started_at,
                    status=run.status,
                    nodes=node_counts.get(run.id, 0),
                )
            )
    return PrunePlan(keep=keep, candidates=candidates, kept=kept)


async def execute_prune(db: AsyncSession, plan: PrunePlan) -> int:
    """Delete the planned candidates, one transaction per collection so a
    failure mid-way leaves whole snapshots, never half of one."""
    deleted = 0
    for candidate in plan.candidates:
        await db.execute(delete(EdgeRow).where(EdgeRow.collection_id == candidate.run_id))
        await db.execute(delete(NodeRow).where(NodeRow.collection_id == candidate.run_id))
        await db.execute(
            delete(CollectionRunRow).where(CollectionRunRow.id == candidate.run_id)
        )
        await db.commit()
        deleted += 1
        log.info(
            "pruned_collection",
            run_id=candidate.run_id,
            account=candidate.account_alias,
            nodes=candidate.nodes,
        )
    return deleted
