"""add accounts.profile — optional AWS profile for the base session

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-15
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("accounts", sa.Column("profile", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("accounts", "profile")
