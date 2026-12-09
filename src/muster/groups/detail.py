"""Real database-backed detail queries for test detail pages (baseline & lifecycle agnostic)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import (
    ACCESS_LIFECYCLES,
    Finding,
    Grant,
    GrantPeriod,
    ReconcileRun,
    TestRunEvidence,
    sla_floor_for,
    sla_minutes_for,
)
from ..spec import Spec
from ..timeutil import iso_z, parse_instant


def _access_scenario(group: dict[str, Any]) -> str:
    gid = str(group.get("id") or "")
    if gid.startswith("access:leaver:") or group.get("lifecycle") == "leaver":
        return "leaver"
    if gid.startswith("access:active:") or group.get("lifecycle") == "active":
        return "active"
    return "all"


def passing_members_for(db: Session, group: dict[str, Any]) -> list[dict[str, Any]]:
    """Return conformant Grant rows for the test's app and scenario (active vs leaver)."""
    if group.get("issue") != "break":
        return []
    from ..api import get_spec
    from .grouping import resource_link_for

    spec = get_spec(db)
    scen = _access_scenario(group)
    lc_filter: tuple[str, ...] = (
        ("leaver",)
        if scen == "leaver"
        else ("active", "mover")
        if scen == "active"
        else ACCESS_LIFECYCLES
    )
    stmt = select(Grant).where(
        Grant.tenant == settings.tenant,
        Grant.result == "conformant",
        Grant.lifecycle.in_(lc_filter),
    )
    if group.get("app") and group["app"] != "idp":
        stmt = stmt.where(Grant.app == group["app"])
    rows = db.scalars(stmt.order_by(Grant.person_name, Grant.lifecycle, Grant.baseline_id)).all()
    root_step = str((group.get("root") or {}).get("kind") or "")
    out: list[dict[str, Any]] = []
    for g in rows:
        res_label, res_url, res_type = resource_link_for(
            spec,
            app=g.app,
            baseline_id=g.baseline_id or "",
            group_name=g.group_name or "",
            hop_kind=root_step if root_step != "baseline" else "",
            fallback_resource=g.group_name,
        )
        out.append({
            "grant_id": g.id,
            "person": {"id": g.person_id, "name": g.person_name, "email": g.person_email},
            "lifecycle": g.lifecycle,
            "baseline_id": "" if g.baseline_id == "no-baseline" else g.baseline_id,
            "group": g.group_name,
            "resource": res_label,
            "resource_url": res_url,
            "resource_type": res_type,
            "app": g.app,
            "verification": g.verification,
            "result": g.result,
        })
    return out


def logic_for(db: Session, group: dict[str, Any]) -> dict[str, Any]:
    """Return all baseline rules for the app (access) or catalog check metadata (risk), plus SLA floors."""
    from ..api import get_spec

    spec = get_spec(db)
    target_app = str(group.get("app") or "")
    root_step = str((group.get("root") or {}).get("kind") or "")
    type_id = str(group.get("type_id") or group.get("kind") or "")
    floor_min = sla_floor_for(app=target_app, step=root_step, type_id=type_id)

    if group.get("issue") == "break":
        from ..connectors.plugin import app_label as plugin_app_label
        from ..connectors.plugin import idp_label

        app_name = idp_label() if target_app == "idp" else plugin_app_label(target_app)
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
                if target_app == "idp" or t.app == target_app
            ]
            if matching_grants:
                matched.append({"id": b.id, "when": b.when, "grants": matching_grants})
        rule_word = "1 baseline rule" if len(matched) == 1 else f"{len(matched)} baseline rules"
        scen = _access_scenario(group)
        eff_scen = "leaver" if scen == "leaver" else "active"
        grace_policy_key = (
            "leaver"
            if eff_scen == "leaver"
            else (target_app.lower() if target_app and target_app not in ("idp", "core") else "active")
        )
        eff_minutes = sla_minutes_for(eff_scen, spec, app=target_app, step=root_step, type_id=type_id)
        if scen == "leaver":
            logic_summary = f"Evaluates {rule_word} for departed users in {app_name}."
        elif scen == "active":
            logic_summary = f"Evaluates {rule_word} for active users in {app_name}."
        else:
            logic_summary = f"Evaluates {rule_word} across all user lifecycles for {app_name}."
        return {
            "kind": "access",
            "summary": logic_summary,
            "baselines": matched,
            "sla_policy": {
                "zero_sla": False,
                "scenario": eff_scen,
                "grace_policy_key": grace_policy_key,
                "effective_minutes": eff_minutes,
                "floor_minutes": floor_min,
                "active_minutes": sla_minutes_for("active", spec, app=target_app, step=root_step, type_id=type_id),
                "leaver_minutes": sla_minutes_for("leaver", spec, app=target_app, step=root_step, type_id=type_id),
            },
        }

    from ..connectors.plugin import discover_plugins
    from ..finding_types import CORE_USES, used_by
    from ..finding_types import get as finding_type

    ftype = finding_type(type_id)
    plugins = discover_plugins()
    defined_in = "core"
    reported_by: list[str] = []
    if ftype is not None:
        if ftype.source != "core":
            spec_p = plugins.get(ftype.source)
            defined_in = (spec_p.label or ftype.source) if spec_p is not None else ftype.source
        core_list = ["Muster"] if ftype.id in CORE_USES or ftype.kind == "access_kind" else []
        reported_by = core_list + used_by(ftype.id, plugins)
    return {
        "kind": "risk",
        "summary": ftype.description if ftype else str(group.get("summary") or ""),
        "baselines": [],
        "sla_policy": {
            "zero_sla": True,
            "scenario": "risk",
            "grace_policy_key": None,
            "effective_minutes": 0,
            "floor_minutes": 0,
            "active_minutes": 0,
            "leaver_minutes": 0,
        },
        "check": {
            "type_id": ftype.id if ftype else type_id,
            "title": ftype.title if ftype else str(group.get("title") or ""),
            "source": ftype.source if ftype else target_app,
            "defined_in": defined_in,
            "reported_by": reported_by,
            "step": ftype.step if ftype else None,
            "updated": ftype.updated if ftype else "",
            "description": ftype.description if ftype else "",
            "fix": list(ftype.fix) if ftype else [],
        },
    }


