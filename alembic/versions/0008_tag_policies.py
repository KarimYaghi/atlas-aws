"""Phase 6 — tag compliance policies (spec Section 5).

One row per account; alias '*' is the global default policy.

Revision ID: 0008
Revises: 0007
Create Date: 2026-07-16
"""

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

JSONB = sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "tag_policies",
        sa.Column("account_alias", sa.String(64), primary_key=True),
        sa.Column("required_keys", JSONB, nullable=False),
        sa.Column("allowed_values", JSONB, nullable=False),
        sa.Column("applies_to_types", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("tag_policies")
