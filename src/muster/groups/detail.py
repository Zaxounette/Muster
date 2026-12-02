"""Real database-backed detail queries for root-cause / test detail pages (#63)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Finding, Grant, GrantPeriod, ReconcileRun


def passing_members_for(db: Session, group: dict[str, Any]) -> list[dict[str, Any]]:
    """Return conformant Grant rows matching an access root-cause group."""
    if group.get("issue") != "break":
        return []
    stmt = select(Grant).where(
        Grant.tenant == settings.tenant,
        Grant.result == "conformant",
        Grant.app == group["app"],
    )
    if group.get("group"):
        stmt = stmt.where(Grant.group_name == group["group"])
    if group.get("lifecycle") in ("active", "mover", "leaver"):
        stmt = stmt.where(Grant.lifecycle == group["lifecycle"])
    rows = db.scalars(stmt.order_by(Grant.person_name, Grant.baseline_id)).all()
    return [
        {
            "grant_id": g.id,
            "person": {"id": g.person_id, "name": g.person_name, "email": g.person_email},
            "baseline_id": g.baseline_id,
            "group": g.group_name,
            "app": g.app,
            "verification": g.verification,
            "result": g.result,
        }
        for g in rows
    ]


def logic_for(db: Session, group: dict[str, Any]) -> dict[str, Any]:
    """Return real baseline CEL rules (access) or catalog check metadata (risk)."""
    if group.get("issue") == "break":
        from ..api import get_spec

        spec = get_spec(db)
        target_app = group.get("app") or ""
        target_group = group.get("group") or ""
        matched: list[dict[str, Any]] = []
        for b in spec.baselines:
            matching_grants = [
                {
                    "app": t.app,
                    "group": t.group,
                    "role": t.role,
                    "binding": t.binding,
                    "scope": t.scope,
                }
                for t in b.grants
                if t.app == target_app and (not target_group or t.group == target_group)
            ]
            if matching_grants:
                matched.append({"id": b.id, "when": b.when, "grants": matching_grants})
        if not matched and group.get("baseline_id"):
            for b in spec.baselines:
                if b.id == group["baseline_id"]:
                    matched.append({
                        "id": b.id,
                        "when": b.when,
                        "grants": [
                            {
                                "app": t.app,
                                "group": t.group,
                                "role": t.role,
                                "binding": t.binding,
                                "scope": t.scope,
                            }
                            for t in b.grants
                        ],
                    })
        scope_desc = f"{target_app} ({target_group})" if target_group else target_app
        return {
            "kind": "access",
            "summary": f"Evaluates {len(matched)} baseline rule(s) targeting {scope_desc}.",
            "baselines": matched,
        }

    from ..finding_types import get as finding_type

    type_id = str(group.get("type_id") or group.get("kind") or "")
    ftype = finding_type(type_id)
    return {
        "kind": "risk",
        "summary": ftype.description if ftype else str(group.get("summary") or ""),
        "baselines": [],
        "check": {
            "type_id": ftype.id if ftype else type_id,
            "title": ftype.title if ftype else str(group.get("title") or ""),
            "source": ftype.source if ftype else str(group.get("app") or ""),
            "description": ftype.description if ftype else "",
            "fix": ftype.note if ftype else "",
        },
    }


def sla_history_for(
    db: Session,
    group: dict[str, Any],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Return 30-day UTC SLA compliance history without duration timings (Principle 16)."""
    end_day = today or datetime.now(UTC).date()
    dates = [end_day - timedelta(days=offset) for offset in range(29, -1, -1)]
    window_start = datetime.combine(dates[0], time.min)
    window_end = datetime.combine(end_day, time.max)

    run_starts = db.scalars(
        select(ReconcileRun.started_at).where(
            ReconcileRun.started_at >= window_start,
            ReconcileRun.started_at <= window_end,
        )
    ).all()
    monitored_dates = {dt.date() for dt in run_starts}
    missed_dates: set[date] = set()

    if group.get("issue") == "break":
        grant_stmt = select(Grant.id).where(
            Grant.tenant == settings.tenant,
            Grant.app == group["app"],
        )
        if group.get("group"):
            grant_stmt = grant_stmt.where(Grant.group_name == group["group"])
        if group.get("lifecycle") in ("active", "mover", "leaver"):
            grant_stmt = grant_stmt.where(Grant.lifecycle == group["lifecycle"])
        grant_ids = set(db.scalars(grant_stmt).all())
        for m in group.get("members") or []:
            if m.get("grant_id"):
                grant_ids.add(str(m["grant_id"]))

        if grant_ids:
            periods = db.scalars(
                select(GrantPeriod).where(
                    GrantPeriod.tenant == settings.tenant,
                    GrantPeriod.grant_id.in_(sorted(grant_ids)),
                    GrantPeriod.phase == "stuck",
                    GrantPeriod.first_seen_at <= window_end,
                    or_(GrantPeriod.ended_at.is_(None), GrantPeriod.ended_at >= window_start),
                )
            ).all()
            for p in periods:
                p_start = p.first_seen_at.date()
                p_end = p.ended_at.date() if p.ended_at else end_day
                for d in dates:
                    if d in monitored_dates and p_start <= d <= p_end:
                        missed_dates.add(d)

    finding_ids = [str(m["finding_id"]) for m in (group.get("members") or []) if m.get("finding_id")]
    if finding_ids and group.get("phase") == "stuck":
        findings = db.scalars(
            select(Finding).where(Finding.id.in_(finding_ids))
        ).all()
        for f in findings:
            f_start = f.first_seen.date()
            f_end = f.closed_at.date() if f.closed_at else end_day
            for d in dates:
                if d in monitored_dates and f_start <= d <= f_end:
                    missed_dates.add(d)

    days = [
        {
            "date": d.isoformat(),
            "status": (
                "unmonitored"
                if d not in monitored_dates
                else "missed"
                if d in missed_dates
                else "met"
            ),
        }
        for d in dates
    ]
    return {
        "days": days,
        "summary": {
            "monitored_days": sum(1 for item in days if item["status"] != "unmonitored"),
            "met_days": sum(1 for item in days if item["status"] == "met"),
            "missed_days": sum(1 for item in days if item["status"] == "missed"),
            "unmonitored_days": sum(1 for item in days if item["status"] == "unmonitored"),
        },
    }
