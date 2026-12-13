"""Connector config, health, reconcile runs, vendor status, and change event models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, utcnow


class ReconcileRun(Base):
    __tablename__ = "reconcile_runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    scope: Mapped[str] = mapped_column(String(12), default="full")
    started_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    finished_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(16), default="running")
    grants: Mapped[int] = mapped_column(Integer, default=0)
    findings: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class Watermark(Base):
    """Per-source cursor. Pull-first, so the watermark is what 'we have seen up to' means."""

    __tablename__ = "watermarks"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    cursor: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class VendorIncident(Base):
    """One incident from a vendor status page or feed, normalised."""

    __tablename__ = "vendor_incidents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    app: Mapped[str] = mapped_column(String(40), index=True)
    external_id: Mapped[str] = mapped_column(String(240))
    title: Mapped[str] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(12), index=True)
    impact: Mapped[str] = mapped_column(String(16), default="unknown")
    started_at: Mapped[datetime | None] = mapped_column()
    updated_at: Mapped[datetime | None] = mapped_column()
    resolved_at: Mapped[datetime | None] = mapped_column()
    url: Mapped[str] = mapped_column(String(400), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    last_seen: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class VendorStatus(Base):
    """Latest rolled-up status for one app, so the UI can explain itself."""

    __tablename__ = "vendor_status"

    app: Mapped[str] = mapped_column(String(40), primary_key=True)
    state: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(String(300), default="")
    url: Mapped[str] = mapped_column(String(400), default="")
    checked_at: Mapped[datetime | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(String(240))


class ConnectorConfig(Base):
    """A connector's config managed in the dashboard."""

    __tablename__ = "connector_configs"

    tenant: Mapped[str] = mapped_column(String(64), primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    values: Mapped[str] = mapped_column(Text, default="{}")
    secrets: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(320))


class ConnectorHealth(Base):
    """Per-plugin read health, from scheduled passes and on-demand test reads."""

    __tablename__ = "connector_health"

    tenant: Mapped[str] = mapped_column(String(64), primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column()
    last_error_at: Mapped[datetime | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(String(400))
    last_pass_at: Mapped[datetime | None] = mapped_column()
    last_pass_ok: Mapped[int] = mapped_column(Integer, default=0)
    last_pass_errors: Mapped[int] = mapped_column(Integer, default=0)
    last_test_at: Mapped[datetime | None] = mapped_column()
    last_test_status: Mapped[str | None] = mapped_column(String(16))
    last_test: Mapped[str | None] = mapped_column(Text)
    last_test_by: Mapped[str | None] = mapped_column(String(320))


class CoverageGap(Base):
    """A step the customer's plan or opt-in credentials do not let us read."""

    __tablename__ = "coverage_gaps"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    grant_id: Mapped[str] = mapped_column(String(200), index=True)
    person_id: Mapped[str] = mapped_column(String(80))
    person_name: Mapped[str] = mapped_column(String(160))
    baseline_id: Mapped[str] = mapped_column(String(80))
    app: Mapped[str] = mapped_column(String(40), index=True)
    group_name: Mapped[str] = mapped_column(String(160))
    hop_kind: Mapped[str] = mapped_column(String(40))
    hop_name: Mapped[str] = mapped_column(String(80))
    requirement: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), index=True, default="open")
    first_seen: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(default=utcnow)


class ChangeEventRow(Base):
    """An administrative change read from a vendor audit log (read-only)."""

    __tablename__ = "change_events"
    __table_args__ = (
        Index("ix_change_events_tenant_occurred", "tenant", "occurred_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(64), index=True)
    external_id: Mapped[str] = mapped_column(String(200))
    occurred_at: Mapped[datetime] = mapped_column(index=True)
    actor: Mapped[str] = mapped_column(String(320), default="")
    action: Mapped[str] = mapped_column(String(160))
    summary: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str | None] = mapped_column(String(40))
    signal: Mapped[str | None] = mapped_column(String(32), index=True)
    groups: Mapped[str] = mapped_column(Text, default="[]")
    people: Mapped[str] = mapped_column(Text, default="[]")
    raw: Mapped[str] = mapped_column(Text, default="")
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    ingested_at: Mapped[datetime] = mapped_column(default=utcnow)


class TestRunEvidence(Base):
    """Per-run snapshot of observed state and redacted raw evidence for one test."""

    __tablename__ = "test_run_evidence"
    __table_args__ = (
        Index("ix_test_run_evidence_tenant_test_ran", "tenant", "test_key", "ran_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(String(40), index=True)
    scope: Mapped[str] = mapped_column(String(12), default="full")
    test_key: Mapped[str] = mapped_column(String(160), index=True)
    app: Mapped[str] = mapped_column(String(40), index=True)
    ran_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    observed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(20))  # failing | pending | passing | not_provable
    evaluated_count: Mapped[int] = mapped_column(Integer, default=0)
    failing_count: Mapped[int] = mapped_column(Integer, default=0)
    pending_count: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[str] = mapped_column(String(300), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
