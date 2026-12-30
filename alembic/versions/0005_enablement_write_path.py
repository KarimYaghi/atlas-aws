"""enablement_plans + enablement_audit — Phase 5 write path (spec 5.1, 5.6)

Revision ID: 0005
Revises: 0004
Create Date: 2026-07-16
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

JSONVariant = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "enablement_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("account_alias", sa.String(64), nullable=False),
        sa.Column("region", sa.String(32), nullable=False),
        sa.Column("service_key", sa.String(32), nullable=False),
        sa.Column("plan_json", JSONVariant, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "enablement_audit",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("plan_id", sa.String(36), nullable=False),
        sa.Column("account_alias", sa.String(64), nullable=False),
        sa.Column("region", sa.String(32), nullable=False),
        sa.Column("service_key", sa.String(32), nullable=False),
        sa.Column("plan_json", JSONVariant, nullable=False),
        sa.Column("confirmation", sa.Text(), nullable=False),
        sa.Column("caller", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("results_json", JSONVariant, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_enablement_audit_account", "enablement_audit", ["account_alias"])


def downgrade() -> None:
    op.drop_index("ix_enablement_audit_account", table_name="enablement_audit")
    op.drop_table("enablement_audit")
    op.drop_table("enablement_plans")
