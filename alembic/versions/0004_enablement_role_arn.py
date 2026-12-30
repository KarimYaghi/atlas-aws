"""add accounts.enablement_role_arn — Phase 5 write role, opt-in per account (S1)

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-16
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("enablement_role_arn", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("accounts", "enablement_role_arn")
