"""Phase 6 — CloudTrail timeline cache (spec Section 4).

cloudtrail_events caches LookupEvents results; cloudtrail_fetch_windows tracks
which (account, region, time-range) windows were already fetched so re-queries
only hit AWS for the gaps.

Revision ID: 0007
Revises: 0006
Create Date: 2026-07-16
"""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

JSONB = sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "cloudtrail_events",
        sa.Column("event_id", sa.String(64), primary_key=True),
        sa.Column("account_alias", sa.String(64), nullable=False),
        sa.Column("region", sa.String(32), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_name", sa.String(128), nullable=False),
        sa.Column("event_source", sa.String(128), nullable=False),
        sa.Column("username", sa.Text(), nullable=False, server_default=""),
        sa.Column("user_arn", sa.Text(), nullable=False, server_default=""),
        sa.Column("source_ip", sa.String(64), nullable=False, server_default=""),
        sa.Column("resources", JSONB, nullable=False),
        sa.Column("raw", JSONB, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_ct_events_account_time", "cloudtrail_events", ["account_alias", "event_time"]
    )
    op.create_index("ix_ct_events_event_name", "cloudtrail_events", ["event_name"])

    op.create_table(
        "cloudtrail_fetch_windows",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_alias", sa.String(64), nullable=False),
        sa.Column("region", sa.String(32), nullable=False),
        sa.Column("from_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("to_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_ct_windows_account_region",
        "cloudtrail_fetch_windows",
        ["account_alias", "region"],
    )


def downgrade() -> None:
    op.drop_table("cloudtrail_fetch_windows")
    op.drop_table("cloudtrail_events")
