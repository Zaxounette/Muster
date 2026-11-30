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

import logging
from collections import Counter
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..api import _effective_status
from ..changes import likely_cause_for
from ..config import settings
from ..models import (
    PHASE_RANK,
    Finding,
    Grant,
    HopState,
    RiskStep,
    phase_of,
    product_lifecycle,
    sla_minutes_for,
    utcnow,
)
from ..status import incident_dict
from ..subjects import Subject

router = APIRouter(prefix="/api/v1", tags=["findings"])

log = logging.getLogger(__name__)

SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
# Finding types (v0.55.0): one root cause per type, one row per affected item.
TYPED_LIFECYCLES = ("unexplained", "config")


ISSUES_PATTERN = "^(breaks|risks|all)$"


def issue_of(finding: Finding) -> str:
    """M2: a finding about an access is a break; one about a risk is a risk."""
    return "risk" if finding.risk_id else "break"


def issue_matches(issue: str, wanted: str) -> bool:
    return wanted == "all" or (wanted == "breaks" and issue == "break") or (wanted == "risks" and issue == "risk")


def group_key(finding: Finding) -> str:
    # Rows written before root-cause grouping have no group yet; they stand
    # alone until the next reconcile fills group_id.
    return finding.group_id or f"f-{finding.id}"


def _aggregate_status(statuses: list[str]) -> str:
    if "open" in statuses:
        return "open"
    if "acknowledged" in statuses:
        return "acknowledged"
    if "muted" in statuses:
        return "muted"
    return "accepted"


def _active_members(db: Session, product: str = "all") -> list[tuple[Finding, Subject]]:
    # M1: an issue is about access or about a risk; both subjects come back.
    from ..subjects import finding_rows

    return finding_rows(db, settings.tenant, Finding.status != "closed", lifecycles=product_lifecycle(product))


def _root_hop(db: Session, grant_ids: list[str], kind: str) -> HopState | RiskStep | None:
    from ..subjects import first_step

    return first_step(db, grant_ids, kind)


def _worded(group: dict[str, Any]) -> dict[str, Any]:
    """The issue as it is: texts are exact where they are written (no rewriting)."""
    return group


