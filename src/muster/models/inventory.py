"""Inventory DB entities and content-addressed raw evidence blobs (#114)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, utcnow


class EvidenceBlob(Base):
    """Content-addressed raw vendor evidence payload, deduplicated by SHA-256."""

    __tablename__ = "evidence_blobs"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_json: Mapped[str] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


class InventoryEntity(Base):
    """Normalized vendor entity cached in the local Inventory DB."""

    __tablename__ = "inventory_entities"
    __table_args__ = (
        Index("ix_inventory_tenant_app_type", "tenant", "app", "entity_type"),
    )

    id: Mapped[str] = mapped_column(String(320), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    app: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    external_id: Mapped[str] = mapped_column(String(240))
    email_key: Mapped[str] = mapped_column(String(320), index=True, default="")
    data_json: Mapped[str] = mapped_column(Text, default="{}")
    raw_sha256: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("evidence_blobs.sha256", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    observed_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    sync_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
