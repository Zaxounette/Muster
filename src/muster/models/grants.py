"""Access grant, risk, finding, history, and directory account models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, utcnow


class Grant(Base):
    """Latest evaluated state of one person's grant along one chain."""

    __tablename__ = "grants"

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    baseline_id: Mapped[str] = mapped_column(String(80), index=True)
    person_id: Mapped[str] = mapped_column(String(80), index=True)
    person_name: Mapped[str] = mapped_column(String(160))
    # Used to match vendor change events to this grant's person.
    person_email: Mapped[str | None] = mapped_column(String(320))
    app: Mapped[str] = mapped_column(String(40), index=True)
    group_name: Mapped[str] = mapped_column(String(160))
    chain: Mapped[str] = mapped_column(String(80))
    result: Mapped[str] = mapped_column(String(20), index=True)  # conformant | drifted | unverifiable
    phase: Mapped[str | None] = mapped_column(String(20))  # transient | stuck | None
    region: Mapped[str | None] = mapped_column(String(20))  # systemic | config | out-of-band | None
    verification: Mapped[str] = mapped_column(String(24), default="config_and_logs")
    expected: Mapped[str] = mapped_column(String(200))
    actual: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    # The reconcile run that produced this state; evidence packs cite it.
    last_run_id: Mapped[str | None] = mapped_column(String(40))
    # "active": the access must be present. "leaver": the access must be gone.
    lifecycle: Mapped[str] = mapped_column(String(12), default="active", index=True)
    # When the grant entered its current lifecycle (a mover's move time).
    lifecycle_since: Mapped[datetime | None] = mapped_column()

    hops: Mapped[list[HopState]] = relationship(
        back_populates="grant",
        cascade="all, delete-orphan",
        order_by="HopState.ordinal",
    )


class HopState(Base):
    """One hop of the chain, as observed at the last reconcile."""

    __tablename__ = "hop_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    grant_id: Mapped[str] = mapped_column(
        ForeignKey("grants.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12))  # ok | warn | drift | unk
    detail: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    # Root-cause link to an earlier hop kind (e.g. push -> app_state), display only.
    caused_by: Mapped[str | None] = mapped_column(String(40))
    # Plan/SKU requirement when this hop is a coverage gap, not a failure.
    gap: Mapped[str | None] = mapped_column(String(200))
    # Exact response the downstream tool gave for this step (capped, redacted).
    raw: Mapped[str | None] = mapped_column(Text)
    # Why this step proves less than it could (connectors.base.PROOF_LIMITS).
    proof_limit: Mapped[str | None] = mapped_column(String(40))

    grant: Mapped[Grant] = relationship(back_populates="hops")


class Risk(Base):
    """M1: a configuration or account problem that a check finds. Not access."""

    __tablename__ = "risks"

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(16), index=True)
    type_id: Mapped[str | None] = mapped_column(String(60), index=True)
    app: Mapped[str] = mapped_column(String(40), index=True)
    label: Mapped[str] = mapped_column(String(80))
    group_name: Mapped[str] = mapped_column(String(160), default="")
    person_id: Mapped[str] = mapped_column(String(80), index=True)
    person_name: Mapped[str] = mapped_column(String(160))
    person_email: Mapped[str | None] = mapped_column(String(320))
    baseline_id: Mapped[str] = mapped_column(String(80), default="")
    expected: Mapped[str] = mapped_column(String(200), default="")
    actual: Mapped[str] = mapped_column(String(200), default="")
    first_seen: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    last_run_id: Mapped[str | None] = mapped_column(String(40))

    steps: Mapped[list[RiskStep]] = relationship(
        back_populates="risk", cascade="all, delete-orphan", order_by="RiskStep.ordinal",
    )

    @property
    def lifecycle(self) -> str:
        return self.source

    @property
    def chain(self) -> str:
        return self.label

    @property
    def hops(self) -> list[RiskStep]:
        return self.steps

    @property
    def result(self) -> str:
        return "drifted"

    @property
    def phase(self) -> None:
        return None

    @property
    def region(self) -> str:
        return "config"

    @property
    def verification(self) -> str:
        return "unverifiable"

    @property
    def lifecycle_since(self) -> datetime:
        return self.first_seen


