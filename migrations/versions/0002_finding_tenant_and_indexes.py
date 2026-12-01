"""add finding tenant column and hot-path composite indexes

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "findings",
        sa.Column("tenant", sa.String(length=64), nullable=False, server_default=""),
    )
    op.execute(
        sa.text(
            """
            UPDATE findings
            SET tenant = COALESCE(
                (SELECT grants.tenant FROM grants WHERE grants.id = findings.grant_id),
                (SELECT risks.tenant FROM risks WHERE risks.id = findings.risk_id),
                ''
            )
            WHERE tenant = ''
            """
        )
    )
    op.create_index(op.f("ix_findings_tenant"), "findings", ["tenant"], unique=False)

    op.create_index(
        "ix_login_failures_tenant_key_created",
        "login_failures",
        ["tenant", "key_hash", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_grant_history_tenant_grant_ended",
        "grant_history",
        ["tenant", "grant_id", "ended_at"],
        unique=False,
    )
    op.create_index(
        "ix_audit_events_tenant_created",
        "audit_events",
        ["tenant", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_change_events_tenant_occurred",
        "change_events",
        ["tenant", "occurred_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_reconcile_runs_started_at"),
        "reconcile_runs",
        ["started_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_reconcile_runs_started_at"), table_name="reconcile_runs")
    op.drop_index("ix_change_events_tenant_occurred", table_name="change_events")
    op.drop_index("ix_audit_events_tenant_created", table_name="audit_events")
    op.drop_index("ix_grant_history_tenant_grant_ended", table_name="grant_history")
    op.drop_index("ix_login_failures_tenant_key_created", table_name="login_failures")
    op.drop_index(op.f("ix_findings_tenant"), table_name="findings")
    with op.batch_alter_table("findings") as batch_op:
        batch_op.drop_column("tenant")
