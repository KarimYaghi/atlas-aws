"""widen enablement_audit.status — aborted:<code> statuses exceed 16 chars

Found live: the first real apply aborted with `aborted:assume_failed` (21
chars) and the audit INSERT itself failed on Postgres with
StringDataRightTruncationError, masking the real error. SQLite (the test
database) ignores VARCHAR lengths, so no test caught it.

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-16
"""

import sqlalchemy as sa

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "enablement_audit",
        "status",
        existing_type=sa.String(16),
        type_=sa.String(32),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "enablement_audit",
        "status",
        existing_type=sa.String(32),
        type_=sa.String(16),
        existing_nullable=False,
    )
