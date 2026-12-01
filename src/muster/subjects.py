"""M1: what a finding is about, an access (Grant) or a risk (Risk).

Readers ask for findings with their subject here, so no reader joins findings
to grants and silently drops the risks. The two subjects share the names a
reader shows (person, app, group, chain, lifecycle).
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from .models import Finding, Grant, HopState, Risk, RiskStep

Subject = Grant | Risk


def finding_rows(db: Session, tenant: str, *where: ColumnElement[bool], lifecycles: Iterable[str] | None = None,
                 subject: str = "all") -> list[tuple[Finding, Subject]]:
    """Findings of a tenant with their subject. `where` may name Finding columns only.

    `lifecycles` keeps subjects with one of these lifecycles (a risk's lifecycle
    is its source); `subject` is "access", "risk" or "all".
    """
    cycles = tuple(lifecycles) if lifecycles is not None else None
    out: list[tuple[Finding, Subject]] = []
    if subject in ("all", "access"):
        stmt = select(Finding, Grant).join(Grant, Grant.id == Finding.grant_id).where(Grant.tenant == tenant, *where)
        if cycles is not None:
            stmt = stmt.where(Grant.lifecycle.in_(cycles))
        out += [(f, g) for f, g in db.execute(stmt).all()]
    if subject in ("all", "risk"):
        risk_stmt = select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id).where(Risk.tenant == tenant, *where)
        if cycles is not None:
            risk_stmt = risk_stmt.where(Risk.source.in_(cycles))
        out += [(f, r) for f, r in db.execute(risk_stmt).all()]
    return out


def subject_of(db: Session, finding: Finding) -> Subject | None:
    if finding.grant_id:
        return db.get(Grant, finding.grant_id)
    if finding.risk_id:
        return db.get(Risk, finding.risk_id)
    return None


def first_step(db: Session, subject_ids: list[str], kind: str) -> HopState | RiskStep | None:
    """The first step of this kind among these subjects (an access hop or a risk step)."""
    hop = db.scalars(select(HopState).where(HopState.grant_id.in_(subject_ids), HopState.kind == kind)
                     .order_by(HopState.grant_id).limit(1)).first()
    if hop is not None:
        return hop
    return db.scalars(select(RiskStep).where(RiskStep.risk_id.in_(subject_ids), RiskStep.kind == kind)
                      .order_by(RiskStep.risk_id).limit(1)).first()
