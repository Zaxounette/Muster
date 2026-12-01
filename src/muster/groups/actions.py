"""Root-cause grouping and blast radius.

Findings are per grant, so one broken Group Push strands every new hire behind
it as a separate finding. A root-cause group collects the findings that share
(tenant, baseline, app, group, root hop kind), where the root hop is the
culprit's ``caused_by`` when a connector knows it, else the culprit itself.

Group actions (acknowledge, mute, assign, reopen) apply to the member findings
that exist now. A person who joins the group later arrives as an open finding:
new impact is news, so it is never silently covered by an earlier decision.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..api import AckRequest, AssignRequest, MuteRequest, _effective_status
from ..audit import record
from ..db import get_db
from ..models import (
    Finding,
    utcnow,
)
from ..security import Principal, require_write
from ..status import incident_context
from .grouping import (
    SEVERITY_RANK,
    _build_group_context,
    _group_dict,
    _grouped,
    router,
)
from .queries import _group_or_404


def _apply(
    db: Session,
    request: Request,
    principal: Principal,
    gid: str,
    action: str,
    eligible: set[str],
    change: Callable[[Finding, datetime], None],
    detail: dict[str, Any],
) -> dict[str, Any]:
    now = utcnow()
    members = _group_or_404(db, gid)
    touched = [f for f, _ in members if _effective_status(f, now) in eligible]
    if not touched:
        raise HTTPException(status_code=409, detail=f"nothing to {action} in this group")
    for finding in touched:
        change(finding, now)
    record(
        db,
        f"finding_group.{action}",
        actor=principal,
        target_type="finding_group",
        target_id=gid,
        detail={**detail, "count": len(touched), "finding_ids": [f.id for f in touched]},
        request=request,
    )
    db.commit()
    return _group_dict(db, gid, _group_or_404(db, gid), incident_context(db))


@router.post("/finding-groups/{gid}/acknowledge")
def acknowledge_group(
    gid: str,
    request: Request,
    body: AckRequest | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    def change(finding: Finding, now: datetime) -> None:
        finding.status = "acknowledged"
        finding.acknowledged_at = now
        if body:
            finding.assignee = body.assignee or finding.assignee
            finding.note = body.note or finding.note

    return _apply(db, request, principal, gid, "acknowledge", {"open"}, change,
                  {"assignee": body.assignee if body else None, "note": body.note if body else None})


@router.post("/finding-groups/{gid}/mute")
def mute_group(
    gid: str,
    body: MuteRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    def change(finding: Finding, now: datetime) -> None:
        finding.status = "muted"
        finding.muted_until = now + timedelta(minutes=body.minutes)
        if body.note:
            finding.note = body.note

    return _apply(db, request, principal, gid, "mute", {"open", "acknowledged"}, change,
                  {"minutes": body.minutes, "note": body.note})


@router.post("/finding-groups/{gid}/assign")
def assign_group(
    gid: str,
    body: AssignRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    def change(finding: Finding, _now: datetime) -> None:
        finding.assignee = body.assignee

    return _apply(db, request, principal, gid, "assign", {"open", "acknowledged", "muted"}, change,
                  {"assignee": body.assignee})


@router.post("/finding-groups/{gid}/reopen")
def reopen_group(
    gid: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    def change(finding: Finding, _now: datetime) -> None:
        finding.status = "open"
        finding.acknowledged_at = None
        finding.muted_until = None

    return _apply(db, request, principal, gid, "reopen", {"acknowledged", "muted"}, change, {})


def needs_action(db: Session, product: str, top: int = 5) -> dict[str, Any]:
    """The Overview's "Needs action" card: open root causes by phase.

    Stuck root causes are past the SLA and need a person; transient ones can
    still arrive. Counts are root causes, plus the distinct people they affect.
    """
    incidents = incident_context(db)
    grouped = _grouped(db, product)
    ctx = _build_group_context(db, grouped)
    groups = [_group_dict(db, gid, members, incidents, ctx=ctx) for gid, members in grouped.items()]
    groups = [g for g in groups if g["status"] == "open"]
    stuck = [g for g in groups if g["phase"] == "stuck"]
    stuck.sort(key=lambda g: (
        SEVERITY_RANK.get(g["severity"], 9), -g["blast_radius"]["affected"], -g["oldest_age_minutes"],
    ))
    people = {m["person"]["id"] for g in stuck for m in g["members"]}
    # M2: only breaks have an SLA, so only breaks are past it; this number is
    # the navigation badge, the Overview's "needs action" and the Breaks tab's
    # "past the SLA" section, on every page.
    return {
        "stuck": len(stuck),
        "breaks_open": sum(g["issue"] == "break" for g in groups),
        "risks_open": sum(g["issue"] == "risk" for g in groups),
        "transient": sum(g["phase"] == "transient" for g in groups),
        "people": len(people),
        "critical": sum(g["severity"] == "critical" for g in stuck),
        "top": [
            {
                "id": g["id"],
                "title": g["title"],
                "root": {"kind": g["root"]["kind"], "name": g["root"]["name"]},
                "app": g["app"],
                "group": g["group"],
                "severity": g["severity"],
                "blast_radius": g["blast_radius"],
                "oldest_age_minutes": g["oldest_age_minutes"],
                "sla_minutes": g["sla_minutes"],
                "assignees": g["assignees"],
            }
            for g in stuck[:top]
        ],
    }