def _current_evidence_payload(db: Session, group: dict[str, Any]) -> tuple[str, int, int, int, str, dict[str, Any]]:
    """Build (status, evaluated, failing, pending, summary, payload_dict) for a test group."""
    all_members = list(group.get("members") or [])
    user_members = [
        m for m in all_members
        if not str((m.get("person") or {}).get("id", "")).startswith(("config:", "connector:"))
    ]
    scope_members = [
        m for m in all_members
        if str((m.get("person") or {}).get("id", "")).startswith(("config:", "connector:"))
    ]
    passing = passing_members_for(db, group)
    active_members = user_members if user_members else scope_members
    pending_count = sum(1 for m in active_members if m.get("pending"))
    failing_count = max(0, len(active_members) - pending_count)
    evaluated_count = len(active_members) + len(passing)
    if group.get("status") == "deactivated":
        status = "deactivated"
    elif group.get("kind") == "unverifiable" or (group.get("root") or {}).get("status") == "unk":
        status = "not_provable"
    elif failing_count > 0 or (group.get("issue") == "risk" and len(group.get("members") or []) > 0):
        status = "failing"
    elif pending_count > 0 or group.get("phase") == "transient":
        status = "pending"
    else:
        status = "passing"

    observations = list(group.get("observed_steps") or [])
    if not observations and (group.get("root") or {}).get("detail"):
        root = group["root"]
        observations = [{
            "resource": group.get("group") or root.get("name") or "",
            "baseline_id": group.get("baseline_id") or "",
            "step_name": root.get("name") or "",
            "detail": root.get("detail") or "",
            "evidence": root.get("evidence") or "",
            "note": root.get("note"),
            "raw": root.get("raw"),
        }]

    audit_events = list(group.get("likely_causes") or ([] if not group.get("likely_cause") else [group["likely_cause"]]))
    if status == "failing":
        obs_count = max(failing_count, len(group.get("members") or []))
        summary = f"{obs_count} past SLA of {max(evaluated_count, obs_count)} evaluated"
    elif status == "pending":
        summary = f"{pending_count} within SLA of {evaluated_count} evaluated"
    elif status == "passing":
        summary = f"All {evaluated_count} evaluated items conformant" if evaluated_count else "Passing"
    else:
        summary = str(group.get("summary") or status)

    payload = {
        "observations": observations,
        "audit_events": audit_events,
    }
    return status, evaluated_count, failing_count, pending_count, summary, payload