class RiskStep(Base):
    """What a check read for a risk: one step, with its evidence and raw response."""

    __tablename__ = "risk_steps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    risk_id: Mapped[str] = mapped_column(ForeignKey("risks.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12))
    detail: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    caused_by: Mapped[str | None] = mapped_column(String(40))
    gap: Mapped[str | None] = mapped_column(String(200))
    raw: Mapped[str | None] = mapped_column(Text)
    proof_limit: Mapped[str | None] = mapped_column(String(40))

    risk: Mapped[Risk] = relationship(back_populates="steps")


class Finding(Base):
    """A durable problem. Reconciles update it, they do not recreate it, so age survives."""

    __tablename__ = "findings"

    id: Mapped[str] = mapped_column(String(220), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True, default="")
    grant_id: Mapped[str | None] = mapped_column(String(200), index=True)
    risk_id: Mapped[str | None] = mapped_column(String(200), index=True)
    hop_kind: Mapped[str] = mapped_column(String(40))
    hop_name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20), index=True)
    severity: Mapped[str] = mapped_column(String(12), index=True)
    status: Mapped[str] = mapped_column(String(12), index=True, default="open")
    age_minutes: Mapped[int] = mapped_column(Integer, default=0)
    assignee: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    acknowledged_at: Mapped[datetime | None] = mapped_column()
    muted_until: Mapped[datetime | None] = mapped_column()
    first_seen: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    root_kind: Mapped[str | None] = mapped_column(String(40))
    group_id: Mapped[str | None] = mapped_column(String(32), index=True)
    computed_severity: Mapped[str | None] = mapped_column(String(12))
    closed_at: Mapped[datetime | None] = mapped_column()
    type_id: Mapped[str | None] = mapped_column(String(60), index=True)


class GrantPeriod(Base):
    """One stretch of unchanged state for a grant: change-only history."""

    __tablename__ = "grant_history"
    __table_args__ = (
        Index("ix_grant_history_tenant_grant_ended", "tenant", "grant_id", "ended_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    grant_id: Mapped[str] = mapped_column(String(200), index=True)
    person_id: Mapped[str] = mapped_column(String(80), index=True)
    baseline_id: Mapped[str] = mapped_column(String(80))
    app: Mapped[str] = mapped_column(String(40))
    state_hash: Mapped[str] = mapped_column(String(64))
    result: Mapped[str] = mapped_column(String(20))
    phase: Mapped[str | None] = mapped_column(String(20))
    region: Mapped[str | None] = mapped_column(String(20))
    verification: Mapped[str] = mapped_column(String(24))
    expected: Mapped[str] = mapped_column(String(200))
    actual: Mapped[str] = mapped_column(String(200))
    hops: Mapped[str] = mapped_column(Text)
    changes: Mapped[str] = mapped_column(Text, default="[]")
    first_seen_at: Mapped[datetime] = mapped_column(index=True)
    last_confirmed_at: Mapped[datetime] = mapped_column()
    first_run_id: Mapped[str | None] = mapped_column(String(40))
    last_run_id: Mapped[str | None] = mapped_column(String(40))
    runs: Mapped[int] = mapped_column(Integer, default=1)
    ended_at: Mapped[datetime | None] = mapped_column(index=True)
    end_reason: Mapped[str | None] = mapped_column(String(20))
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    outage_effect: Mapped[str | None] = mapped_column(String(12))
    outage: Mapped[str | None] = mapped_column(Text)


class DirectoryAccount(Base):
    """One account a connector read, for the people directory."""

    __tablename__ = "directory_accounts"

    id: Mapped[str] = mapped_column(String(320), primary_key=True)
    tenant: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(40))
    source_idp: Mapped[str | None] = mapped_column(String(40), index=True, default=None)
    app: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), index=True, default="")
    name: Mapped[str] = mapped_column(String(160), default="")
    status: Mapped[str] = mapped_column(String(24))
    last_seen: Mapped[datetime] = mapped_column(default=utcnow)
    raw: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[str] = mapped_column(Text, default="[]")
    groups: Mapped[str | None] = mapped_column(Text)
    privilege: Mapped[str | None] = mapped_column(String(80))


class Leaver(Base):
    """A person the directory reports as inactive, watched until the exit is proven."""

    __tablename__ = "leavers"

    tenant: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str] = mapped_column(String(320), default="")
    status: Mapped[str] = mapped_column(String(24))
    left_at: Mapped[datetime] = mapped_column()
    source: Mapped[str] = mapped_column(String(12))
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
