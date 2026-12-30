"""Digest builder (Phase 6 spec 6.1) — deterministic, from data that already
exists: collection freshness, the diff against the previous run, the exposure
delta, new advisor recommendations, enablement audit entries, and tag coverage
when it moved more than a point.

Ordering is fixed and severity-driven. If nothing notable fired, the digest is
one line — a digest that pads to look busy trains people to stop reading it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.core.graph import CollectionRun, GraphStore
from atlas.core.registry import AccountRegistry
from atlas.db.models import EnablementAuditRow, RecommendationRow
from atlas.diff.models import GraphDiff, Significance
from atlas.logging import get_logger
from atlas.tags.compliance import compute_tag_compliance
from atlas.tags.policy import TagPolicyStore

log = get_logger(__name__)

_MAX_LINES_PER_SECTION = 10


class AccountDigest(BaseModel):
    alias: str
    collection_status: str | None = None  # success | partial | None = never collected
    collected_at: datetime | None = None
    # fixed severity order (spec 6.1): open_admin, newly exposed, security,
    # blackholed routes, structural, high-severity recommendations
    open_admin: list[str] = Field(default_factory=list)
    newly_exposed: list[str] = Field(default_factory=list)
    no_longer_exposed: list[str] = Field(default_factory=list)
    security_changes: list[str] = Field(default_factory=list)
    blackholed_routes: list[str] = Field(default_factory=list)
    structural_note: str | None = None
    new_recommendations: list[str] = Field(default_factory=list)
    enablement_entries: list[str] = Field(default_factory=list)
    tag_coverage_note: str | None = None
    warnings: list[str] = Field(default_factory=list)
    notable: bool = False


class Digest(BaseModel):
    generated_at: datetime
    since: datetime
    accounts: list[AccountDigest] = Field(default_factory=list)
    notable: bool = False
    lede: str | None = None  # optional AI summary of the computed digest (6.2)


class DigestBuilder:
    def __init__(self, db: AsyncSession) -> None:
        self._db = db
        self._store = GraphStore(db)

    async def build(
        self, *, since: datetime, accounts: list[str] | None = None
    ) -> Digest:
        registry = AccountRegistry(self._db)
        known = await registry.list()
        aliases = accounts or [a.alias for a in known if a.enabled]
        digest = Digest(generated_at=datetime.now(UTC), since=since)
        for alias in sorted(aliases):
            digest.accounts.append(await self._account_digest(alias, since))
        digest.notable = any(a.notable for a in digest.accounts)
        return digest

    async def _account_digest(self, alias: str, since: datetime) -> AccountDigest:
        entry = AccountDigest(alias=alias)
        latest = await self._store.latest_collection(alias)
        if latest is None:
            return entry
        entry.collection_status = latest.status
        entry.collected_at = latest.started_at

        runs = await self._store.list_runs(alias, limit=2)
        previous: CollectionRun | None = runs[1] if len(runs) > 1 else None
        if previous is not None:
            diff = await self._store.diff(alias, previous.id, latest.id)
            self._apply_diff(entry, diff)
            await self._tag_note(entry, alias, previous, latest)

        entry.new_recommendations = await self._recommendations(alias, since)
        entry.enablement_entries = await self._enablement(alias, since)
        entry.notable = bool(
            entry.open_admin
            or entry.newly_exposed
            or entry.security_changes
            or entry.blackholed_routes
            or entry.structural_note
            or entry.new_recommendations
            or entry.enablement_entries
            or entry.tag_coverage_note
        )
        return entry

    # -- sections ------------------------------------------------------------

    def _apply_diff(self, entry: AccountDigest, diff: GraphDiff) -> None:
        entry.warnings = list(diff.warnings)
        for resource in diff.exposure_delta.newly_exposed:
            line = f"{resource.name} ({resource.resource_type}) — " + " → ".join(resource.path)
            if resource.severity == "open_admin":
                entry.open_admin.append(line)
            else:
                entry.newly_exposed.append(f"[{resource.severity}] {line}")
        entry.no_longer_exposed = [
            f"{r.name} ({r.resource_type})" for r in diff.exposure_delta.no_longer_exposed
        ]

        security: list[str] = []
        for change in diff.changed_nodes:
            if change.significance is Significance.SECURITY:
                paths = ", ".join(dict.fromkeys(c.path.split(".")[-1] for c in change.changes))
                security.append(f"~ {change.resource_type} {change.name}: {paths}")
        for edges, mark in ((diff.added_edges, "+"), (diff.removed_edges, "-"),
                            (diff.modified_edges, "~")):
            for edge in edges:
                if edge.significance is Significance.SECURITY:
                    security.append(
                        f"{mark} {edge.relation} {edge.source_name} → {edge.target_name}"
                    )
                if (
                    edge.relation == "ROUTES_TO"
                    and (edge.properties_after or {}).get("state") == "blackhole"
                ):
                    entry.blackholed_routes.append(
                        f"{edge.source_name} → {edge.target_name} "
                        f"({(edge.properties_after or {}).get('destination_cidr', '?')})"
                    )
        entry.security_changes = _cap(security)

        # structural: counts only — cosmetic is excluded entirely (spec 6.1)
        added, removed = diff.summary.nodes_added, diff.summary.nodes_removed
        if added or removed:
            entry.structural_note = f"+{added} / -{removed} resources"

    async def _tag_note(
        self, entry: AccountDigest, alias: str, previous: CollectionRun, latest: CollectionRun
    ) -> None:
        policy, source = await TagPolicyStore(self._db).resolve(alias)
        if policy is None or not policy.required_keys:
            return
        payload_prev = await self._store.graph_for_run(previous)
        payload_now = await self._store.graph_for_run(latest)
        before = compute_tag_compliance(alias, previous.id, payload_prev.nodes, policy, source)
        after = compute_tag_compliance(alias, latest.id, payload_now.nodes, policy, source)
        moved = abs(after.coverage_pct - before.coverage_pct) > 1.0
        if before.in_scope and after.in_scope and moved:
            entry.tag_coverage_note = (
                f"tag coverage {after.coverage_pct}% (was {before.coverage_pct}%)"
            )

    async def _recommendations(self, alias: str, since: datetime) -> list[str]:
        rows = (
            await self._db.scalars(
                select(RecommendationRow)
                .where(
                    RecommendationRow.account_alias == alias,
                    RecommendationRow.first_seen >= since,
                )
                .order_by(RecommendationRow.first_seen.desc())
            )
        ).all()
        lines = [
            f"[{payload.get('severity', '?')}] {payload.get('title', row.dedup_key)}"
            for row in rows
            if (payload := _payload(row)) and payload.get("severity") == "high"
        ]
        return _cap(lines)

    async def _enablement(self, alias: str, since: datetime) -> list[str]:
        rows = (
            await self._db.scalars(
                select(EnablementAuditRow)
                .where(
                    EnablementAuditRow.account_alias == alias,
                    EnablementAuditRow.started_at >= since,
                )
                .order_by(EnablementAuditRow.started_at.desc())
            )
        ).all()
        return _cap(
            [
                f"{row.service_key} {row.status} in {row.region} (plan {row.plan_id[:8]})"
                for row in rows
            ]
        )


def _payload(row: RecommendationRow) -> dict[str, Any]:
    return dict(row.payload or {})


def _cap(lines: list[str], limit: int = _MAX_LINES_PER_SECTION) -> list[str]:
    if len(lines) <= limit:
        return lines
    return [*lines[:limit], f"… and {len(lines) - limit} more"]
