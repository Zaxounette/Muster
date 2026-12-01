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
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    PHASE_RANK,
    PRODUCT_PATTERN,
    Finding,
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


@router.get("/finding-groups/{gid}")
def get_group(
    gid: str,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    incidents = incident_context(db)
    group = _group_dict(db, gid, _group_or_404(db, gid), incidents)
    # The root cause page (design critique, Next 10).
    group["summary"] = _summary(group)
    group["remedy"] = remedy_for(db, group)
    group["finding_type"] = _type_words(group)
    # M4: "What happened" (3 sentences at most) and one fix list (5 steps at most).
    from ..titles import one_fix, what_happened

    ftype = group["finding_type"]
    group["what_happened"] = what_happened(group, ftype["title"] if ftype else None)
    group["fix"] = one_fix(group["remedy"], ftype["fix"] if ftype else None, LAST_STEP)
    group["related"] = _related(db, group, incidents)
    return group