def record_run_evidence_snapshots(
    db: Session,
    spec: Spec,
    run_id: str,
    scope: str,
    ran_at: datetime | None = None,
    observed_at_by_app: Mapping[str, datetime] | None = None,
) -> None:
    """Persist 1-row-per-run evidence snapshots at the end of a reconcile pass."""
    from ..status import incident_context
    from .grouping import _build_group_context, _group_dict, _grouped

    ts = ran_at or datetime.now(UTC).replace(tzinfo=None)
    incidents = incident_context(db)
    grouped = _grouped(db, "all")
    ctx = _build_group_context(db, grouped)
    seen_access_app_scenarios: set[tuple[str, str]] = set()
    for gid, members in grouped.items():
        g = _group_dict(db, gid, members, incidents, ctx=ctx)
        if g.get("issue") == "break":
            g_scen = "leaver" if g.get("lifecycle") == "leaver" else "active"
            seen_access_app_scenarios.add((g["app"], g_scen))
        status, evaluated, failing, pending, summary, payload = _current_evidence_payload(db, g)
        app_obs = observed_at_by_app.get(g["app"], ts) if observed_at_by_app is not None else ts
        db.add(
            TestRunEvidence(
                tenant=spec.tenant,
                run_id=run_id,
                scope=scope,
                test_key=gid,
                app=g["app"],
                ran_at=ts,
                observed_at=app_obs,
                status=status,
                evaluated_count=evaluated,
                failing_count=failing,
                pending_count=pending,
                summary=summary[:300],
                payload_json=json.dumps(payload),
            )
        )

    conformant_counts: dict[tuple[str, str], int] = {}
    for g_app, g_lc, cnt in db.execute(
        select(Grant.app, Grant.lifecycle, func.count())
        .where(Grant.tenant == spec.tenant, Grant.result == "conformant")
        .group_by(Grant.app, Grant.lifecycle)
    ).all():
        if not g_app or cnt <= 0:
            continue
        scen = "leaver" if g_lc == "leaver" else "active"
        conformant_counts[(g_app, scen)] = conformant_counts.get((g_app, scen), 0) + int(cnt)

    for (g_app, scen), cnt in sorted(conformant_counts.items()):
        if (g_app, scen) in seen_access_app_scenarios:
            continue
        app_obs = observed_at_by_app.get(g_app, ts) if observed_at_by_app is not None else ts
        detail_text = (
            f"All {cnt} evaluated leaver grants confirmed removed."
            if scen == "leaver"
            else f"All {cnt} evaluated active grants match expected baseline state."
        )
        db.add(
            TestRunEvidence(
                tenant=spec.tenant,
                run_id=run_id,
                scope=scope,
                test_key=f"access:{scen}:{g_app}",
                app=g_app,
                ran_at=ts,
                observed_at=app_obs,
                status="passing",
                evaluated_count=cnt,
                failing_count=0,
                pending_count=0,
                summary=f"All {cnt} evaluated items conformant",
                payload_json=json.dumps({
                    "observations": [{
                        "resource": g_app,
                        "baseline_id": "",
                        "step_name": "Leaver offboarding verification" if scen == "leaver" else "Baseline verification",
                        "detail": detail_text,
                        "evidence": "direct API verification read · 0 drift",
                        "note": None,
                        "raw": None,
                    }],
                    "audit_events": [],
                }),
            )
        )


def last_synced_by_app(db: Session) -> tuple[dict[str, str], str | None]:
    """Return (per_app_iso, tenant_fallback_iso) for the most recent observed sync timestamp."""
    by_app: dict[str, str] = {}
    rows = db.execute(
        select(
            TestRunEvidence.app,
            func.max(func.coalesce(TestRunEvidence.observed_at, TestRunEvidence.ran_at)),
        )
        .where(TestRunEvidence.tenant == settings.tenant)
        .group_by(TestRunEvidence.app)
    ).all()
    for app_name, ts in rows:
        if app_name and ts is not None:
            by_app[str(app_name)] = iso_z(ts)
    latest_run = db.scalars(
        select(ReconcileRun).order_by(desc(ReconcileRun.finished_at), desc(ReconcileRun.started_at)).limit(1)
    ).first()
    fallback_dt = (latest_run.finished_at or latest_run.started_at) if latest_run else None
    return by_app, (iso_z(fallback_dt) if fallback_dt is not None else None)


