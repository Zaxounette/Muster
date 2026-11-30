"""Coverage gaps: steps the customer's plan (SKU) or opt-in credentials hide.

A connector marks such a step with ``Stage.gap`` naming what would unlock it,
for example IdP group membership that an app shows only on a higher plan. The
core records these apart from findings:

- a gap is never a finding, never has a severity and never alerts;
- a real failure on another step of the same chain is still a finding;
- the grant result stays honest: a grant that cannot be proven is unverifiable.

Gaps are grouped for display by (app, step, requirement): "IdP groups in <app>
need <plan> · 3 grants".
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .evaluate import GrantResult
from .models import CoverageGap
from .security import Principal, require_permission
from .timeutil import iso_z as _iso

router = APIRouter(prefix="/api/v1", tags=["coverage"])


def gap_id(grant_id: str, hop_kind: str) -> str:
    return "gap-" + hashlib.sha256(f"{grant_id}|{hop_kind}".encode()).hexdigest()[:24]


class GapRecorder:
    """Per-pass recorder, the same shape as findings: upsert seen, close unseen."""

    def __init__(self, session: Session, tenant: str, now: datetime) -> None:
        self.session = session
        self.tenant = tenant
        self.now = now
        self.existing = {
            g.id: g for g in session.scalars(select(CoverageGap).where(CoverageGap.tenant == tenant))
        }
        self.seen: set[str] = set()

    def observe(self, result: GrantResult) -> None:
        for hop in result.hops:
            if hop.gap is None:
                continue
            gid = gap_id(result.id, hop.kind)
            self.seen.add(gid)
            gap = self.existing.get(gid)
            if gap is None:
                gap = CoverageGap(id=gid, tenant=self.tenant, first_seen=self.now)
                self.session.add(gap)
                self.existing[gid] = gap
            elif gap.status == "closed":
                gap.first_seen = self.now  # it came back: a new stretch
            gap.grant_id = result.id
            gap.person_id = result.person_id
            gap.person_name = result.person_name
            gap.baseline_id = result.baseline_id
            gap.app = result.app
            gap.group_name = result.group
            gap.hop_kind = hop.kind
            gap.hop_name = hop.name
            gap.requirement = hop.gap
            gap.detail = hop.detail
            gap.status = "open"
            gap.last_seen = self.now

    def close_missing(self, evaluated_grant_ids: set[str]) -> None:
        for gid, gap in self.existing.items():
            if gap.status == "open" and gap.grant_id in evaluated_grant_ids and gid not in self.seen:
                gap.status = "closed"
                gap.last_seen = self.now




def gap_dict(gap: CoverageGap) -> dict[str, Any]:
    return {
        "id": gap.id,
        "grant_id": gap.grant_id,
        "person": {"id": gap.person_id, "name": gap.person_name},
        "baseline_id": gap.baseline_id,
        "app": gap.app,
        "group": gap.group_name,
        "hop": {"kind": gap.hop_kind, "name": gap.hop_name},
        "requirement": gap.requirement,
        "detail": gap.detail,
        "status": gap.status,
        "first_seen": _iso(gap.first_seen),
        "last_seen": _iso(gap.last_seen),
    }


def open_gaps(session: Session, grant_ids: list[str] | None = None) -> list[CoverageGap]:
    stmt = select(CoverageGap).where(
        CoverageGap.tenant == settings.tenant, CoverageGap.status == "open"
    )
    if grant_ids is not None:
        if not grant_ids:
            return []
        stmt = stmt.where(CoverageGap.grant_id.in_(grant_ids))
    return list(session.scalars(stmt.order_by(CoverageGap.app, CoverageGap.person_name)))


def grouped(gaps: list[CoverageGap]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for gap in gaps:
        key = (gap.app, gap.hop_kind, gap.requirement)
        entry = groups.setdefault(key, {
            "app": gap.app,
            "hop": {"kind": gap.hop_kind, "name": gap.hop_name},
            "requirement": gap.requirement,
            "detail": gap.detail,
            "groups": [],
            "grants": 0,
            "people": [],
            "first_seen": gap.first_seen,
        })
        entry["grants"] += 1
        if gap.group_name not in entry["groups"]:
            entry["groups"].append(gap.group_name)
        if {"id": gap.person_id, "name": gap.person_name} not in entry["people"]:
            entry["people"].append({"id": gap.person_id, "name": gap.person_name})
        entry["first_seen"] = min(entry["first_seen"], gap.first_seen)
    out = []
    for entry in groups.values():
        entry["first_seen"] = _iso(entry["first_seen"])
        out.append(entry)
    return sorted(out, key=lambda e: (-e["grants"], e["app"], e["hop"]["kind"]))


@router.get("/coverage-gaps")
def list_gaps(
    db: Session = Depends(get_db),
    app: str | None = None,
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    gaps = open_gaps(db)
    if app:
        gaps = [g for g in gaps if g.app == app]
    return {
        "total": len(gaps),
        "groups": grouped(gaps),
        "gaps": [gap_dict(g) for g in gaps],
    }
