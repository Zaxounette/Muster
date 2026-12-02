"""add source_idp column to directory_accounts

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "directory_accounts",
        sa.Column("source_idp", sa.String(length=40), nullable=True),
    )
    op.create_index(
        "ix_directory_accounts_source_idp",
        "directory_accounts",
        ["source_idp"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_directory_accounts_source_idp", table_name="directory_accounts")
    op.drop_column("directory_accounts", "source_idp")