def evidence_runs_for(db: Session, group: dict[str, Any]) -> list[dict[str, Any]]:
    """Return chronological 1-row-per-run evidence table entries for this test."""
    test_id = str(group.get("id") or "")
    keys = [test_id]
    if test_id.startswith("access:"):
        parts = test_id.split(":", 2)
        if len(parts) == 3 and parts[1] in ("active", "all"):
            keys.append(f"access:all:{parts[2]}")

    rows = db.scalars(
        select(TestRunEvidence)
        .where(
            TestRunEvidence.tenant == settings.tenant,
            TestRunEvidence.test_key.in_(keys),
        )
        .order_by(desc(TestRunEvidence.ran_at), desc(TestRunEvidence.id))
        .limit(25)
    ).all()

    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            payload = json.loads(r.payload_json or "{}")
        except Exception:
            payload = {}
        out.append({
            "run_id": r.run_id,
            "ran_at": iso_z(r.ran_at),
            "observed_at": iso_z(r.observed_at) if r.observed_at is not None else iso_z(r.ran_at),
            "scope": r.scope,
            "status": r.status,
            "evaluated_count": r.evaluated_count,
            "failing_count": r.failing_count,
            "pending_count": r.pending_count,
            "summary": r.summary,
            "observations": payload.get("observations") or [],
            "audit_events": payload.get("audit_events") or [],
        })

    status, evaluated, failing, pending, summary, cur_payload = _current_evidence_payload(db, group)
    now_dt = datetime.now(UTC).replace(tzinfo=None)
    if not out:
        latest_run = db.scalars(select(ReconcileRun).order_by(desc(ReconcileRun.started_at)).limit(1)).first()
        out.append({
            "run_id": latest_run.id if latest_run else "run-latest",
            "ran_at": iso_z(latest_run.finished_at or latest_run.started_at) if latest_run else iso_z(now_dt),
            "scope": latest_run.scope if latest_run else "full",
            "status": status,
            "evaluated_count": evaluated,
            "failing_count": failing,
            "pending_count": pending,
            "summary": summary,
            "observations": cur_payload["observations"],
            "audit_events": cur_payload["audit_events"],
        })

    # When demo synthetic history is active, provide prior run rows showing state progression
    # (Passing -> Pending inside SLA -> Failing past SLA) so past run inspection is live.
    if getattr(settings, "synthetic_history", False) and len(out) < 4:
        anchor = group.get("first_seen")
        if isinstance(anchor, str):
            anchor = parse_instant(anchor)
        if not isinstance(anchor, datetime):
            anchor = now_dt - timedelta(hours=6)

        if status in ("failing", "pending") and group.get("issue") == "break":
            sla_win = int(group.get("sla_minutes") or 60)
            breach_dt = anchor + timedelta(minutes=sla_win + 5)
            pending_dt = anchor + timedelta(minutes=10)
            prior_pass_dt = anchor - timedelta(minutes=45)
            if breach_dt < now_dt - timedelta(minutes=5):
                out.append({
                    "run_id": "run-hist-breach",
                    "ran_at": iso_z(breach_dt),
                    "scope": "medium",
                    "status": "failing",
                    "evaluated_count": evaluated,
                    "failing_count": max(1, failing),
                    "pending_count": 0,
                    "summary": f"SLA window ({sla_win} min) exceeded; {max(1, failing)} item(s) past SLA",
                    "observations": cur_payload["observations"],
                    "audit_events": cur_payload["audit_events"],
                })
            out.append({
                "run_id": "run-hist-pending",
                "ran_at": iso_z(pending_dt),
                "scope": "fast",
                "status": "pending",
                "evaluated_count": evaluated,
                "failing_count": 0,
                "pending_count": max(1, failing + pending),
                "summary": f"Drift first observed inside {sla_win} min SLA window",
                "observations": cur_payload["observations"],
                "audit_events": cur_payload["audit_events"],
            })
            out.append({
                "run_id": "run-hist-pass",
                "ran_at": iso_z(prior_pass_dt),
                "scope": "full",
                "status": "passing",
                "evaluated_count": max(1, evaluated),
                "failing_count": 0,
                "pending_count": 0,
                "summary": f"All {max(1, evaluated)} evaluated items conformant prior to drift",
                "observations": [{
                    "resource": obs.get("resource") or group.get("app") or "",
                    "baseline_id": obs.get("baseline_id") or "",
                    "step_name": obs.get("step_name") or "Verification read",
                    "detail": "Observed state matched baseline expectation.",
                    "evidence": obs.get("evidence") or "policy read · conformant",
                    "note": None,
                    "raw": None,
                } for obs in (cur_payload["observations"][:1] or [{}])],
                "audit_events": [],
            })
        else:
            for idx, delta_h in enumerate((1, 2, 4), start=1):
                out.append({
                    "run_id": f"run-hist-{idx}",
                    "ran_at": iso_z(now_dt - timedelta(hours=delta_h)),
                    "scope": "full" if idx == 3 else "medium",
                    "status": status,
                    "evaluated_count": evaluated,
                    "failing_count": failing,
                    "pending_count": pending,
                    "summary": summary,
                    "observations": cur_payload["observations"],
                    "audit_events": cur_payload["audit_events"] if status != "passing" else [],
                })
        out.sort(key=lambda item: item["ran_at"], reverse=True)

    return out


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
        grant_stmt = select(Grant.id).where(Grant.tenant == settings.tenant)
        if group.get("app") and group["app"] != "idp":
            grant_stmt = grant_stmt.where(Grant.app == group["app"])
        scen = _access_scenario(group)
        if scen == "leaver":
            grant_stmt = grant_stmt.where(Grant.lifecycle == "leaver")
        elif scen == "active":
            grant_stmt = grant_stmt.where(Grant.lifecycle.in_(("active", "mover")))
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
    if finding_ids and (group.get("phase") == "stuck" or group.get("issue") == "risk"):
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
