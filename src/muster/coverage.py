"""Coverage backlog: how well each grant is proven, and how to prove it better.

Conformance says whether access looks right. Coverage says how strongly that
is proven. Levels, strongest first:

- verified_at_app   the app itself confirms the membership or binding
- app_presence      the app confirms the account, not the group
- config_and_logs   configuration and logs agree; the app is not read directly
- idp_signals_only  only the identity provider side is seen
- unverifiable      no available read can prove it

For each grant that is not at the top, the backlog names why (from the step's
``gap`` or ``proof_limit``, or the level itself), who can act on it (the
customer's plan, the customer's configuration, or a product limit) and the next
step. Everything is derived from stored steps: no vendor logic here.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import PRODUCT_PATTERN, Grant, GrantPeriod, access_lifecycles, is_risk_id, utcnow
from .security import Principal, require_permission

router = APIRouter(prefix="/api/v1", tags=["coverage"])

LEVELS = ("verified_at_app", "app_presence", "config_and_logs", "idp_signals_only", "unverifiable")

# code -> (label, who can act, explanation, next step)
REASONS: dict[str, tuple[str, str, str, str]] = {
    "plan_limit": (
        "The plan does not include this read", "plan",
        "A step needs a higher plan or an opt-in credential, so it stays unproven.",
        "Upgrade the plan or add the opt-in credential.",
    ),
    "missing_scope": (
        "The connector lacks a scope", "configuration",
        "The credential cannot read a step that the plan allows.",
        "Grant the missing scope to the connector, then do a test read.",
    ),
    "read_failed": (
        "A read failed", "connector",
        "The last pass could not read a step, so the grant is not proven now.",
        "Open Integrations, do a test read and look at the vendor status.",
    ),
    "usage_not_observed": (
        "Use of the access is not observed", "product",
        "The configuration is proven, but the system does not see the access in use.",
        "No action now. A later connector can read the usage logs.",
    ),
    "no_group_expansion": (
        "Nested groups are not resolved", "configuration",
        "Only direct membership is read, so access through nested groups is not proven.",
        "Enable an integration that expands nested groups (see what each integration can read in Integrations).",
    ),
    "conditional_binding": (
        "The binding has a condition", "configuration",
        "A conditional binding depends on each request, so it cannot be proven ahead of time.",
        "Use an unconditional binding, or accept proof at the configuration level.",
    ),
    "seat_only": (
        "Only the account is proven", "configuration",
        "The app confirms the account but not the group membership.",
        "Use a group read (a user group on a paid plan, or SCIM) in the spec path.",
    ),
    "config_only": (
        "The app itself is not read", "product",
        "Configuration and logs agree, but no read of the app confirms the result.",
        "No action now. This is the strongest proof this app gives today.",
    ),
    "removal_not_read": (
        "A leaver's removal is not read", "configuration",
        "The connector for this app cannot prove that a leaver's access is gone.",
        "Use a connector that reads accounts in this app, or check the app by hand.",
    ),
    "idp_only": (
        "No connector reads the app", "configuration",
        "Only the identity provider's side is seen.",
        "Enable a connector for this app.",
    ),
    "app_user_not_provisioned": (
        "The app user is not provisioned in the identity provider", "configuration",
        "The person is assigned to the app in the identity provider, but provisioning has not completed.",
        "Check the app assignment status in the identity provider and finish provisioning.",
    ),
}

ACTOR_ORDER = {"connector": 0, "configuration": 1, "plan": 2, "vendor": 3, "product": 4}

# Two ways to resolve a backlog item:
# - coverage: a higher plan (SKU) or opt-in credential lets the system read a
#   step it cannot read now, for example Slack Business+ for SCIM.
# - accuracy: something is missing in a tool or its setup (a scope, a connector,
#   nested group expansion, usage logs), so a step is read but proves less.
PATHS = ("coverage", "accuracy")
COVERAGE_CODES = {"plan_limit"}


def reason_path(code: str) -> str:
    return "coverage" if code in COVERAGE_CODES else "accuracy"


def grant_reasons(grant: Grant) -> list[dict[str, Any]]:
    """Why this grant is not proven at the strongest level (empty when it is)."""
    out: dict[tuple[str, str | None], dict[str, Any]] = {}

    def add(code: str, requirement: str | None = None, step: str | None = None) -> None:
        out.setdefault((code, requirement), {"code": code, "requirement": requirement, "step": step})

    for hop in grant.hops:
        if hop.gap:
            add("plan_limit", hop.gap, hop.name)
        elif hop.proof_limit:
            add(hop.proof_limit, None, hop.name)
    codes = {key[0] for key in out}
    if grant.verification == "app_presence" and "seat_only" not in codes:
        add("seat_only")
    if grant.verification == "config_and_logs" and not codes:
        add("config_only")
    if grant.verification == "idp_signals_only" and not codes:
        add("idp_only")
    if grant.verification == "verified_at_app":
        # Strongest level: only problems that block proof count.
        return [r for r in out.values() if r["code"] in ("plan_limit", "read_failed", "missing_scope")]
    return list(out.values())


def _reason_view(code: str, requirement: str | None) -> dict[str, Any]:
    label, actor, explanation, next_step = REASONS.get(
        code, (code.replace("_", " "), "product", "", "")
    )
    return {
        "code": code, "path": reason_path(code), "label": label, "actor": actor,
        "explanation": explanation,
        "next_step": next_step + (f" You need: {requirement}." if requirement else ""),
        "requirement": requirement,
    }


def _trend(session: Session, tenant: str, days: int) -> list[dict[str, Any]]:
    """Share of grants at each level at the end of each day, from history."""
    now = utcnow()
    periods = list(session.scalars(
        select(GrantPeriod).where(
            GrantPeriod.tenant == tenant,
            (GrantPeriod.ended_at.is_(None)) | (GrantPeriod.ended_at >= now - timedelta(days=days)),
        )
    ))
    # Risks (M1) are not access to prove.
    out = []
    for offset in range(days, -1, -1):
        day = (now - timedelta(days=offset)).date()
        at = min(datetime.combine(day, time.max), now)
        counts = Counter(
            p.verification for p in periods
            if p.first_seen_at <= at and (p.ended_at is None or p.ended_at > at)
            and not is_risk_id(p.grant_id, tenant)
        )
        total = sum(counts.values())
        if total:
            out.append({"date": day.isoformat(), "total": total, **{lvl: counts.get(lvl, 0) for lvl in LEVELS}})
    return out


def coverage_report(session: Session, tenant: str, app: str | None = None,
                    reason: str | None = None, trend_days: int = 30,
                    path: str | None = None, product: str = "baseline") -> dict[str, Any]:
    # Coverage is how strongly an access is proven: risks are not access (M1).
    stmt = select(Grant).where(Grant.tenant == tenant, Grant.lifecycle.in_(access_lifecycles(product)))
    grants = list(session.scalars(stmt.order_by(Grant.person_name)))
    if app:
        grants = [g for g in grants if g.app == app]

    levels = Counter(g.verification for g in grants)
    by_app: dict[str, Counter[str]] = {}
    backlog: dict[tuple[str, str | None], dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    for grant in grants:
        by_app.setdefault(grant.app, Counter())[grant.verification] += 1
        reasons = grant_reasons(grant)
        if path:
            reasons = [r for r in reasons if reason_path(r["code"]) == path]
        if reason and not any(r["code"] == reason for r in reasons):
            continue
        rows.append({
            "id": grant.id, "person": {"id": grant.person_id, "name": grant.person_name},
            "app": grant.app, "group": grant.group_name, "chain": grant.chain,
            "result": grant.result, "verification": grant.verification,
            "reasons": [{**_reason_view(r["code"], r["requirement"]), "step": r["step"]} for r in reasons],
        })
        for r in reasons:
            item = backlog.setdefault((r["code"], r["requirement"]), {
                **_reason_view(r["code"], r["requirement"]), "grants": 0, "apps": set(), "people": set(),
                "examples": [],
            })
            item["grants"] += 1
            item["apps"].add(grant.app)
            item["people"].add(grant.person_name)
            if len(item["examples"]) < 5:
                item["examples"].append({"grant_id": grant.id, "person": grant.person_name,
                                         "app": grant.app, "group": grant.group_name})

    # A failed read while the vendor has an active incident for every app it
    # touches is the vendor's problem, not the customer's connector.
    from .status import incident_context

    incidents = incident_context(session)
    items = []
    for item in backlog.values():
        if item["code"] == "read_failed" and item["apps"] and all(a in incidents for a in item["apps"]):
            titles = sorted({incidents[a].title for a in item["apps"]})
            item = {**item, "actor": "vendor", "label": "A read failed during a vendor incident",
                    "explanation": "The vendor reports an incident for this app, so the read failed on their side.",
                    "next_step": "No action now. The next pass reads again when the vendor recovers. Incident: "
                                 + "; ".join(titles) + ".",
                    "incident": True}
        items.append({**item, "apps": sorted(item["apps"]), "people": len(item["people"])})
    items.sort(key=lambda i: (ACTOR_ORDER.get(i["actor"], 9), -i["grants"], i["label"]))

    paths = {
        p: {
            "items": sum(1 for i in items if i["path"] == p),
            "grants": sum(1 for r in rows if any(x["path"] == p for x in r["reasons"])),
        }
        for p in PATHS
    }

    total = len(grants)
    return {
        "summary": {
            "grants": total,
            "levels": {lvl: levels.get(lvl, 0) for lvl in LEVELS},
            "verified_share": round(100 * levels.get("verified_at_app", 0) / total, 1) if total else 0.0,
            "with_reasons": sum(1 for r in rows if r["reasons"]) if not reason else len(rows),
            "backlog_items": len(items),
            "paths": paths,
        },
        "by_app": [
            {"app": a, "total": sum(c.values()), "levels": {lvl: c.get(lvl, 0) for lvl in LEVELS}}
            for a, c in sorted(by_app.items())
        ],
        "backlog": items,
        "grants": [r for r in rows if r["reasons"]] if not reason else rows,
        "trend": _trend(session, tenant, trend_days),
    }


@router.get("/coverage")
def coverage(
    app: str | None = None,
    reason: str | None = None,
    path: str | None = Query(None, pattern="^(coverage|accuracy)$"),
    days: int = Query(30, ge=1, le=365),
    product: str = Query("baseline", pattern=PRODUCT_PATTERN),
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    return coverage_report(db, settings.tenant, app=app, reason=reason, trend_days=days, path=path,
                           product=product)