def _group_dict(db: Session, gid: str, members: list[tuple[Finding, Subject]], incidents: dict[str, Any]) -> dict[str, Any]:
    now = utcnow()
    members = sorted(
        members,
        key=lambda pair: (SEVERITY_RANK.get(pair[0].severity, 9), -pair[0].age_minutes, pair[1].person_name),
    )
    first, first_grant = members[0]
    root_kind = first.root_kind or first.hop_kind
    grant_ids = [g.id for _, g in members]
    root = _root_hop(db, grant_ids, root_kind)
    root_note = root.note if root else None
    if not root_note and len(grant_ids) > 1:
        for gid_item in grant_ids:
            hop = _root_hop(db, [gid_item], root_kind)
            if hop and hop.note:
                root_note = hop.note
                break
    impacted = sorted({(f.hop_kind, f.hop_name) for f, _ in members if f.hop_kind != root_kind})

    # People, not grants: one person can hold two grants for the same group
    # (GCP group path and federation path).
    typed = first_grant.lifecycle in TYPED_LIFECYCLES
    if typed:
        expected = len(members)
    else:
        from sqlalchemy import tuple_

        targets = {(g.baseline_id, g.app, g.group_name) for _, g in members}
        expected = db.scalar(
            select(func.count(func.distinct(Grant.person_id))).where(
                Grant.tenant == settings.tenant,
                tuple_(Grant.baseline_id, Grant.app, Grant.group_name).in_(targets),
            )
        ) or len(members)
    displayed_app = "idp" if root_kind in {"push", "rule", "idp_group", "idp_profile"} else first_grant.app

    statuses = [_effective_status(f, now) for f, _ in members]
    assignees = sorted({f.assignee for f, _ in members if f.assignee})
    severity = min((f.severity for f, _ in members), key=lambda s: SEVERITY_RANK.get(s, 9))
    computed = min((f.computed_severity or f.severity for f, _ in members), key=lambda s: SEVERITY_RANK.get(s, 9))
    kind = Counter(f.kind for f, _ in members).most_common(1)[0][0]
    incident = incidents.get(first_grant.app)
    # The worst phase among the people it affects, and the SLA that applies.
    phase = min((phase_of(g) for _, g in members), key=lambda p: PHASE_RANK[p])
    from ..api import get_spec

    sla = sla_minutes_for(first_grant.lifecycle, get_spec(db)) if phase != "no_sla" else None
    # M3: one title for the list, the issue page, and the Overview.
    from ..finding_types import get as finding_type
    from ..titles import issue_title

    ftype = finding_type(first.type_id) if first.type_id else None
    title, line = issue_title(
        issue=issue_of(first), kind=kind, root_kind=root_kind,
        root_name=root.name if root else first.hop_name, app=displayed_app, group=first_grant.group_name,
        short=ftype.short if ftype and ftype.kind == "type" else None,
        members=[(g.person_id, g.person_name, g.actual if typed else None) for _, g in members],
        impacted=[n for k, n in impacted] if impacted else None,
        baseline_id=first_grant.baseline_id,
    )

    return _worded({
        "id": gid,
        "title": title,
        "line": line,
        "root": {
            "kind": root_kind,
            "name": root.name if root else first.hop_name,
            "status": root.status if root else None,
            "detail": root.detail if root else None,
            "evidence": root.evidence if root else None,
            "note": root_note,
            # True when the root is upstream of what failed (e.g. a push that
            # stranded app memberships), not the failing hop itself.
            "upstream": bool(impacted),
        },
        "impacted": [{"kind": k, "name": n} for k, n in impacted],
        "app": displayed_app,
        "group": first_grant.group_name,
        "baseline_id": first_grant.baseline_id,
        "chain": first_grant.chain,
        "kind": kind,
        # M2: break (an access) or risk (a configuration or account problem).
        "issue": issue_of(first),
        # M8: the lifecycle of the access (active, mover, leaver); a risk's source.
        "lifecycle": first_grant.lifecycle,
        "phase": phase,
        "sla_minutes": sla,
        "severity": severity,
        "computed_severity": computed,
        "type_id": first.type_id,
        "status": _aggregate_status(statuses),
        "by_status": dict(Counter(statuses)),
        "assignees": assignees,
        "blast_radius": {"affected": len(members), "expected": expected},
        "oldest_age_minutes": max(f.age_minutes for f, _ in members),
        "first_seen": min(f.first_seen for f, _ in members),
        "last_seen": max(f.last_seen for f, _ in members),
        "vendor_incident": incident_dict(incident),
        # The change most likely behind this root cause, if one was recorded.
        "likely_cause": next((lc for _, g in members if (lc := likely_cause_for(db, g)) is not None), None),
        # S3: tickets and messages where the team handles this root cause.
        "links": _links(db, gid),
        "members": [
            {
                "finding_id": f.id,
                # M1: the subject is an access or a risk; the other id is None.
                "grant_id": f.grant_id,
                "risk_id": f.risk_id,
                "person": {"id": g.person_id, "name": g.person_name, "email": g.person_email},
                # A finding type's row: what is specific to this item (v0.55.0), or the affected group/resource.
                "detail": g.actual if typed else (
                    f"{g.app} · {g.group_name}" if g.app != displayed_app and g.group_name else (g.group_name or None)
                ),
                "hop": {"kind": f.hop_kind, "name": f.hop_name},
                "kind": f.kind,
                "severity": f.severity,
                "status": status,
                "age_minutes": f.age_minutes,
                "assignee": f.assignee,
                "note": f.note,
                "muted_until": f.muted_until,
            }
            for (f, g), status in zip(members, [_effective_status(f, now) for f, _ in members], strict=True)
        ],
    })


def _grouped(db: Session, product: str = "all") -> dict[str, list[tuple[Finding, Subject]]]:
    groups: dict[str, list[tuple[Finding, Subject]]] = {}
    for finding, grant in _active_members(db, product):
        groups.setdefault(group_key(finding), []).append((finding, grant))
    return groups


def _links(db: Session, gid: str) -> list[dict[str, Any]]:
    from ..remediation import links_by_group

    return links_by_group(db, {gid}).get(gid, [])
