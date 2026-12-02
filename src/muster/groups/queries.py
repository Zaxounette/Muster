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

from collections import Counter
from typing import Any

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (
    PHASE_RANK,
    PRODUCT_PATTERN,
    DirectoryAccount,
    Finding,
    Grant,
)
from ..security import Principal, require_permission
from ..status import incident_context
from ..subjects import Subject
from ..wording import the_idp
from .grouping import (
    ISSUES_PATTERN,
    SEVERITY_RANK,
    _build_group_context,
    _group_dict,
    _grouped,
    issue_matches,
    log,
    router,
)


@router.get("/finding-groups")
def list_groups(
    db: Session = Depends(get_db),
    status: str = "open",
    severity: str | None = None,
    app: str | None = None,
    product: str = Query("baseline", pattern=PRODUCT_PATTERN),
    person: str | None = None,
    issues: str = Query("all", pattern=ISSUES_PATTERN),
    lifecycle: str = Query("all", pattern="^(active|mover|all)$"),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    del principal
    incidents = incident_context(db)
    grouped = _grouped(db, product)
    if person:
        # Root causes that include the person; the blast radius stays whole.
        grouped = {gid: m for gid, m in grouped.items() if any(g.person_id == person for _, g in m)}
    ctx = _build_group_context(db, grouped)
    groups = [_group_dict(db, gid, members, incidents, ctx=ctx) for gid, members in grouped.items()]
    if status != "all":
        groups = [g for g in groups if g["status"] == status]
    # M8: open breaks for each lifecycle (the lifecycle filter's counts); a
    # lifecycle filter narrows breaks only (risks have no lifecycle).
    lifecycles = {c: sum(1 for g in groups if g["issue"] == "break" and g["lifecycle"] == c)
                  for c in ("active", "mover", "leaver")}
    if lifecycle != "all":
        groups = [g for g in groups if g["issue"] == "risk" or g["lifecycle"] == lifecycle]
    # M2: the count of each tab, then the tab's own list.
    tabs = {"breaks": sum(g["issue"] == "break" for g in groups), "risks": sum(g["issue"] == "risk" for g in groups)}
    groups = [g for g in groups if issue_matches(g["issue"], issues)]
    # Filter counts (design critique, Next 11), before severity and app.
    counts = {
        "severity": dict(Counter(g["severity"] for g in groups)),
        "app": dict(Counter(g["app"] for g in groups)),
    }
    if severity:
        groups = [g for g in groups if g["severity"] == severity]
    if app:
        groups = [g for g in groups if g["app"] == app]
    groups.sort(key=lambda g: (
        PHASE_RANK.get(g["phase"], 9),
        SEVERITY_RANK.get(g["severity"], 9),
        -g["blast_radius"]["affected"],
        -g["oldest_age_minutes"],
    ))
    return {
        "total": len(groups),
        "findings": sum(g["blast_radius"]["affected"] for g in groups),
        "groups": groups,
        "counts": counts,
        "issues": tabs,
        "lifecycles": lifecycles,
    }


def _group_or_404(db: Session, gid: str) -> list[tuple[Finding, Subject]]:
    members = _grouped(db).get(gid)
    if not members:
        raise HTTPException(status_code=404, detail="root-cause group not found")
    return members


LAST_STEP = "Select Retest now, or wait for the next sync. The page updates when the access arrives."


def _type_words(group: dict[str, Any]) -> dict[str, Any] | None:
    """The finding type's own words, exactly as on its page (v0.60.0)."""
    from ..finding_types import get as finding_type

    ftype = finding_type(group.get("type_id") or "") or finding_type(group.get("kind") or "")
    if ftype is None:
        return None
    return {"id": ftype.id, "title": ftype.title, "description": ftype.description, "fix": list(ftype.fix),
            "severity": ftype.severity}


def remedy_for(db: Session, group: dict[str, Any]) -> dict[str, Any] | None:
    """Fix steps and a console link from the plugin that knows the root step.

    The core knows no vendors: it asks each selected plugin and takes the
    first answer. The core adds only the last step.
    """
    from ..connector_store import effective_settings
    from ..connectors.plugin import RemedyContext, discover_plugins, selected_ids

    if group.get("kind") in ("unexplained_member", "directory_config"):
        # The type's fix steps are on the type card; nothing is specific here.
        return None

    current = effective_settings(db)
    plugins = discover_plugins()
    context = RemedyContext(
        hop_kind=group["root"]["kind"], app=group["app"], group=group["group"],
        baseline_id=group["baseline_id"], detail=group["root"]["detail"], note=group["root"]["note"],
        evidence=group["root"]["evidence"], settings=current,
        kind=group.get("type_id") or group.get("kind") or "",
    )
    for pid in selected_ids(current):
        spec = plugins.get(pid)
        if spec is None or spec.remedy is None:
            continue
        try:
            remedy = spec.remedy(context)
        except Exception:
            log.exception("plugin %s remedy failed", pid)
            continue
        if remedy is not None:
            url = remedy.console_url if remedy.console_url and remedy.console_url.startswith("https://") else None
            return {
                "steps": [*remedy.steps, LAST_STEP],
                "console_url": url,
                "console_label": remedy.console_label if url else None,
                "plugin": pid,
            }
    return None


def _summary(group: dict[str, Any]) -> str:
    """One paragraph about this root cause only (v0.60.0): the root step, what it
    says, and who is affected. The type's own words are shown apart."""
    root = group["root"]
    if group["kind"] in ("directory_config", "unexplained_member"):
        n = group["blast_radius"]["affected"]
        one, many = ("person", "people") if group["kind"] == "unexplained_member" else ("item", "items")
        return f"1 {one} is affected." if n == 1 else f"{n} {many} are affected."
    parts = [f"{root['name']}: {root['detail']}." if root.get("detail") else f"{root['name']} fails."]
    if root.get("upstream") and group["impacted"]:
        parts.append("This stops the " + ", ".join(h["name"] for h in group["impacted"]) + " step.")
    if root.get("note"):
        note = root["note"].rstrip(".")
        parts.append(f"{note}.")
    br = group["blast_radius"]
    n = br["affected"]
    kind = group["kind"]
    if kind == "connector_stale":
        pass  # a blind spot: no people sentence
    elif kind == "unexplained_member":
        parts.append(f"{'1 person is' if n == 1 else f'{n} people are'} affected.")
    elif kind == "directory_config":
        parts.append(f"{'1 item is' if n == 1 else f'{n} items are'} affected.")
    elif kind == "unmanaged_account":
        parts.append("1 account is" if n == 1 else f"{n} accounts are")
        parts[-1] += f" not in {the_idp()}."
    elif kind == "retained_access":
        parts.append(f"{'1 person keeps' if n == 1 else f'{n} people keep'} {group['group']} after the exit.")
    elif kind == "stale_access":
        parts.append(f"{'1 person keeps' if n == 1 else f'{n} people keep'} {group['group']} "
                     "from a baseline that no longer applies to them.")
    else:
        who = "1 person does" if n == 1 else f"{n} people do"
        parts.append(f"{who} not have {group['group']}, of the {br['expected']} that the baseline expects.")
    return " ".join(parts)


def _related(db: Session, group: dict[str, Any], incidents: dict[str, Any]) -> list[dict[str, Any]]:
    """Other open root causes for the same baseline, app and group."""
    candidates = {
        gid: members
        for gid, members in _grouped(db, "all").items()
        if gid != group["id"]
        and (members[0][1].baseline_id, members[0][1].app, members[0][1].group_name)
        == (group["baseline_id"], group["app"], group["group"])
    }
    if not candidates:
        return []
    ctx = _build_group_context(db, candidates)
    out = []
    for gid, members in candidates.items():
        other = _group_dict(db, gid, members, incidents, ctx=ctx)
        if other["status"] in ("open", "acknowledged"):
            out.append({
                "id": gid, "root": {"kind": other["root"]["kind"], "name": other["root"]["name"]},
                "phase": other["phase"], "people": [m["person"]["name"] for m in other["members"]],
            })
    return out


_STATUS_ORDER = {"failing": 0, "not_provable": 1, "passing": 2, "deactivated": 3}
_ACCESS_TITLES = {
    "active": "Baseline access",
    "mover": "Mover access removal",
    "leaver": "Leaver access removal",
}
_ACCESS_TYPE_IDS = {
    "active": "baseline_access",
    "mover": "mover_exit",
    "leaver": "leaver_exit",
}
_NOT_PROVABLE_TYPES = frozenset({"config_not_read", "admin_role_not_read", "connector_stale"})


@router.get("/tests")
def list_unified_tests(
    db: Session = Depends(get_db),
    lifecycle: str = Query("all", pattern="^(active|mover|leaver|all)$"),
    status: str | None = None,
    phase: str | None = Query(None),
    app: str | None = None,
    kind: str = Query("all", pattern="^(access|risk|all)$"),
    q: str | None = None,
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    """Unified per-app tests table combining lifecycle access tests and risk/config checks (#62)."""
    del principal
    from ..connector_store import effective_settings
    from ..connectors.plugin import app_label as plugin_app_label
    from ..connectors.plugin import discover_plugins, selected_ids
    from ..finding_types import CORE_USES, catalog, disabled_checks

    incidents = incident_context(db)
    grouped = _grouped(db, "all")
    ctx = _build_group_context(db, grouped)
    group_dicts = [_group_dict(db, gid, members, incidents, ctx=ctx) for gid, members in grouped.items()]

    eff = effective_settings(db)
    plugins = discover_plugins()
    active_plugin_ids = set(selected_ids(eff))
    active_apps: set[str] = set()
    for pid in active_plugin_ids:
        spec_p = plugins.get(pid)
        if spec_p is not None:
            active_apps.update(spec_p.apps)
            if "directory" in spec_p.provides:
                active_apps.add("idp")

    eval_by_app: dict[str, int] = dict(
        db.execute(
            select(Grant.app, func.count()).where(Grant.tenant == settings.tenant).group_by(Grant.app)
        ).all()
    )
    acct_by_app: dict[str, int] = dict(
        db.execute(
            select(DirectoryAccount.app, func.count())
            .where(DirectoryAccount.tenant == settings.tenant)
            .group_by(DirectoryAccount.app)
        ).all()
    )
    for app_id, cnt in acct_by_app.items():
        eval_by_app.setdefault(app_id, cnt)

    items: list[dict[str, Any]] = []

    for g in group_dicts:
        if g["issue"] != "break":
            continue
        is_unprovable = g["kind"] == "unverifiable" or (g.get("root") or {}).get("status") == "unk"
        row_status = "not_provable" if is_unprovable else "failing"
        t_id = str(g.get("type_id") or g["kind"])
        items.append({
            "id": g["id"],
            "type_id": t_id,
            "title": g["title"],
            "category": "access",
            "lifecycle": g["lifecycle"],
            "app": g["app"],
            "app_label": plugin_app_label(g["app"]),
            "status": row_status,
            "phase": g["phase"],
            "affected_count": g["blast_radius"]["affected"],
            "evaluated_count": max(g["blast_radius"]["expected"], g["blast_radius"]["affected"]),
            "oldest_age_minutes": g["oldest_age_minutes"],
            "sla_minutes": g["sla_minutes"],
            "can_toggle": False,
            "enabled": True,
            "detail_route": f"/rc/{g['id']}",
            "owners": sorted(g.get("assignees") or []),
            "summary": _summary(g),
            "group": g.get("group") or "",
            "_members_text": " ".join(
                f"{(m.get('person') or {}).get('name', '')} {(m.get('person') or {}).get('email', '')} {(m.get('person') or {}).get('id', '')}"
                for m in (g.get("members") or [])
            ),
        })

    grant_counts = db.execute(
        select(Grant.app, Grant.lifecycle, func.count())
        .where(Grant.tenant == settings.tenant, Grant.result == "conformant")
        .group_by(Grant.app, Grant.lifecycle)
    ).all()
    for g_app, g_lc, cnt in grant_counts:
        if cnt <= 0:
            continue
        t_id = _ACCESS_TYPE_IDS.get(g_lc, "baseline_access")
        items.append({
            "id": f"access:{g_lc}:{g_app}",
            "type_id": t_id,
            "title": _ACCESS_TITLES.get(g_lc, "Baseline access"),
            "category": "access",
            "lifecycle": g_lc,
            "app": g_app,
            "app_label": plugin_app_label(g_app),
            "status": "passing",
            "phase": "no_sla",
            "affected_count": 0,
            "evaluated_count": int(cnt),
            "oldest_age_minutes": None,
            "sla_minutes": None,
            "can_toggle": False,
            "enabled": True,
            "detail_route": f"/rc/access:{g_lc}:{g_app}",
            "owners": [],
            "summary": f"{cnt} passing in {plugin_app_label(g_app)}",
            "group": "",
        })

    off = disabled_checks(db)
    all_types = catalog()
    risk_by_type_app: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for g in group_dicts:
        if g["issue"] != "risk":
            continue
        t_id = str(g.get("type_id") or g["kind"])
        risk_by_type_app.setdefault((t_id, g["app"]), []).append(g)

    for (t_id, r_app), r_groups in sorted(risk_by_type_app.items()):
        ftype = all_types.get(t_id)
        enabled = t_id not in off
        for g in r_groups:
            if not enabled:
                row_status = "deactivated"
            elif t_id in _NOT_PROVABLE_TYPES or (g.get("root") or {}).get("status") == "unk":
                row_status = "not_provable"
            else:
                row_status = "failing"
            affected = g["blast_radius"]["affected"]
            evaluated = max(eval_by_app.get(r_app, 0), affected)
            items.append({
                "id": g["id"],
                "type_id": t_id,
                "title": ftype.title if ftype else g["title"],
                "category": "risk",
                "lifecycle": "config",
                "app": r_app,
                "app_label": plugin_app_label(r_app),
                "status": row_status,
                "phase": g["phase"],
                "affected_count": affected,
                "evaluated_count": evaluated,
                "oldest_age_minutes": g["oldest_age_minutes"],
                "sla_minutes": g["sla_minutes"],
                "can_toggle": bool(ftype and ftype.kind == "type"),
                "enabled": enabled,
                "detail_route": f"/rc/{g['id']}",
                "owners": sorted(g.get("assignees") or []),
                "summary": _summary(g),
                "group": g.get("group") or "",
            })

    for t_id, ftype in sorted(all_types.items()):
        if ftype.kind != "type":
            continue
        target_apps: list[str] = []
        if ftype.source == "core":
            if t_id in CORE_USES and (active_apps or eval_by_app):
                target_apps = ["idp" if "idp" in active_apps else "core"]
        elif ftype.source in active_plugin_ids or ftype.source in active_apps:
            spec_p = plugins.get(ftype.source)
            if spec_p and spec_p.apps:
                target_apps = sorted(spec_p.apps)
            else:
                target_apps = [ftype.source]

        enabled = t_id not in off
        for t_app in target_apps:
            if (t_id, t_app) in risk_by_type_app:
                continue
            row_status = "passing" if enabled else "deactivated"
            evaluated = eval_by_app.get(t_app, 0)
            items.append({
                "id": f"type:{t_id}:{t_app}",
                "type_id": t_id,
                "title": ftype.title,
                "category": "risk",
                "lifecycle": "config",
                "app": t_app,
                "app_label": "Core" if t_app == "core" else plugin_app_label(t_app),
                "status": row_status,
                "phase": "no_sla",
                "affected_count": 0,
                "evaluated_count": evaluated,
                "oldest_age_minutes": None,
                "sla_minutes": None,
                "can_toggle": True,
                "enabled": enabled,
                "detail_route": f"/rc/type:{t_id}:{t_app}",
                "owners": [],
                "summary": "Deactivated" if not enabled else (f"{evaluated} passing" if evaluated else "Passing"),
                "group": "",
            })

    if lifecycle != "all":
        items = [it for it in items if it["lifecycle"] == lifecycle or it["category"] == "risk"]
    if kind != "all":
        items = [it for it in items if it["category"] == kind]
    if app:
        wanted_apps = {a.strip().lower() for a in app.split(",") if a.strip()}
        if wanted_apps and "all" not in wanted_apps:
            items = [it for it in items if it["app"].lower() in wanted_apps]
    if q and q.strip():
        needle = q.strip().lower()
        items = [
            it for it in items
            if needle in it["title"].lower()
            or needle in it["app"].lower()
            or needle in it["app_label"].lower()
            or needle in it["type_id"].lower()
            or needle in it["summary"].lower()
            or needle in it.get("group", "").lower()
            or needle in it.get("_members_text", "").lower()
        ]

    summary = {
        "total": len(items),
        "failing": sum(1 for it in items if it["status"] == "failing"),
        "stuck": sum(1 for it in items if it["status"] == "failing" and it["phase"] == "stuck"),
        "transient": sum(1 for it in items if it["status"] == "failing" and it["phase"] == "transient"),
        "passing": sum(1 for it in items if it["status"] == "passing"),
        "deactivated": sum(1 for it in items if it["status"] == "deactivated"),
        "not_provable": sum(1 for it in items if it["status"] == "not_provable"),
    }

    if status is None:
        wanted_statuses = {"failing", "passing", "not_provable"}
    else:
        wanted_statuses = {s.strip().lower() for s in status.split(",") if s.strip()}
    if wanted_statuses and "all" not in wanted_statuses:
        items = [it for it in items if it["status"] in wanted_statuses]
    if phase:
        wanted_phases = {p.strip().lower() for p in phase.split(",") if p.strip()}
        if wanted_phases and "all" not in wanted_phases:
            items = [it for it in items if it["phase"] in wanted_phases]

    items.sort(
        key=lambda it: (
            _STATUS_ORDER.get(it["status"], 9),
            PHASE_RANK.get(it["phase"], 9) if it["status"] == "failing" else 9,
            -(it["oldest_age_minutes"] or 0),
            -it["affected_count"],
            it["title"].lower(),
            it["app"].lower(),
        )
    )
    for it in items:
        it.pop("group", None)
        it.pop("_members_text", None)

    return {"items": items, "summary": summary}


def _synthetic_access_group(db: Session, gid: str) -> dict[str, Any] | None:
    parts = gid.split(":", 2)
    if len(parts) != 3:
        return None
    _, lc, g_app = parts
    if lc not in _ACCESS_TITLES or not g_app:
        return None
    from ..connectors.plugin import app_label as plugin_app_label
    from .detail import logic_for, passing_members_for, sla_history_for

    app_lbl = plugin_app_label(g_app)
    title = _ACCESS_TITLES[lc]
    t_id = _ACCESS_TYPE_IDS[lc]
    group: dict[str, Any] = {
        "id": gid,
        "title": title,
        "line": f"All evaluated {app_lbl} grants match the baseline.",
        "root": {
            "kind": "baseline",
            "name": title,
            "status": "ok",
            "detail": None,
            "evidence": None,
            "note": None,
            "upstream": False,
        },
        "impacted": [],
        "app": g_app,
        "app_label": app_lbl,
        "group": "",
        "baseline_id": "",
        "chain": [],
        "kind": t_id,
        "issue": "break",
        "lifecycle": lc,
        "phase": "no_sla",
        "sla_minutes": None,
        "severity": "low",
        "computed_severity": "low",
        "type_id": t_id,
        "status": "passing",
        "by_status": {},
        "assignees": [],
        "oldest_age_minutes": None,
        "first_seen": None,
        "last_seen": None,
        "vendor_incident": None,
        "likely_cause": None,
        "links": [],
        "members": [],
        "related": [],
        "can_toggle": False,
        "enabled": True,
        "remedy": None,
        "finding_type": None,
    }
    passing = passing_members_for(db, group)
    group["passing_members"] = passing
    group["passing_count"] = len(passing)
    group["blast_radius"] = {"affected": 0, "expected": len(passing)}
    group["summary"] = (
        f"{len(passing)} passing in {app_lbl}."
        if passing
        else f"No failing grants in {app_lbl}."
    )
    group["what_happened"] = [f"All evaluated {lc} access checks in {app_lbl} are passing."]
    group["fix"] = []
    group["logic"] = logic_for(db, group)
    group["sla_history"] = sla_history_for(db, group)
    return group


def _synthetic_type_group(db: Session, gid: str) -> dict[str, Any] | None:
    parts = gid.split(":", 2)
    if len(parts) != 3:
        return None
    _, t_id, t_app = parts
    if not t_id or not t_app:
        return None
    from ..connectors.plugin import app_label as plugin_app_label
    from ..finding_types import disabled_checks
    from ..finding_types import get as finding_type
    from .detail import logic_for, sla_history_for

    ftype = finding_type(t_id)
    if ftype is None:
        return None
    enabled = t_id not in disabled_checks(db)
    app_lbl = "Core" if t_app == "core" else plugin_app_label(t_app)
    status = "passing" if enabled else "deactivated"
    group: dict[str, Any] = {
        "id": gid,
        "title": ftype.title,
        "line": ftype.description,
        "root": {
            "kind": t_id,
            "name": ftype.title,
            "status": "ok" if enabled else "deactivated",
            "detail": None,
            "evidence": None,
            "note": None,
            "upstream": False,
        },
        "impacted": [],
        "app": t_app,
        "app_label": app_lbl,
        "group": "",
        "baseline_id": "",
        "chain": [],
        "kind": "directory_config",
        "issue": "risk",
        "lifecycle": "config",
        "phase": "no_sla",
        "sla_minutes": None,
        "severity": ftype.severity,
        "computed_severity": ftype.severity,
        "type_id": t_id,
        "status": status,
        "by_status": {},
        "assignees": [],
        "blast_radius": {"affected": 0, "expected": 0},
        "oldest_age_minutes": None,
        "first_seen": None,
        "last_seen": None,
        "vendor_incident": None,
        "likely_cause": None,
        "links": [],
        "members": [],
        "related": [],
        "can_toggle": bool(ftype.kind == "type"),
        "enabled": enabled,
        "remedy": None,
        "passing_members": [],
        "passing_count": 0,
    }
    group["finding_type"] = _type_words(group)
    group["summary"] = (
        f"{ftype.title} is deactivated."
        if not enabled
        else f"{ftype.title} has no open findings in {app_lbl}."
    )
    group["what_happened"] = (
        [ftype.description]
        if ftype.description
        else [f"{ftype.title} is {'passing' if enabled else 'deactivated'}."]
    )
    group["fix"] = list(ftype.fix)
    group["logic"] = logic_for(db, group)
    group["sla_history"] = sla_history_for(db, group)
    return group


@router.get("/finding-groups/{gid}")
def get_group(
    gid: str,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    if gid.startswith("access:"):
        synthetic = _synthetic_access_group(db, gid)
        if synthetic is None:
            raise HTTPException(status_code=404, detail="root-cause group not found")
        return synthetic
    if gid.startswith("type:"):
        synthetic = _synthetic_type_group(db, gid)
        if synthetic is None:
            raise HTTPException(status_code=404, detail="root-cause group not found")
        return synthetic

    incidents = incident_context(db)
    group = _group_dict(db, gid, _group_or_404(db, gid), incidents)
    from ..connectors.plugin import app_label as plugin_app_label
    from ..finding_types import disabled_checks
    from ..finding_types import get as finding_type
    from ..titles import one_fix, what_happened
    from .detail import logic_for, passing_members_for, sla_history_for

    group["app_label"] = "Core" if group["app"] == "core" else plugin_app_label(group["app"])
    if group.get("issue") == "risk":
        t_id = str(group.get("type_id") or group["kind"])
        ftype_obj = finding_type(t_id)
        group["can_toggle"] = bool(ftype_obj and ftype_obj.kind == "type")
        group["enabled"] = t_id not in disabled_checks(db)
    else:
        group["can_toggle"] = False
        group["enabled"] = True

    sla_min = group.get("sla_minutes")
    for m in group.get("members") or []:
        age_min = m.get("age_minutes")
        m["sla_met"] = (age_min < sla_min) if (sla_min is not None and age_min is not None) else None

    # The root cause page (design critique, Next 10).
    group["summary"] = _summary(group)
    group["remedy"] = remedy_for(db, group)
    group["finding_type"] = _type_words(group)
    # M4: "What happened" (3 sentences at most) and one fix list (5 steps at most).
    ftype = group["finding_type"]
    group["what_happened"] = what_happened(group, ftype["title"] if ftype else None)
    group["fix"] = one_fix(group["remedy"], ftype["fix"] if ftype else None, LAST_STEP)
    group["related"] = _related(db, group, incidents)
    passing = passing_members_for(db, group)
    group["passing_members"] = passing
    group["passing_count"] = len(passing)
    group["logic"] = logic_for(db, group)
    group["sla_history"] = sla_history_for(db, group)
    return group


@router.get("/tests/{test_id}")
def get_unified_test_detail(
    test_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    return get_group(gid=test_id, db=db, _=principal)


