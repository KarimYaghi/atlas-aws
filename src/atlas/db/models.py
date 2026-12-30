"""SQLAlchemy models (spec Section 5.5).

JSONB on PostgreSQL, plain JSON elsewhere (the test suite runs on SQLite).
Nodes/edges are immutable snapshots keyed by (id, collection_id) — never
mutated in place; "current graph" is the latest successful run per account.
"""

from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map: ClassVar = {dict[str, Any]: JSONVariant, list[Any]: JSONVariant}


class AccountRow(Base):
    __tablename__ = "accounts"

    alias: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(12), nullable=False)
    role_arn: Mapped[str] = mapped_column(Text, nullable=False)
    external_id_ref: Mapped[str | None] = mapped_column(Text)
    regions: Mapped[list[Any]] = mapped_column(default=list)
    client_name: Mapped[str | None] = mapped_column(Text)
    profile: Mapped[str | None] = mapped_column(Text)
    # Phase 5 write role (S1); None = account is read-only
    enablement_role_arn: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CollectionRunRow(Base):
    __tablename__ = "collection_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_alias: Mapped[str] = mapped_column(
        ForeignKey("accounts.alias", ondelete="CASCADE"), nullable=False, index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(default=dict)
    errors: Mapped[list[Any]] = mapped_column(default=list)


class NodeRow(Base):
    __tablename__ = "nodes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    collection_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(12), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    service: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(Text, default="")
    arn: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(String(64))
    tags: Mapped[dict[str, Any]] = mapped_column(default=dict)
    properties: Mapped[dict[str, Any]] = mapped_column(default=dict)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_nodes_account_service_type", "account_id", "service", "resource_type"),
        Index("ix_nodes_collection_id", "collection_id"),
        Index("ix_nodes_tags_gin", "tags", postgresql_using="gin"),
    )


class EdgeRow(Base):
    __tablename__ = "edges"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    collection_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str] = mapped_column(Text, nullable=False)
    relation: Mapped[str] = mapped_column(String(32), nullable=False)
    properties: Mapped[dict[str, Any]] = mapped_column(default=dict)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_edges_source_id", "source_id"),
        Index("ix_edges_target_id", "target_id"),
        Index("ix_edges_relation", "relation"),
        Index("ix_edges_collection_id", "collection_id"),
    )


# --- AI layer (Phase 4, spec Sections 2-4) ----------------------------------


class TokenUsageRow(Base):
    """Append-only ledger of LLM spend; the daily budget sums rows by `day`
    (spec 2.1). One row per finished chat/advisor request."""

    __tablename__ = "token_usage"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    day: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD (UTC)
    feature: Mapped[str] = mapped_column(String(16), nullable=False)  # chat | advisor
    input_tokens: Mapped[int] = mapped_column(default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_token_usage_day", "day"),)


class ChatSessionRow(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    account_scope: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChatMessageRow(Base):
    """Full block structure (text + tool_use + tool_result) so replays are
    faithful (spec 2.4). `content` holds the Anthropic content-block list."""

    __tablename__ = "chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user | assistant
    content: Mapped[list[Any]] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RecommendationRow(Base):
    """One advisor finding, deduped by (account, lens, dedup_key) across runs
    with a carried `first_seen` (spec Section 3)."""

    __tablename__ = "recommendations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    collection_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    account_alias: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    lens: Mapped[str] = mapped_column(String(16), nullable=False)  # cost|optimization|cleansing
    dedup_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_recommendations_account_lens", "account_alias", "lens"),)


class PricingCacheRow(Base):
    """Price List query results, keyed by a stable cache key, 7-day TTL
    (spec Section 4)."""

    __tablename__ = "pricing_cache"

    cache_key: Mapped[str] = mapped_column(Text, primary_key=True)
    service_code: Mapped[str] = mapped_column(String(32), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EnablementPlanRow(Base):
    """A rendered enablement plan (Phase 5, spec 5.1). Short-lived: expires
    10 minutes after creation; apply flips status exactly once."""

    __tablename__ = "enablement_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    service_key: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_json: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TagPolicyRow(Base):
    """Required-tag policy per account (Phase 6 spec Section 5). The row with
    alias '*' is the global default, applied to accounts without their own."""

    __tablename__ = "tag_policies"

    account_alias: Mapped[str] = mapped_column(String(64), primary_key=True)
    required_keys: Mapped[list[Any]] = mapped_column(default=list)
    allowed_values: Mapped[dict[str, Any]] = mapped_column(default=dict)  # key -> [values]
    applies_to_types: Mapped[list[Any]] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


# --- Phase 6: CloudTrail timeline cache (spec Section 4) ---------------------


class CloudTrailEventRow(Base):
    """One cached management event from cloudtrail:LookupEvents. The 90-day
    Event history is the source; rows here only save re-queries — CloudTrail
    itself remains the authority."""

    __tablename__ = "cloudtrail_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_name: Mapped[str] = mapped_column(String(128), nullable=False)
    event_source: Mapped[str] = mapped_column(String(128), nullable=False)
    username: Mapped[str] = mapped_column(Text, default="")
    user_arn: Mapped[str] = mapped_column(Text, default="")
    source_ip: Mapped[str] = mapped_column(String(64), default="")
    resources: Mapped[list[Any]] = mapped_column(default=list)  # [{type, name}]
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)  # parsed CloudTrailEvent
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        Index("ix_ct_events_account_time", "account_alias", "event_time"),
        Index("ix_ct_events_event_name", "event_name"),
    )


class CloudTrailFetchWindowRow(Base):
    """A time window already fetched from AWS for (account, region). Re-querying
    a covered window must not re-hit AWS — only the gaps are fetched."""

    __tablename__ = "cloudtrail_fetch_windows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    from_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    to_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (Index("ix_ct_windows_account_region", "account_alias", "region"),)


class EnablementAuditRow(Base):
    """Append-only record of every apply (Phase 5, spec 5.6). No update or
    delete path exists anywhere in the codebase — rows are only inserted."""

    __tablename__ = "enablement_audit"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    account_alias: Mapped[str] = mapped_column(String(64), nullable=False)
    region: Mapped[str] = mapped_column(String(32), nullable=False)
    service_key: Mapped[str] = mapped_column(String(32), nullable=False)
    plan_json: Mapped[dict[str, Any]] = mapped_column(default=dict)
    confirmation: Mapped[str] = mapped_column(Text, nullable=False)
    caller: Mapped[str] = mapped_column(Text, nullable=False)  # token identity + source ip
    # applied | failed | aborted:<code> — String(32) fits the longest code
    # (found live: "aborted:assume_failed" overflowed the original String(16)
    # on Postgres; SQLite tests ignore VARCHAR lengths and never caught it)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    results_json: Mapped[list[Any]] = mapped_column(default=list)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_enablement_audit_account", "account_alias"),)
