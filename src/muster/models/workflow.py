"""Spec versions, check settings, and remediation link models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, utcnow


class SpecVersion(Base):
    """One published version of a tenant's spec. Immutable; the latest is live."""

    __tablename__ = "spec_versions"
    __table_args__ = (UniqueConstraint("tenant", "version", name="uq_spec_versions_tenant_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    yaml: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    summary: Mapped[str] = mapped_column(Text, default="{}")
    restored_from: Mapped[int | None] = mapped_column(Integer)


class CheckSetting(Base):
    """M9: a check that a tenant turned off (no row: on)."""

    __tablename__ = "check_settings"

    tenant: Mapped[str] = mapped_column(String(64), primary_key=True)
    type_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    set_by: Mapped[str] = mapped_column(String(320), default="")
    set_at: Mapped[datetime] = mapped_column(default=utcnow)


class RemediationLink(Base):
    """A ticket or message where the team handles a root cause (S3, v0.61.0)."""

    __tablename__ = "remediation_links"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(40), index=True)
    url: Mapped[str] = mapped_column(String(600))
    label: Mapped[str] = mapped_column(String(80), default="")
    added_by: Mapped[str] = mapped_column(String(320), default="")
    added_at: Mapped[datetime] = mapped_column(default=utcnow)
