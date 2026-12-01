"""Query, summary, and serialization helpers for the baseline API (split from api.py, #72)."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .connectors.base import NON_VERDICT_KINDS as NON_VERDICT_HOPS
from .models import (
    CoverageGap,
    Finding,
    Grant,
    HopState,
    ReconcileRun,
    VendorIncident,
    Watermark,
    access_lifecycles,
    phase_of,
    utcnow,
)
from .spec import Spec
from .specstore import current_spec
from .status import incident_context, incident_dict
from .subjects import Subject, subject_of


def _phase_of(grant: Subject) -> str:
    api_mod = sys.modules.get("muster.api")
    fn = getattr(api_mod, "phase_of", phase_of) if api_mod is not None else phase_of
    return fn(grant)


def get_spec(session: Session | None = None) -> Spec:
    """The live spec: the latest database version, or the file when locked."""
    return current_spec(session)


def _binding_of(grant_id: str) -> str | None:
    from .evaluate import parse_grant_id

    key = parse_grant_id(grant_id)[4]
    return key.split("@", 1)[0] or None if key else None


def _grant_dict(grant: Subject, *, with_hops: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": grant.id,
        "kind": "access",
        "tenant": grant.tenant,
        "baseline_id": grant.baseline_id,
        "person": {"id": grant.person_id, "name": grant.person_name},
        "app": grant.app,
        "group": grant.group_name,
        "binding": _binding_of(grant.id),
        "chain": grant.chain,
        "result": grant.result,
        "phase": grant.phase,
        "triage": _phase_of(grant),
        "region": grant.region,
        "verification": grant.verification,
        "lifecycle": grant.lifecycle,
        "expected": grant.expected,
        "actual": grant.actual,
        "updated_at": grant.updated_at,
    }
    if with_hops:
        data["hops"] = [
            {
                "ordinal": hop.ordinal,
                "kind": hop.kind,
                "name": hop.name,
                "status": hop.status,
                "detail": hop.detail,
                "evidence": hop.evidence,
                "note": hop.note,
                "caused_by": hop.caused_by,
                "gap": hop.gap,
                "raw": hop.raw,
                "proof_limit": hop.proof_limit,
            }
            for hop in grant.hops
        ]
    return data


def _effective_status(f: Finding, now: datetime | None = None) -> str:
    """A mute that has run out is open again, even before the next reconcile."""
    if f.status == "muted" and f.muted_until and f.muted_until <= (now or utcnow()):
        return "open"
    return f.status


def _finding_dict(
    f: Finding,
    now: datetime | None = None,
    grant: Subject | None = None,
    incident: VendorIncident | None = None,
) -> dict[str, Any]:
    status = _effective_status(f, now)
    return {
        "id": f.id,
        "grant_id": f.grant_id,
        "risk_id": f.risk_id,
        "grant": None if grant is None else {
            "id": grant.id,
            "person": {"id": grant.person_id, "name": grant.person_name},
            "app": grant.app,
            "group": grant.group_name,
            "chain": grant.chain,
            "result": grant.result,
        },
        "phase": _phase_of(grant) if grant is not None else "no_sla",
        "hop": {"kind": f.hop_kind, "name": f.hop_name},
        "root_kind": f.root_kind or f.hop_kind,
        "group_id": f.group_id or f"f-{f.id}",
        "kind": f.kind,
        "severity": f.severity,
        "status": status,
        "assignee": f.assignee,
        "note": f.note,
        "age_minutes": f.age_minutes,
        "first_seen": f.first_seen,
        "last_seen": f.last_seen,
        "muted_until": f.muted_until,
        "vendor_incident": incident_dict(incident),
    }


def _chain_stats(db: Session, product: str = "baseline") -> list[dict[str, Any]]:
    stmt = select(Grant.chain, Grant.result, func.count()).where(
        Grant.tenant == settings.tenant, Grant.lifecycle.in_(access_lifecycles(product)))
    rows = db.execute(stmt.group_by(Grant.chain, Grant.result)).all()
    chains: dict[str, dict[str, Any]] = {}
    for chain, result, count in rows:
        entry = chains.setdefault(
            chain, {"chain": chain, "total": 0, "conformant": 0, "drifted": 0, "unverifiable": 0}
        )
        entry["total"] += count
        if result in entry:
            entry[result] += count
    for entry in chains.values():
        total = entry["total"] or 1
        entry["conformance_pct"] = round(100 * entry["conformant"] / total, 1)
    return sorted(chains.values(), key=lambda c: c["chain"])


def _gap_counts(db: Session) -> dict[str, Any]:
    gaps = db.scalars(
        select(CoverageGap).where(CoverageGap.tenant == settings.tenant, CoverageGap.status == "open")
    ).all()
    return {
        "grants": len({g.grant_id for g in gaps}),
        "kinds": len({(g.app, g.hop_kind, g.requirement) for g in gaps}),
    }


def _tiers(db: Session) -> list[dict[str, Any]]:
    tiers = []
    for scope in ("fast", "medium", "full"):
        last = db.scalars(
            select(ReconcileRun)
            .where(ReconcileRun.scope == scope)
            .order_by(ReconcileRun.started_at.desc())
            .limit(1)
        ).first()
        watermark = db.get(Watermark, f"reconcile:{scope}")
        tiers.append({
            "scope": scope,
            "last_run": None if last is None else {
                "id": last.id,
                "status": last.status,
                "started_at": last.started_at,
                "finished_at": last.finished_at,
                "grants": last.grants,
            },
            "watermark": None if watermark is None else watermark.cursor,
        })
    return tiers


def _cadence(db: Session) -> dict[str, Any]:
    """One header line: the last full pass and the next pass due."""
    from .scheduler import tier_intervals

    last_full = db.scalars(
        select(ReconcileRun)
        .where(ReconcileRun.scope == "full", ReconcileRun.finished_at.is_not(None))
        .order_by(ReconcileRun.started_at.desc())
        .limit(1)
    ).first()
    next_at = None
    if settings.scheduler_enabled:
        for scope, interval in tier_intervals():
            if interval <= 0:
                continue
            last = db.scalars(
                select(ReconcileRun).where(ReconcileRun.scope == scope)
                .order_by(ReconcileRun.started_at.desc()).limit(1)
            ).first()
            if last is None:
                continue
            due = (last.finished_at or last.started_at) + timedelta(seconds=interval)
            if next_at is None or due < next_at:
                next_at = due
    return {
        "last_full_at": last_full.finished_at if last_full else None,
        "next_pass_at": next_at,
        "scheduler_enabled": settings.scheduler_enabled,
    }


def _leavers_line(db: Session) -> dict[str, Any]:
    from .groups import needs_action as _na

    data = _na(db, "leavers", top=0)
    return {"open": data["stuck"] + data["transient"], "stuck": data["stuck"], "people": data["people"]}


def _failing_hop(hops: Sequence[HopState]) -> HopState | None:
    """The first step that decides a bad result (gaps and evidence never do)."""
    for hop in hops:
        if hop.kind in NON_VERDICT_HOPS or hop.gap:
            continue
        if hop.status in ("drift", "warn", "unk"):
            return hop
    return None


def grant_summary(grant: Grant, root_kind: str | None = None) -> str:
    """One sentence for the top of the grant drawer: what is wrong, and where."""
    hops = sorted(grant.hops, key=lambda h: h.ordinal)
    failing = _failing_hop(hops)
    leaver = grant.lifecycle == "leaver"
    if grant.result == "conformant" or failing is None:
        return "The access was removed as the exit needs." if leaver else "The access arrived as the baseline says."
    if grant.result == "unverifiable":
        return f"The system cannot prove this access. It cannot read this step: {failing.name}."
    triage = _phase_of(grant)
    if leaver:
        when = {"transient": "is not removed yet", "stuck": "remains after the SLA"}.get(triage, "remains")
    else:
        when = {"transient": "did not arrive yet", "stuck": "did not arrive inside the SLA"}.get(
            triage, "is not as the baseline says")
    root = failing
    cause_kind = failing.caused_by or (root_kind if root_kind and root_kind != failing.kind else None)
    if cause_kind:
        root = next((h for h in reversed(hops) if h.ordinal < failing.ordinal and h.kind == cause_kind), failing)
    sentence = f"The access to {grant.group_name} {when}. Root cause: {root.name}."
    if root is not failing:
        sentence += f" It stops this step: {failing.name}."
    return sentence


class AssignRequest(BaseModel):
    assignee: str = Field(min_length=1, max_length=120)


class AckRequest(BaseModel):
    assignee: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=4000)


class MuteRequest(BaseModel):
    minutes: int = Field(default=240, ge=1, le=60 * 24 * 30)
    note: str | None = Field(default=None, max_length=4000)


def _finding_or_404(db: Session, finding_id: str) -> tuple[Finding, Subject, VendorIncident | None]:
    finding = db.get(Finding, finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="finding not found")
    grant = subject_of(db, finding)
    if grant is None or grant.tenant != settings.tenant:
        raise HTTPException(status_code=404, detail="finding has no subject")
    return finding, grant, incident_context(db).get(grant.app)
