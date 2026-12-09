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
from .grouping import (
    ISSUES_PATTERN,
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
    lifecycles = {
        c: sum(1 for g in groups if g["issue"] == "break" and c in (g.get("lifecycles") or [g["lifecycle"]]))
        for c in ("active", "mover", "leaver")
    }
    if lifecycle != "all":
        groups = [g for g in groups if g["issue"] == "risk" or lifecycle in (g.get("lifecycles") or [g["lifecycle"]])]
    # M2: the count of each tab, then the tab's own list.
    tabs = {"breaks": sum(g["issue"] == "break" for g in groups), "risks": sum(g["issue"] == "risk" for g in groups)}
    groups = [g for g in groups if issue_matches(g["issue"], issues)]
    # Filter counts (design critique, Next 11), before app.
    counts = {
        "app": dict(Counter(g["app"] for g in groups)),
    }
    if app:
        groups = [g for g in groups if g["app"] == app]
    groups.sort(key=lambda g: (
        PHASE_RANK.get(g["phase"], 9),
        -g["blast_radius"]["affected"],
        -g["oldest_age_minutes"],
        g["title"],
    ))
    return {
        "total": len(groups),
        "findings": sum(g["blast_radius"]["affected"] for g in groups),
        "groups": groups,
        "counts": counts,
        "issues": tabs,
        "lifecycles": lifecycles,
    }


def _resolve_group(db: Session, gid: str) -> tuple[str, list[tuple[Finding, Subject]]]:
    all_groups = _grouped(db)
    if gid in all_groups:
        return gid, all_groups[gid]
    if gid.startswith("rc-"):
        from ..service.helpers import IDP_ROOT_HOPS, legacy_group_id_candidates

        for cand_gid, members in all_groups.items():
            f0, g0 = members[0]
            root_k = f0.root_kind or f0.hop_kind
            disp_app = "idp" if root_k in IDP_ROOT_HOPS else g0.app
            no_base = "no-baseline" if g0.baseline_id == "no-baseline" else ""
            type_k = f"{g0.app}|{f0.type_id}" if f0.type_id and g0.lifecycle in ("config", "unexplained") else None
            if gid in legacy_group_id_candidates(
                settings.tenant,
                disp_app,
                root_k,
                region=getattr(g0, "region", None),
                type_key=type_k,
                no_baseline=no_base,
            ):
                return cand_gid, members
    raise HTTPException(status_code=404, detail="root-cause group not found")


def _group_or_404(db: Session, gid: str) -> list[tuple[Finding, Subject]]:
    return _resolve_group(db, gid)[1]


LAST_STEP = "Select Retest now, or wait for the next sync to verify the change."


def _type_words(group: dict[str, Any]) -> dict[str, Any] | None:
    """The finding type's own words and catalog metadata."""
    from ..connectors.plugin import discover_plugins
    from ..finding_types import CORE_USES, used_by
    from ..finding_types import get as finding_type

    ftype = finding_type(group.get("type_id") or "") or finding_type(group.get("kind") or "")
    if ftype is None:
        return None
    plugins = discover_plugins()
    defined_in = "core"
    if ftype.source != "core":
        spec_p = plugins.get(ftype.source)
        defined_in = (spec_p.label or ftype.source) if spec_p is not None else ftype.source
    core_list = ["Muster"] if ftype.id in CORE_USES or ftype.kind == "access_kind" else []
    return {
        "id": ftype.id,
        "kind": ftype.kind,
        "title": ftype.title,
        "description": ftype.description,
        "fix": list(ftype.fix),
        "step": ftype.step,
        "updated": ftype.updated,
        "defined_in": defined_in,
        "used_by": core_list + used_by(ftype.id, plugins),
    }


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


def _generic_summary(
    group: dict[str, Any],
    *,
    description: str | None = None,
    title: str | None = None,
) -> str:
    """Generic, resource-free, count-free test descriptor for /tests and detail views."""
    import re

    from ..connectors.plugin import idp_label
    from ..titles import _wrong_now

    idp_name = idp_label()

    def _clean(text: str) -> str:
        out = text.replace("{idp}", idp_name).strip()
        out = re.sub(r"\bidp\b", idp_name, out)
        return out if out.endswith(".") else f"{out}."

    if description and description.strip():
        return _clean(description)
    return _clean(_wrong_now(group, check_title=title, check_description=description))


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


_STATUS_ORDER = {"failing": 0, "pending": 1, "not_provable": 2, "passing": 3, "deactivated": 4}
_ACCESS_TITLES = {
    "all": "Baseline access",
    "active": "Baseline access",
    "mover": "Baseline access",
    "leaver": "Baseline access",
}
_ACCESS_TYPE_IDS = {
    "all": "baseline_access",
    "active": "baseline_access",
    "mover": "baseline_access",
    "leaver": "baseline_access",
}
_NOT_PROVABLE_TYPES = frozenset({"config_not_read", "admin_role_not_read", "connector_stale"})
_LEAVER_RISK_TYPES = frozenset({
    "termination_lag",
    "oauth_token_on_leaver",
    "sa_key_creator_left",
    "api_key_creator_left",
    "app_owner_left",
    "orphaned_api_token",
    "slack_guest_orphaned_sponsor",
    "gcp_deleted_iam_tombstone",
    "slack_inactive_admin_role",
    "subaddress_leaver_shadow",
    "rehire_inherited_access",
})
_ACTIVE_RISK_TYPES = frozenset({
    "missing_app_license",
    "attribute_missing",
    "unprovisioned_account",
    "workspace_ou_mismatch",
    "direct_app_assignment",
    "admin_waiver_stale_after_move",
    "dormant_active_account",
    "duplicate_people",
    "duplicate_app_accounts",
    "email_mismatch",
    "placeholder_email",
    "unexplained_member",
    "extra_app_member",
    "unused_grant",
})


@router.get("/tests")
def list_unified_tests(
    db: Session = Depends(get_db),
    lifecycle: str = Query("all", pattern="^(active|mover|movers|leaver|leavers|all)$"),
    status: str | None = None,
    phase: str | None = Query(None),
    app: str | None = None,
    kind: str = Query("all", pattern="^(access|risk|all)$"),
    q: str | None = None,
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    """Unified per-app tests table combining lifecycle access tests and risk/config checks (#62)."""
    del principal
    if lifecycle in ("mover", "movers"):
        lifecycle = "active"
    elif lifecycle == "leavers":
        lifecycle = "leaver"
    from ..connector_store import effective_settings
    from ..connectors.plugin import app_label as plugin_app_label
    from ..connectors.plugin import discover_plugins, idp_label, selected_ids
    from ..finding_types import CORE_USES, catalog, disabled_checks
    from ..test_ids import (
        format_test_id,
        parse_test_number,
        test_id_search_tokens,
        test_number_for_passing_access,
        test_number_for_type,
    )

    def _disp_label(app_id: str) -> str:
        if app_id == "core":
            return "Core"
        if app_id == "idp":
            return idp_label()
        return plugin_app_label(app_id)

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

    conformant_by_app_lc: dict[str, dict[str, int]] = {}
    for g_app, g_lc, cnt in db.execute(
        select(Grant.app, Grant.lifecycle, func.count())
        .where(Grant.tenant == settings.tenant, Grant.result == "conformant")
        .group_by(Grant.app, Grant.lifecycle)
    ).all():
        if cnt > 0:
            conformant_by_app_lc.setdefault(g_app, {})[g_lc] = int(cnt)

    items: list[dict[str, Any]] = []
    open_access_apps: set[str] = set()

    off = disabled_checks(db)
    all_types = catalog()
    for g in group_dicts:
        if g["issue"] != "break":
            continue
        open_access_apps.add(g["app"])
        is_unprovable = g["kind"] == "unverifiable" or (g.get("root") or {}).get("status") == "unk"
        row_status = (
            "not_provable"
            if is_unprovable
            else "pending"
            if g["phase"] == "transient"
            else "failing"
        )
        t_id = str(g.get("type_id") or g["kind"])
        ftype_a = all_types.get(t_id)
        app_conf_lcs = set(conformant_by_app_lc.get(g["app"], {}).keys())
        item_lcs = sorted(set(g.get("lifecycles") or []) | app_conf_lcs)
        app_pass_cnt = sum(conformant_by_app_lc.get(g["app"], {}).values())
        items.append({
            "id": g["id"],
            "test_number": g["test_number"],
            "display_id": g["display_id"],
            "type_id": t_id,
            "title": g["title"],
            "category": "access",
            "lifecycle": g["lifecycle"],
            "lifecycles": item_lcs,
            "app": g["app"],
            "app_label": _disp_label(g["app"]),
            "status": row_status,
            "phase": g["phase"],
            "affected_count": g["blast_radius"]["affected"],
            "evaluated_count": max(g["blast_radius"]["affected"] + app_pass_cnt, g["blast_radius"]["expected"]),
            "oldest_age_minutes": g["oldest_age_minutes"],
            "overdue_minutes": g.get("overdue_minutes", 0),
            "sla_minutes": g["sla_minutes"],
            "can_toggle": False,
            "enabled": True,
            "detail_route": f"/rc/{g['display_id']}",
            "owners": sorted(g.get("assignees") or []),
            "summary": _generic_summary(
                g,
                description=None
                if t_id in ("stuck", "transient", "systemic", "config")
                else (ftype_a.description if ftype_a else None),
                title=g["title"],
            ),
            "group": g.get("group") or "",
            "_members_text": " ".join(
                f"{(m.get('person') or {}).get('name', '')} {(m.get('person') or {}).get('email', '')} "
                f"{(m.get('person') or {}).get('id', '')} {m.get('baseline_id', '')} "
                f"{m.get('resource', '')} {m.get('detail', '')}"
                for m in (g.get("members") or [])
            )
            + f" {g.get('group') or ''} {test_id_search_tokens(g['test_number'])}",
        })

    for g_app, lc_counts in sorted(conformant_by_app_lc.items()):
        if g_app in open_access_apps:
            continue
        cnt = sum(lc_counts.values())
        if cnt <= 0:
            continue
        app_lbl = plugin_app_label(g_app)
        t_num = test_number_for_passing_access(g_app)
        disp_id = format_test_id(t_num)
        items.append({
            "id": f"access:all:{g_app}",
            "test_number": t_num,
            "display_id": disp_id,
            "type_id": "baseline_access",
            "title": "Baseline access",
            "category": "access",
            "lifecycle": "all",
            "lifecycles": sorted(lc_counts.keys()),
            "app": g_app,
            "app_label": app_lbl,
            "status": "passing",
            "phase": "no_sla",
            "affected_count": 0,
            "evaluated_count": int(cnt),
            "oldest_age_minutes": None,
            "overdue_minutes": 0,
            "sla_minutes": None,
            "can_toggle": False,
            "enabled": True,
            "detail_route": f"/rc/{disp_id}",
            "owners": [],
            "summary": f"Verifies that users hold expected baseline access and departed users lose access in {app_lbl}.",
            "group": "",
            "_members_text": test_id_search_tokens(t_num),
        })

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
            has_user_members = any(
                not str((m.get("person") or {}).get("id", "")).startswith(("config:", "connector:"))
                for m in (g.get("members") or [])
            )
            evaluated = max(eval_by_app.get(r_app, 0), affected) if has_user_members else affected
            risk_lcs = set(g.get("lifecycles") or [])
            if t_id in _LEAVER_RISK_TYPES:
                risk_lcs.add("leaver")
            elif t_id in _ACTIVE_RISK_TYPES:
                risk_lcs.add("active")
            items.append({
                "id": g["id"],
                "test_number": g["test_number"],
                "display_id": g["display_id"],
                "type_id": t_id,
                "title": ftype.title if ftype else g["title"],
                "category": "risk",
                "lifecycle": "all" if not risk_lcs else (next(iter(risk_lcs)) if len(risk_lcs) == 1 else "all"),
                "lifecycles": sorted(risk_lcs),
                "app": r_app,
                "app_label": _disp_label(r_app),
                "status": row_status,
                "phase": g["phase"],
                "affected_count": affected,
                "evaluated_count": evaluated,
                "evaluated_unit": "users" if has_user_members else "resources",
                "oldest_age_minutes": g["oldest_age_minutes"],
                "overdue_minutes": g.get("overdue_minutes", g["oldest_age_minutes"] or 0),
                "sla_minutes": g["sla_minutes"],
                "can_toggle": bool(ftype and ftype.kind == "type"),
                "enabled": enabled,
                "detail_route": f"/rc/{g['display_id']}",
                "owners": sorted(g.get("assignees") or []),
                "summary": _generic_summary(
                    g,
                    description=ftype.description if ftype else None,
                    title=ftype.title if ftype else g["title"],
                ),
                "group": g.get("group") or "",
                "_members_text": " ".join(
                    f"{(m.get('person') or {}).get('name', '')} {(m.get('person') or {}).get('email', '')} "
                    f"{m.get('resource', '')} {m.get('detail', '')}"
                    for m in (g.get("members") or [])
                )
                + f" {g.get('group') or ''} {test_id_search_tokens(g['test_number'])}",
            })

    for t_id, ftype in sorted(all_types.items()):
        if ftype.kind != "type":
            continue
        # Never synthesize a phantom Passing row on IdP when a core check already has
        # a Root Cause attached to its owning downstream tool (#102).
        if ftype.source == "core" and any(rt == t_id for rt, _ in risk_by_type_app):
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
        t_num = test_number_for_type(t_id, custom_code=ftype.test_id)
        disp_id = format_test_id(t_num)
        for t_app in target_apps:
            if (t_id, t_app) in risk_by_type_app:
                continue
            row_status = "passing" if enabled else "deactivated"
            type_lcs: list[str] = (
                ["leaver"] if t_id in _LEAVER_RISK_TYPES else ["active"] if t_id in _ACTIVE_RISK_TYPES else []
            )
            is_user_check = t_id in _LEAVER_RISK_TYPES or t_id in _ACTIVE_RISK_TYPES
            evaluated = eval_by_app.get(t_app, 0) if is_user_check else 0
            items.append({
                "id": f"type:{t_id}:{t_app}",
                "test_number": t_num,
                "display_id": disp_id,
                "type_id": t_id,
                "title": ftype.title,
                "category": "risk",
                "lifecycle": type_lcs[0] if len(type_lcs) == 1 else "all",
                "lifecycles": type_lcs,
                "app": t_app,
                "app_label": _disp_label(t_app),
                "status": row_status,
                "phase": "no_sla",
                "affected_count": 0,
                "evaluated_count": evaluated,
                "evaluated_unit": "users" if is_user_check else "resources",
                "oldest_age_minutes": None,
                "overdue_minutes": 0,
                "sla_minutes": None,
                "can_toggle": True,
                "enabled": enabled,
                "detail_route": f"/rc/{disp_id}",
                "owners": [],
                "summary": _generic_summary(
                    {"issue": "risk", "kind": t_id, "app": t_app, "root": {"name": ftype.title}},
                    description=ftype.description,
                    title=ftype.title,
                ),
                "group": "",
                "_members_text": test_id_search_tokens(t_num),
            })

    if lifecycle != "all":
        items = [
            it for it in items
            if lifecycle in (it.get("lifecycles") or [])
        ]
    if kind != "all":
        items = [it for it in items if it["category"] == kind]
    if app:
        wanted_apps = {a.strip().lower() for a in app.split(",") if a.strip()}
        if wanted_apps and "all" not in wanted_apps:
            items = [it for it in items if it["app"].lower() in wanted_apps]
    if q and q.strip():
        needle = q.strip().lower()
        q_num = parse_test_number(needle)
        id_matches = (
            [
                it for it in items
                if it.get("test_number") == q_num
                or str(it.get("display_id") or "").lower().startswith(needle)
            ]
            if q_num is not None
            else []
        )
        if id_matches:
            items = id_matches
        else:
            items = [
                it for it in items
                if needle in str(it.get("display_id") or "").lower()
                or needle in it["title"].lower()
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
        "pending": sum(1 for it in items if it["status"] == "pending"),
        "stuck": sum(1 for it in items if it["status"] == "failing"),
        "transient": sum(1 for it in items if it["status"] == "pending"),
        "passing": sum(1 for it in items if it["status"] == "passing"),
        "deactivated": sum(1 for it in items if it["status"] == "deactivated"),
        "not_provable": sum(1 for it in items if it["status"] == "not_provable"),
    }

    if status is None:
        wanted_statuses = {"failing", "pending", "passing", "not_provable"}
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
            -(it.get("overdue_minutes") or 0),
            -(it["oldest_age_minutes"] or 0),
            -it["affected_count"],
            it["title"].lower(),
            it["app"].lower(),
        )
    )
    from .detail import last_synced_by_app

    synced_by_app, fallback_sync = last_synced_by_app(db)
    for it in items:
        it["last_synced_at"] = synced_by_app.get(str(it.get("app") or "")) or fallback_sync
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
    from ..test_ids import format_test_id, test_number_for_passing_access
    from .detail import evidence_runs_for, last_synced_by_app, logic_for, passing_members_for, sla_history_for

    app_lbl = plugin_app_label(g_app)
    title = _ACCESS_TITLES[lc]
    t_id = _ACCESS_TYPE_IDS[lc]
    t_num = test_number_for_passing_access(g_app)
    group: dict[str, Any] = {
        "id": gid,
        "test_number": t_num,
        "display_id": format_test_id(t_num),
        "title": title,
        "line": f"All evaluated {app_lbl} grants match expected baselines.",
        "root": {
            "kind": "baseline",
            "name": title,
            "status": "ok",
            "detail": None,
            "evidence": None,
            "note": None,
            "upstream": False,
        },
        "observed_steps": [],
        "impacted": [],
        "app": g_app,
        "app_label": app_lbl,
        "group": "",
        "baseline_id": "",
        "lifecycles": ["active", "leaver"],
        "chain": "",
        "kind": t_id,
        "issue": "break",
        "lifecycle": "all",
        "phase": "no_sla",
        "sla_minutes": None,
        "overdue_minutes": 0,
        "type_id": t_id,
        "status": "passing",
        "by_status": {},
        "assignees": [],
        "oldest_age_minutes": None,
        "first_seen": None,
        "last_seen": None,
        "vendor_incident": None,
        "likely_cause": None,
        "likely_causes": [],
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
        f"Verifies that users hold expected baseline access and departed users lose access in {app_lbl}."
    )
    group["what_happened"] = [f"All evaluated access checks in {app_lbl} are passing."]
    group["fix"] = []
    group["logic"] = logic_for(db, group)
    group["evidence_runs"] = evidence_runs_for(db, group)
    synced_by_app, fallback_sync = last_synced_by_app(db)
    first_run = group["evidence_runs"][0] if group["evidence_runs"] else None
    group["last_synced_at"] = (
        (first_run.get("observed_at") or first_run.get("ran_at")) if first_run else None
    ) or synced_by_app.get(str(group.get("app") or "")) or fallback_sync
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
    from ..connectors.plugin import idp_label
    from ..finding_types import disabled_checks
    from ..finding_types import get as finding_type
    from ..test_ids import format_test_id, test_number_for_type
    from .detail import evidence_runs_for, last_synced_by_app, logic_for, sla_history_for

    ftype = finding_type(t_id)
    if ftype is None:
        return None
    enabled = t_id not in disabled_checks(db)
    app_lbl = "Core" if t_app == "core" else idp_label() if t_app == "idp" else plugin_app_label(t_app)
    status = "passing" if enabled else "deactivated"
    t_num = test_number_for_type(t_id, custom_code=ftype.test_id)
    group: dict[str, Any] = {
        "id": gid,
        "test_number": t_num,
        "display_id": format_test_id(t_num),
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
    group["summary"] = _generic_summary(group, description=ftype.description, title=ftype.title)
    group["what_happened"] = (
        [f"No open issues found in {app_lbl}. {ftype.title} passed on the latest sync."]
        if enabled
        else [f"{ftype.title} is deactivated and did not run on the latest sync."]
    )
    group["fix"] = list(ftype.fix)
    group["logic"] = logic_for(db, group)
    group["evidence_runs"] = evidence_runs_for(db, group)
    synced_by_app, fallback_sync = last_synced_by_app(db)
    first_run = group["evidence_runs"][0] if group["evidence_runs"] else None
    group["last_synced_at"] = (
        (first_run.get("observed_at") or first_run.get("ran_at")) if first_run else None
    ) or synced_by_app.get(str(group.get("app") or "")) or fallback_sync
    group["sla_history"] = sla_history_for(db, group)
    return group


def _resolve_numeric_gid(db: Session, test_number: int, principal: Principal) -> str | None:
    """Resolve a canonical numeric test ID (`001`, `125-698`, `000001`) to its internal group ID."""
    from ..finding_types import catalog
    from ..test_ids import test_number_for_type

    all_tests = list_unified_tests(
        db=db,
        lifecycle="all",
        status="all",
        phase=None,
        app=None,
        kind="all",
        q=None,
        principal=principal,
    )
    for item in all_tests.get("items") or []:
        if item.get("test_number") == test_number:
            return str(item["id"])
    # Fallback for catalog checks not currently emitted in active connectors.
    for t_id, ftype in sorted(catalog().items()):
        if ftype.kind == "type" and test_number_for_type(t_id, custom_code=ftype.test_id) == test_number:
            app_fallback = "idp" if ftype.source == "core" else ftype.source
            return f"type:{t_id}:{app_fallback}"
    return None


@router.get("/finding-groups/{gid}")
def get_group(
    gid: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    from ..test_ids import parse_test_number

    parsed_num = parse_test_number(gid)
    if parsed_num is not None:
        resolved_num_gid = _resolve_numeric_gid(db, parsed_num, principal)
        if resolved_num_gid is None:
            raise HTTPException(status_code=404, detail="root-cause group not found")
        gid = resolved_num_gid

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
    resolved_gid, members = _resolve_group(db, gid)
    group = _group_dict(db, resolved_gid, members, incidents)
    from ..connectors.plugin import app_label as plugin_app_label
    from ..finding_types import disabled_checks
    from ..finding_types import get as finding_type
    from ..titles import one_fix, what_happened
    from .detail import evidence_runs_for, last_synced_by_app, logic_for, passing_members_for, sla_history_for

    group["app_label"] = "Core" if group["app"] == "core" else plugin_app_label(group["app"])
    if group.get("issue") == "risk":
        t_id = str(group.get("type_id") or group["kind"])
        ftype_obj = finding_type(t_id)
        group["can_toggle"] = bool(ftype_obj and ftype_obj.kind == "type")
        group["enabled"] = t_id not in disabled_checks(db)
    else:
        group["can_toggle"] = False
        group["enabled"] = True

    # The root cause page (design critique, Next 10).
    group["remedy"] = remedy_for(db, group)
    group["finding_type"] = _type_words(group)
    # M4: "What happened" (3 sentences at most) and one fix list (5 steps at most).
    ftype = group["finding_type"]
    g_tid = str(group.get("type_id") or group.get("kind") or "")
    use_hop_summary = group.get("issue") == "break" and g_tid in ("stuck", "transient", "systemic", "config")
    group["summary"] = _generic_summary(
        group,
        description=None if use_hop_summary else (ftype["description"] if ftype else None),
        title=ftype["title"] if ftype else group["title"],
    )
    group["what_happened"] = what_happened(
        group,
        ftype["title"] if ftype else None,
        ftype["description"] if ftype else None,
    )
    group["fix"] = one_fix(group["remedy"], ftype["fix"] if ftype else None, LAST_STEP)
    group["related"] = _related(db, group, incidents)
    passing = passing_members_for(db, group)
    group["passing_members"] = passing
    group["passing_count"] = len(passing)
    group["logic"] = logic_for(db, group)
    group["evidence_runs"] = evidence_runs_for(db, group)
    synced_by_app, fallback_sync = last_synced_by_app(db)
    first_run = group["evidence_runs"][0] if group["evidence_runs"] else None
    group["last_synced_at"] = (
        (first_run.get("observed_at") or first_run.get("ran_at")) if first_run else None
    ) or synced_by_app.get(str(group.get("app") or "")) or fallback_sync
    group["sla_history"] = sla_history_for(db, group)
    return group


@router.get("/tests/{test_id}")
def get_unified_test_detail(
    test_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    return get_group(gid=test_id, db=db, principal=principal)


