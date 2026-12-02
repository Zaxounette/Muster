"""add test_run_evidence table for per-run evidence snapshots

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 21:55:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "test_run_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=40), nullable=False),
        sa.Column("scope", sa.String(length=12), nullable=False, server_default="full"),
        sa.Column("test_key", sa.String(length=160), nullable=False),
        sa.Column("app", sa.String(length=40), nullable=False),
        sa.Column("ran_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("evaluated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failing_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pending_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("summary", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_test_run_evidence_tenant", "test_run_evidence", ["tenant"], unique=False)
    op.create_index("ix_test_run_evidence_run_id", "test_run_evidence", ["run_id"], unique=False)
    op.create_index("ix_test_run_evidence_test_key", "test_run_evidence", ["test_key"], unique=False)
    op.create_index("ix_test_run_evidence_app", "test_run_evidence", ["app"], unique=False)
    op.create_index("ix_test_run_evidence_ran_at", "test_run_evidence", ["ran_at"], unique=False)
    op.create_index(
        "ix_test_run_evidence_tenant_test_ran",
        "test_run_evidence",
        ["tenant", "test_key", "ran_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_test_run_evidence_tenant_test_ran", table_name="test_run_evidence")
    op.drop_index("ix_test_run_evidence_ran_at", table_name="test_run_evidence")
    op.drop_index("ix_test_run_evidence_app", table_name="test_run_evidence")
    op.drop_index("ix_test_run_evidence_test_key", table_name="test_run_evidence")
    op.drop_index("ix_test_run_evidence_run_id", table_name="test_run_evidence")
    op.drop_index("ix_test_run_evidence_tenant", table_name="test_run_evidence")
    op.drop_table("test_run_evidence")
