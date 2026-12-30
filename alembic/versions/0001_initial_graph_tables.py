"""initial graph tables: accounts, collection_runs, nodes, edges

Revision ID: 0001
Revises:
Create Date: 2026-07-15
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("alias", sa.String(64), primary_key=True),
        sa.Column("account_id", sa.String(12), nullable=False),
        sa.Column("role_arn", sa.Text(), nullable=False),
        sa.Column("external_id_ref", sa.Text(), nullable=True),
        sa.Column("regions", JSONB(), nullable=False, server_default="[]"),
        sa.Column("client_name", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )

    op.create_table(
        "collection_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "account_alias",
            sa.String(64),
            sa.ForeignKey("accounts.alias", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("stats", JSONB(), nullable=False, server_default="{}"),
        sa.Column("errors", JSONB(), nullable=False, server_default="[]"),
    )
    op.create_index("ix_collection_runs_account_alias", "collection_runs", ["account_alias"])

    op.create_table(
        "nodes",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("collection_id", sa.String(36), nullable=False),
        sa.Column("account_id", sa.String(12), nullable=False),
        sa.Column("region", sa.String(32), nullable=False),
        sa.Column("service", sa.String(32), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False, server_default=""),
        sa.Column("arn", sa.Text(), nullable=True),
        sa.Column("state", sa.String(64), nullable=True),
        sa.Column("tags", JSONB(), nullable=False, server_default="{}"),
        sa.Column("properties", JSONB(), nullable=False, server_default="{}"),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", "collection_id"),
    )
    op.create_index(
        "ix_nodes_account_service_type", "nodes", ["account_id", "service", "resource_type"]
    )
    op.create_index("ix_nodes_collection_id", "nodes", ["collection_id"])
    op.create_index("ix_nodes_tags_gin", "nodes", ["tags"], postgresql_using="gin")

    op.create_table(
        "edges",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("collection_id", sa.String(36), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("relation", sa.String(32), nullable=False),
        sa.Column("properties", JSONB(), nullable=False, server_default="{}"),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", "collection_id"),
    )
    op.create_index("ix_edges_source_id", "edges", ["source_id"])
    op.create_index("ix_edges_target_id", "edges", ["target_id"])
    op.create_index("ix_edges_relation", "edges", ["relation"])
    op.create_index("ix_edges_collection_id", "edges", ["collection_id"])


def downgrade() -> None:
    op.drop_table("edges")
    op.drop_table("nodes")
    op.drop_table("collection_runs")
    op.drop_table("accounts")
