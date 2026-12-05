"""drop severity and computed_severity from findings

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05 21:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.drop_index("ix_findings_severity")
        batch_op.drop_column("computed_severity")
        batch_op.drop_column("severity")


def downgrade() -> None:
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("severity", sa.String(length=12), nullable=False, server_default="medium"))
        batch_op.add_column(sa.Column("computed_severity", sa.String(length=12), nullable=True))
        batch_op.create_index("ix_findings_severity", ["severity"], unique=False)
