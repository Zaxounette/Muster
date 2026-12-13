"""add inventory_entities, evidence_blobs, and test_run_evidence.observed_at

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08 23:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "evidence_blobs",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("sha256"),
    )
    op.create_index("ix_evidence_blobs_first_seen_at", "evidence_blobs", ["first_seen_at"], unique=False)

    op.create_table(
        "inventory_entities",
        sa.Column("id", sa.String(length=320), nullable=False),
        sa.Column("tenant", sa.String(length=64), nullable=False),
        sa.Column("app", sa.String(length=40), nullable=False),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("external_id", sa.String(length=240), nullable=False),
        sa.Column("email_key", sa.String(length=320), nullable=False, server_default=""),
        sa.Column("data_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("raw_sha256", sa.String(length=64), nullable=True),
        sa.Column("observed_at", sa.DateTime(), nullable=False),
        sa.Column("sync_run_id", sa.String(length=40), nullable=True),
        sa.ForeignKeyConstraint(["raw_sha256"], ["evidence_blobs.sha256"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inventory_entities_tenant", "inventory_entities", ["tenant"], unique=False)
    op.create_index("ix_inventory_entities_app", "inventory_entities", ["app"], unique=False)
    op.create_index("ix_inventory_entities_entity_type", "inventory_entities", ["entity_type"], unique=False)
    op.create_index("ix_inventory_entities_email_key", "inventory_entities", ["email_key"], unique=False)
    op.create_index("ix_inventory_entities_raw_sha256", "inventory_entities", ["raw_sha256"], unique=False)
    op.create_index("ix_inventory_entities_observed_at", "inventory_entities", ["observed_at"], unique=False)
    op.create_index(
        "ix_inventory_tenant_app_type",
        "inventory_entities",
        ["tenant", "app", "entity_type"],
        unique=False,
    )

    with op.batch_alter_table("test_run_evidence", schema=None) as batch_op:
        batch_op.add_column(sa.Column("observed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("test_run_evidence", schema=None) as batch_op:
        batch_op.drop_column("observed_at")

    op.drop_index("ix_inventory_tenant_app_type", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_observed_at", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_raw_sha256", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_email_key", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_entity_type", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_app", table_name="inventory_entities")
    op.drop_index("ix_inventory_entities_tenant", table_name="inventory_entities")
    op.drop_table("inventory_entities")

    op.drop_index("ix_evidence_blobs_first_seen_at", table_name="evidence_blobs")
    op.drop_table("evidence_blobs")
