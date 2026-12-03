"""Leavers: people the directory reports as inactive, watched until their exit is proven.

For each leaver the pass checks every target they had (their stored grants)
and every baseline their retained attributes still match, with the meaning
inverted: conformant = the access is gone. The grant id stays the same, so the
grant's history shows the exit as a change of state.

A leaver stays watched for ``MUSTER_LEAVER_WATCH_DAYS`` after leaving. After that
the grants are withdrawn like any grant the spec no longer expects.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .connectors.base import World
from .db import get_db
from .evaluate import GrantResult, LeaverInput, MoverInput
from .evaluate.core import STILL_ACTIVE_STATUSES
from .models import NO_BASELINE, Grant, Leaver
from .security import Principal, require_permission
from .spec import GrantTarget, Spec, SpecError, evaluate_when
from .timeutil import iso_z

router = APIRouter(prefix="/api/v1", tags=["leavers"])


def _target_from_grant(spec: Spec, grant: Grant) -> tuple[str, GrantTarget]:
    from .evaluate import find_target, parse_grant_id

    path = parse_grant_id(grant.id)[2] or "auto"
    baseline = next((b for b in spec.baselines if b.id == grant.baseline_id), None)
    if baseline is not None:
        target = find_target(baseline.grants, grant.id)
        if target is not None:
            return grant.baseline_id, target
    # The baseline changed since: check the access the person actually had.
    return grant.baseline_id, GrantTarget(app=grant.app, group=grant.group_name, path=path)


def collect_leavers(session: Session, spec: Spec, world: World, now: datetime) -> list[LeaverInput]:
    """Inactive people inside the watch window, with the targets to check."""
    window = timedelta(days=settings.leaver_watch_days)
    rows = {r.person_id: r for r in session.scalars(select(Leaver).where(Leaver.tenant == spec.tenant))}
    out: list[LeaverInput] = []
    seen: set[str] = set()
    for person in world.people():
        if person.status in STILL_ACTIVE_STATUSES:
            continue
        seen.add(person.id)
        row = rows.get(person.id)
        if person.status_changed is not None:
            left_at, source = person.status_changed, "directory"
        elif row is not None:
            left_at, source = row.left_at, row.source
        else:
            left_at, source = now, "observed"
        if row is None:
            row = Leaver(tenant=spec.tenant, person_id=person.id, first_seen_at=now)
            session.add(row)
        row.name, row.email, row.status = person.name, person.email, person.status
        row.left_at, row.source, row.last_seen_at = left_at, source, now
        if now - left_at > window:
            continue

        targets: dict[tuple[str, str, str, str, str, str, str, str, str, str], tuple[str, GrantTarget]] = {}
        for baseline in spec.baselines:
            try:
                matches = evaluate_when(baseline.when, person.attributes)
            except SpecError:
                matches = False
            if matches:
                for target in baseline.grants:
                    tkey = (
                        baseline.id, target.app, target.path, target.group,
                        target.binding or "", target.scope or "", target.role or "",
                        target.pool or "", target.principal_group or "", target.expected_ou or "",
                    )
                    targets[tkey] = (baseline.id, target)
        # Directory account exits are not baseline targets: they come back
        # from the directory each pass, with their own check.
        for grant in session.scalars(select(Grant).where(
            Grant.tenant == spec.tenant, Grant.person_id == person.id, Grant.baseline_id != NO_BASELINE,
        )):
            baseline_id, target = _target_from_grant(spec, grant)
            tkey = (
                baseline_id, target.app, target.path, target.group,
                target.binding or "", target.scope or "", target.role or "",
                target.pool or "", target.principal_group or "", target.expected_ou or "",
            )
            targets.setdefault(tkey, (baseline_id, target))
        if targets:
            out.append(LeaverInput(person=person, left_at=left_at, targets=tuple(targets.values())))

    # A person who is active again (rehired, reactivated) is not a leaver.
    returned = [pid for pid in rows if pid not in seen]
    active_ids = {p.id for p in world.people() if p.status in STILL_ACTIVE_STATUSES}
    gone = [pid for pid in returned if pid in active_ids]
    if gone:
        session.execute(delete(Leaver).where(Leaver.tenant == spec.tenant, Leaver.person_id.in_(gone)))
    session.flush()
    return out


def _target_access_key(
    person_id: str,
    target: GrantTarget,
) -> tuple[str, str, str, str, str, str, str, str, str, str]:
    return (
        person_id,
        target.app,
        target.path,
        target.group,
        target.binding or "",
        target.scope or "",
        target.role or "",
        target.pool or "",
        target.principal_group or "",
        target.expected_ou or "",
    )


def _key(
    grant_id: str,
    spec: Spec | None = None,
) -> tuple[str, str, str, str, str, str, str, str, str, str]:
    """Access key including binding, scope, role, pool, principal_group, expected_ou."""
    from .evaluate import find_target, parse_grant_id

    baseline_id, app, path, group, key_part, person = parse_grant_id(grant_id)
    if not app:
        return (grant_id, "", "", "", "", "", "", "", "", "")
    if spec is not None:
        baseline = next((b for b in spec.baselines if b.id == baseline_id), None)
        if baseline is not None:
            target = find_target(baseline.grants, grant_id)
            if target is not None:
                return _target_access_key(person, target)
    return (person, app, path, group, key_part, "", "", "", "", "")


def collect_movers(session: Session, spec: Spec, world: World, now: datetime,
                   expected: list[GrantResult], apps: set[str] | None = None) -> list[MoverInput]:
    """Old access of active people whose attributes no longer match a baseline.

    Not a mover: a baseline removed or changed by a spec edit (its grants are
    withdrawn as before), or a target that another current baseline still
    grants (a move between baselines keeps the access).
    """
    active = {p.id: p for p in world.people() if p.status in STILL_ACTIVE_STATUSES}
    expected_ids = {r.id for r in expected}
    current = {_key(r.id, spec) for r in expected}
    current_apps = {(r.person_id, r.app) for r in expected}
    baselines = {b.id: b for b in spec.baselines}
    watch = timedelta(days=settings.mover_watch_days)
    out: list[MoverInput] = []
    for grant in session.scalars(select(Grant).where(
        Grant.tenant == spec.tenant, Grant.lifecycle.in_(("active", "mover")),
    )):
        if grant.id in expected_ids or (apps is not None and grant.app not in apps):
            continue
        person = active.get(grant.person_id)
        baseline = baselines.get(grant.baseline_id)
        if person is None or baseline is None:
            continue  # a leaver (exit checks) or a removed baseline (withdrawn)
        from .evaluate import find_target

        target = find_target(baseline.grants, grant.id)
        if target is None:
            continue  # the spec changed this target: withdrawn as before
        person_key = _target_access_key(person.id, target)
        try:
            if evaluate_when(baseline.when, person.attributes):
                continue
        except SpecError:
            continue
        if person_key in current:
            continue  # another baseline still grants the same access
        is_revocation = grant.lifecycle == "mover" or (
            grant.lifecycle == "active" and grant.expected == "removed"
        )
        since = grant.lifecycle_since if is_revocation and grant.lifecycle_since else now
        if is_revocation and grant.result == "conformant" and now - since > watch:
            continue  # removal proven long ago: stop watching (withdrawn)
        out.append(MoverInput(
            person=person, baseline_id=grant.baseline_id, old_when=baseline.when, target=target,
            since=since, shares_app=(person.id, target.app) in current_apps,
        ))
    return out


def _state(grants: list[Grant]) -> str:
    results = {g.result for g in grants}
    if "drifted" in results:
        return "access_remains"
    if "unverifiable" in results:
        return "not_proven"
    if grants:
        return "exit_verified"
    return "nothing_to_check"


@router.get("/leavers")
def list_leavers(db: Session = Depends(get_db),
                 _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    """Each watched leaver, the exit state of each access, and the overall state."""
    from .models import Finding, Risk, utcnow

    now = utcnow()
    window = timedelta(days=settings.leaver_watch_days)
    grants: dict[str, list[Grant]] = {}
    for grant in db.scalars(select(Grant).where(Grant.tenant == settings.tenant, Grant.lifecycle == "leaver")):
        grants.setdefault(grant.person_id, []).append(grant)
    # Cross-check open post-exit OAuth token risks so residual items never contradict active risk findings.
    oauth_risks: dict[tuple[str, str], int] = {}
    for finding, risk in db.execute(
        select(Finding, Risk)
        .join(Risk, Risk.id == Finding.risk_id)
        .where(
            Risk.tenant == settings.tenant,
            Finding.status.in_(("open", "acknowledged")),
        )
    ).all():
        if "oauth" in (finding.kind or "").lower() or "oauth" in (risk.label or "").lower():
            key = (risk.person_id, risk.app)
            oauth_risks[key] = oauth_risks.get(key, 0) + 1
    items: list[dict[str, Any]] = []
    for row in db.scalars(select(Leaver).where(Leaver.tenant == settings.tenant).order_by(Leaver.left_at.desc())):
        if now - row.left_at > window:
            continue
        mine = sorted(grants.get(row.person_id, []), key=lambda g: (g.app, g.group_name))
        minutes = int((now - row.left_at).total_seconds() // 60)
        residual_items: list[dict[str, Any]] = []
        for g in mine:
            for h in g.hops:
                if h.kind != "residual":
                    continue
                status = h.status
                detail = h.detail
                note = h.note
                oauth_count = oauth_risks.get((row.person_id, g.app), 0)
                if status == "ok" and oauth_count > 0 and "oauth" in (h.name or "").lower():
                    status = "warn"
                    token_word = "active OAuth token remains" if oauth_count == 1 else "active OAuth tokens remain"
                    detail = f"{oauth_count} {token_word}"
                    note = "Revoke active OAuth token grants in the app admin console."
                residual_items.append({
                    "app": g.app, "grant_id": g.id, "name": h.name, "status": status,
                    "detail": detail, "note": note, "proof_limit": h.proof_limit,
                })
        items.append({
            "person": {"id": row.person_id, "name": row.name, "email": row.email},
            "status": row.status,
            "left_at": iso_z(row.left_at),
            "left_at_source": row.source,
            "minutes_since_left": minutes,
            "state": _state(mine),
            # Other ways in after the exit (tokens, app passwords). Never part
            # of the exit verdict; shown so someone revokes them.
            "residual": residual_items,
            "grants": [{
                "id": g.id, "app": g.app, "group": g.group_name, "baseline_id": g.baseline_id,
                "chain": g.chain, "result": g.result, "phase": g.phase, "actual": g.actual,
                "verification": g.verification,
            } for g in mine],
        })
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {"watch_days": settings.leaver_watch_days, "counts": counts, "leavers": items}


@router.get("/movers")
def list_movers(db: Session = Depends(get_db),
                _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    """Each person whose attributes changed, with the old access that must go."""
    from .models import utcnow

    now = utcnow()
    from sqlalchemy import or_

    by_person: dict[str, list[Grant]] = {}
    for grant in db.scalars(
        select(Grant).where(
            Grant.tenant == settings.tenant,
            or_(
                Grant.lifecycle == "mover",
                (Grant.lifecycle == "active") & (Grant.expected == "removed"),
            ),
        )
    ):
        by_person.setdefault(grant.person_id, []).append(grant)
    current: dict[str, list[str]] = {}
    for grant in db.scalars(select(Grant).where(
        Grant.tenant == settings.tenant,
        Grant.lifecycle == "active",
        Grant.expected != "removed",
        Grant.person_id.in_(list(by_person)),
    )):
        if grant.baseline_id not in current.setdefault(grant.person_id, []):
            current[grant.person_id].append(grant.baseline_id)
    items: list[dict[str, Any]] = []
    for person_id, grants in by_person.items():
        grants.sort(key=lambda g: (g.app, g.group_name))
        since = min((g.lifecycle_since for g in grants if g.lifecycle_since), default=now)
        items.append({
            "person": {"id": person_id, "name": grants[0].person_name, "email": grants[0].person_email or ""},
            "moved_at": iso_z(since),
            "minutes_since_moved": int((now - since).total_seconds() // 60),
            "state": _state(grants),
            "from_baselines": sorted({g.baseline_id for g in grants}),
            "now_baselines": sorted(current.get(person_id, [])),
            "grants": [{
                "id": g.id, "app": g.app, "group": g.group_name, "baseline_id": g.baseline_id,
                "chain": g.chain, "result": g.result, "phase": g.phase, "actual": g.actual,
                "verification": g.verification,
            } for g in grants],
        })
    order = {"access_remains": 0, "not_proven": 1, "exit_verified": 2}
    # State, then phase (past the overlap first), then the oldest first.
    def phase_rank(item: dict[str, Any]) -> int:
        drifted = [g for g in item["grants"] if g["result"] == "drifted"]
        return 0 if any(g["phase"] == "stuck" for g in drifted) else 1 if drifted else 2

    items.sort(key=lambda i: (order.get(i["state"], 3), phase_rank(i), -i["minutes_since_moved"]))
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {"watch_days": settings.mover_watch_days, "counts": counts, "movers": items}
