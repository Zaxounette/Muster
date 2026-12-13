from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from .api_queries import (
    AckRequest,
    AssignRequest,
    MuteRequest,
    _binding_of,
    _cadence,
    _chain_stats,
    _effective_status,
    _failing_hop,
    _finding_dict,
    _finding_or_404,
    _gap_counts,
    _grant_dict,
    _leavers_line,
    _tiers,
    get_spec,
    grant_summary,
)
from .audit import record
from .config import settings, tenant_display_name
from .db import get_db
from .history import history_since, period_dict, periods_for
from .models import (
    GRANT_KIND_PATTERN,
    PRODUCT_PATTERN,
    ConnectorConfig,
    Finding,
    Grant,
    ReconcileRun,
    Risk,
    VendorIncident,
    VendorStatus,
    access_lifecycles,
    kind_lifecycles,
    phase_of,
    product_lifecycle,
    sla_minutes_for,
    utcnow,
)
from .security import Principal, require_permission, require_write
from .service import reconcile
from .status import active_incidents, incident_context, incident_dict

router = APIRouter(prefix="/api/v1", tags=["baseline"])

__all__ = [
    "AckRequest",
    "AssignRequest",
    "MuteRequest",
    "_binding_of",
    "_cadence",
    "_chain_stats",
    "_effective_status",
    "_failing_hop",
    "_finding_dict",
    "_finding_or_404",
    "_gap_counts",
    "_grant_dict",
    "_leavers_line",
    "_tiers",
    "get_spec",
    "grant_summary",
    "phase_of",
    "router",
]


def _enabled_connector_count(db: Session) -> int:
    """Count enabled connectors without decrypting stored Fernet secrets."""
    from .connectors.plugin import selected_ids

    rows = {
        pid: enabled
        for pid, enabled in db.execute(
            select(ConnectorConfig.plugin_id, ConnectorConfig.enabled).where(
                ConnectorConfig.tenant == settings.tenant
            )
        ).all()
    }
    env_ids = selected_ids(settings)
    if not rows:
        return len(env_ids)
    enabled = [pid for pid in env_ids if rows.get(pid, True)]
    enabled += [pid for pid, is_on in rows.items() if is_on and pid not in enabled]
    return len(enabled)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _ensure_not_closed(finding: Finding) -> None:
    if finding.status == "closed":
        raise HTTPException(status_code=409, detail="cannot modify a closed finding")


@router.get("/overview")
def overview(
    db: Session = Depends(get_db),
    product: str = Query("baseline", pattern=PRODUCT_PATTERN),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    del principal
    spec = get_spec(db)
    lifecycle = product_lifecycle(product)
    grant_lifecycles = access_lifecycles(product)
    # M1: totals and percentages count access only; open findings below still
    # include risks (M2 splits them).
    result_rows = db.execute(
        select(Grant.result, func.count())
        .where(Grant.tenant == settings.tenant, Grant.lifecycle.in_(grant_lifecycles))
        .group_by(Grant.result)
    ).all()
    result_counts = {res: cnt for res, cnt in result_rows}
    grants_total = sum(result_counts.values())

    verification_rows = db.execute(
        select(Grant.verification, func.count())
        .where(Grant.tenant == settings.tenant, Grant.lifecycle.in_(grant_lifecycles))
        .group_by(Grant.verification)
    ).all()
    verification_counts = {ver: cnt for ver, cnt in verification_rows}

    now = utcnow()
    eff_status = case(
        (and_(Finding.status == "muted", Finding.muted_until.is_not(None), Finding.muted_until <= now), "open"),
        else_=Finding.status,
    )
    status_counts: Counter[str] = Counter()
    open_groups: set[str] = set()
    cycles = tuple(lifecycle) if lifecycle is not None else None

    for join_model, fk_col, cycle_col in (
        (Grant, Finding.grant_id, Grant.lifecycle),
        (Risk, Finding.risk_id, Risk.source),
    ):
        base_where = [join_model.tenant == settings.tenant, Finding.status != "closed"]
        if cycles is not None:
            base_where.append(cycle_col.in_(cycles))
        agg_rows = db.execute(
            select(eff_status, func.count())
            .select_from(Finding)
            .join(join_model, join_model.id == fk_col)
            .where(*base_where)
            .group_by(eff_status)
        ).all()
        for st, cnt in agg_rows:
            status_counts[st] += cnt
        group_rows = db.execute(
            select(Finding.group_id, Finding.id)
            .select_from(Finding)
            .join(join_model, join_model.id == fk_col)
            .where(*base_where, eff_status == "open")
        ).all()
        for gid, fid in group_rows:
            open_groups.add(gid or f"f-{fid}")

    actionable_count = status_counts.get("open", 0)

    last_run = db.scalars(
        select(ReconcileRun).order_by(ReconcileRun.started_at.desc()).limit(1)
    ).first()

    from .groups import needs_action

    return {
        "tenant": spec.tenant,
        "tenant_name": tenant_display_name(spec.tenant),
        "sla_minutes": spec.sla_minutes,
        # Zero is a normal state (a fresh install): the dashboard says so.
        "connectors": _enabled_connector_count(db),
        "grants": {
            "total": grants_total,
            "by_result": {k: result_counts.get(k, 0) for k in ("conformant", "drifted", "unverifiable")},
            "by_verification": dict(verification_counts),
        },
        "findings": {
            "open": actionable_count,
            # Distinct root causes behind the open findings.
            "open_groups": len(open_groups),
            "by_status": {
                k: status_counts.get(k, 0)
                for k in ("open", "acknowledged", "muted", "accepted")
            },
        },
        # Plan-gated steps: reported, never counted as findings.
        "coverage_gaps": _gap_counts(db),
        "chains": _chain_stats(db, product),
        "product": product,
        "tiers": _tiers(db),
        "vendor_status": [
            {
                "app": row.app,
                "state": row.state,
                "summary": row.summary,
                "url": row.url,
                "checked_at": row.checked_at,
                "error": row.error,
            }
            for row in db.scalars(select(VendorStatus).order_by(VendorStatus.app)).all()
        ],
        "active_incidents": [incident_dict(i) for i in active_incidents(db)],
        # Triage first (design critique, board 1).
        "needs_action": needs_action(db, product),
        "cadence": _cadence(db),
        # One line on the Baseline Watch overview; counts never mix.
        "leavers": _leavers_line(db) if product == "baseline" else None,
        "last_run": None if last_run is None else {
            "id": last_run.id,
            "scope": last_run.scope,
            "status": last_run.status,
            "started_at": last_run.started_at,
            "finished_at": last_run.finished_at,
            "grants": last_run.grants,
        },
    }


@router.get("/chains")
def chains(
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    return {"chains": _chain_stats(db)}


@router.get("/grants")
def list_grants(
    db: Session = Depends(get_db),
    app: str | None = None,
    result: str | None = None,
    q: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    product: str = Query("baseline", pattern=PRODUCT_PATTERN),
    kind: str = Query("access", pattern=GRANT_KIND_PATTERN),
    lifecycle: str = Query("all", pattern="^(active|mover|leaver|all)$"),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    stmt = select(Grant).where(Grant.tenant == settings.tenant)
    # M1: the list is access unless risks are asked for.
    cycles = kind_lifecycles(product, kind)
    if cycles is not None:
        stmt = stmt.where(Grant.lifecycle.in_(cycles))
    if lifecycle != "all":  # M8: one lifecycle (the Access page's filter)
        stmt = stmt.where(Grant.lifecycle == lifecycle)
    if app:
        stmt = stmt.where(Grant.app == app)
    if q:
        like = f"%{_escape_like(q)}%"
        stmt = stmt.where(
            or_(
                Grant.person_name.ilike(like, escape="\\"),
                Grant.group_name.ilike(like, escape="\\"),
            )
        )
    # Summary counts across all statuses for the current lifecycle/app/search scope.
    base_sub = stmt.subquery()
    summary_total = db.scalar(select(func.count()).select_from(base_sub)) or 0
    summary_failing = db.scalar(
        select(func.count()).select_from(base_sub).where(
            base_sub.c.result == "drifted",
            or_(base_sub.c.phase != "transient", base_sub.c.phase.is_(None)),
        )
    ) or 0
    summary_pending = db.scalar(
        select(func.count()).select_from(base_sub).where(
            base_sub.c.result == "drifted",
            base_sub.c.phase == "transient",
        )
    ) or 0
    summary_passing = db.scalar(
        select(func.count()).select_from(base_sub).where(base_sub.c.result == "conformant")
    ) or 0
    summary_not_provable = db.scalar(
        select(func.count()).select_from(base_sub).where(base_sub.c.result == "unverifiable")
    ) or 0
    if result == "problems":
        # Everything that is not conformant: drifted or not verifiable.
        stmt = stmt.where(Grant.result != "conformant")
    elif result == "failing":
        stmt = stmt.where(Grant.result == "drifted", or_(Grant.phase != "transient", Grant.phase.is_(None)))
    elif result == "pending":
        stmt = stmt.where(Grant.result == "drifted", Grant.phase == "transient")
    elif result:
        stmt = stmt.where(Grant.result == result)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    # Problems first, worst phase first: stuck, then inside the SLA, then the rest.
    triage = case(
        (and_(Grant.result == "drifted", Grant.phase == "stuck"), 0),
        (and_(Grant.result == "drifted", Grant.phase == "transient"), 1),
        (Grant.result != "conformant", 2),
        else_=3,
    )
    rows = db.scalars(stmt.order_by(triage, Grant.person_name, Grant.chain).limit(limit).offset(offset)).all()
    spec = get_spec(db)
    open_ages: dict[str, int] = {}
    grant_ids = [g.id for g in rows if g.result == "drifted"]
    if grant_ids:
        for f in db.scalars(
            select(Finding).where(Finding.grant_id.in_(grant_ids), Finding.status != "closed")
        ):
            if f.grant_id and f.age_minutes is not None:
                prev = open_ages.get(f.grant_id)
                if prev is None or f.age_minutes > prev:
                    open_ages[f.grant_id] = f.age_minutes
    grants_out = []
    for g in rows:
        item = _grant_dict(g)
        overdue = None
        if g.result == "drifted" and g.phase == "stuck":
            age = open_ages.get(g.id)
            if age is not None:
                sla = sla_minutes_for(g.lifecycle, spec, app=g.app)
                overdue = max(0, age - sla) if sla is not None else age
        item["overdue_minutes"] = overdue
        grants_out.append(item)
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "summary": {
            "total": summary_total,
            "failing": summary_failing,
            "pending": summary_pending,
            "passing": summary_passing,
            "not_provable": summary_not_provable,
        },
        "grants": grants_out,
    }


@router.get("/grants/{grant_id:path}")
def get_grant(
    grant_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    grant = db.scalars(
        select(Grant).options(selectinload(Grant.hops)).where(Grant.id == grant_id)
    ).first()
    if grant is None or grant.tenant != settings.tenant:
        raise HTTPException(status_code=404, detail="grant not found")
    data = _grant_dict(grant, with_hops=True)
    # Change-only history, newest first. Each period is one stretch of
    # unchanged state; "runs" says how many passes confirmed it.
    periods = periods_for(db, [grant.id]).get(grant.id, [])
    data["last_run_id"] = grant.last_run_id
    data["history"] = [period_dict(p) for p in reversed(periods[-50:])]
    data["history_total"] = len(periods)
    data["history_since"] = history_since(db, settings.tenant)
    data["person_email"] = grant.person_email
    # Administrative changes that touched this grant's group or person.
    from .changes import related_changes

    data["changes"] = related_changes(db, grant)
    # The top of the drawer (design critique, Next 7): one sentence, the SLA,
    # and the open finding the footer acts on.
    triage = phase_of(grant)
    data["sla_minutes"] = sla_minutes_for(grant.lifecycle, get_spec(db), app=grant.app) if triage != "no_sla" else None
    now = utcnow()
    findings = db.scalars(
        select(Finding).where(Finding.grant_id == grant.id, Finding.status != "closed")
    ).all()
    finding = min(
        findings,
        key=lambda f: (-(f.age_minutes or 0), f.id),
        default=None,
    )
    data["finding"] = None if finding is None else {
        "id": finding.id,
        "group_id": finding.group_id or f"f-{finding.id}",
        "status": _effective_status(finding, now),
        "assignee": finding.assignee,
        "note": finding.note,
        "age_minutes": finding.age_minutes,
        "root_kind": finding.root_kind or finding.hop_kind,
    }
    data["summary"] = grant_summary(grant, finding.root_kind if finding else None)
    return data


@router.get("/risks/{risk_id:path}")
def get_risk(
    risk_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    """M1: a risk with what its check read. Same shape as an access, with no history, SLA or changes."""
    risk = db.scalars(
        select(Risk).options(selectinload(Risk.steps)).where(Risk.id == risk_id)
    ).first()
    if risk is None or risk.tenant != settings.tenant:
        raise HTTPException(status_code=404, detail="risk not found")
    data = _grant_dict(risk, with_hops=True)
    data.update({
        "kind": "risk", "source": risk.source, "type_id": risk.type_id, "binding": None,
        "triage": "no_sla", "verification": None, "region": None, "sla_minutes": None,
        "history": [], "history_total": 0, "history_since": None, "changes": [],
        "first_seen": risk.first_seen, "last_run_id": risk.last_run_id, "person_email": risk.person_email,
    })
    now = utcnow()
    findings = db.scalars(select(Finding).where(Finding.risk_id == risk.id, Finding.status != "closed")).all()
    finding = min(findings, key=lambda f: (-(f.age_minutes or 0), f.id), default=None)
    data["finding"] = None if finding is None else {
        "id": finding.id, "group_id": finding.group_id or f"f-{finding.id}",
        "status": _effective_status(finding, now), "assignee": finding.assignee,
        "note": finding.note, "age_minutes": finding.age_minutes, "root_kind": finding.root_kind or finding.hop_kind,
    }
    from .finding_types import get as finding_type

    ftype = finding_type(risk.type_id) if risk.type_id else None
    data["summary"] = ftype.title if ftype else None
    return data


@router.get("/findings")
def list_findings(
    db: Session = Depends(get_db),
    status: str = "open",
    kind: str | None = None,
    app: str | None = None,
    group_id: str | None = None,
    product: str = Query("baseline", pattern=PRODUCT_PATTERN),
    person: str | None = None,
    issues: str = Query("all", pattern="^(breaks|risks|all)$"),
    lifecycle: str = Query("all", pattern="^(active|mover|all)$"),
    limit: int | None = Query(None, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    del principal
    from .subjects import finding_rows

    now = utcnow()
    where = []
    if group_id:
        where.append(Finding.group_id == group_id)
    if status == "open":
        where.append(
            or_(
                Finding.status == "open",
                and_(
                    Finding.status == "muted",
                    Finding.muted_until.is_not(None),
                    Finding.muted_until <= now,
                ),
            )
        )
    elif status == "muted":
        where.append(
            and_(
                Finding.status == "muted",
                or_(Finding.muted_until.is_(None), Finding.muted_until > now),
            )
        )
    elif status != "all":
        where.append(Finding.status == status)
    if kind:
        where.append(Finding.kind == kind)
    findings = finding_rows(db, settings.tenant, *where,
                            lifecycles=product_lifecycle(product) if not group_id else None)
    if person:
        findings = [(f, g) for f, g in findings if g.person_id == person]
    from .groups import issue_matches, issue_of

    # M2: the tab's own rows. Tab counts are issues, from /finding-groups (one meaning).
    findings = [(f, g) for f, g in findings if issue_matches(issue_of(f), issues)]
    if lifecycle != "all":  # M8: breaks of one lifecycle; risks have none
        findings = [(f, g) for f, g in findings if issue_of(f) == "risk" or g.lifecycle == lifecycle]
    if status in ("open", "muted"):
        # Expired mutes present as open; filter on the same value the caller sees.
        findings = [
            (finding, grant) for finding, grant in findings
            if _effective_status(finding, now) == status
        ]
    # Filter counts (design critique, Next 11): before the app filter,
    # so each option shows how many it would list.
    counts = {
        "app": dict(Counter(g.app for _, g in findings)),
    }
    if app:
        findings = [(f, g) for f, g in findings if g.app == app]
    findings.sort(
        key=lambda pair: (-pair[0].age_minutes, pair[1].person_name)
    )
    total = len(findings)
    page = findings[offset:offset + limit] if limit is not None else findings[offset:]
    incidents = incident_context(db)
    out = [
        _finding_dict(finding, now=now, grant=grant, incident=incidents.get(grant.app))
        for finding, grant in page
    ]
    return {"total": total, "findings": out, "counts": counts}


@router.post("/findings/{finding_id}/acknowledge")
def acknowledge(
    finding_id: str,
    request: Request,
    body: AckRequest | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    finding, grant, incident = _finding_or_404(db, finding_id)
    _ensure_not_closed(finding)
    finding.status = "acknowledged"
    finding.acknowledged_at = utcnow()
    if body:
        finding.assignee = body.assignee or finding.assignee
        finding.note = body.note or finding.note
    record(
        db,
        "finding.acknowledge",
        actor=principal,
        target_type="finding",
        target_id=finding.id,
        detail={"assignee": finding.assignee, "note": finding.note},
        request=request,
    )
    db.commit()
    return _finding_dict(finding, grant=grant, incident=incident)


@router.post("/findings/{finding_id}/mute")
def mute(
    finding_id: str,
    body: MuteRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    finding, grant, incident = _finding_or_404(db, finding_id)
    _ensure_not_closed(finding)
    finding.status = "muted"
    finding.muted_until = utcnow() + timedelta(minutes=body.minutes)
    if body.note:
        finding.note = body.note
    record(
        db,
        "finding.mute",
        actor=principal,
        target_type="finding",
        target_id=finding.id,
        detail={"minutes": body.minutes, "note": finding.note},
        request=request,
    )
    db.commit()
    return _finding_dict(finding, grant=grant, incident=incident)


@router.post("/findings/{finding_id}/assign")
def assign(
    finding_id: str,
    body: AssignRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    finding, grant, incident = _finding_or_404(db, finding_id)
    _ensure_not_closed(finding)
    finding.assignee = body.assignee
    record(
        db,
        "finding.assign",
        actor=principal,
        target_type="finding",
        target_id=finding.id,
        detail={"assignee": finding.assignee},
        request=request,
    )
    db.commit()
    return _finding_dict(finding, grant=grant, incident=incident)


@router.post("/findings/{finding_id}/reopen")
def reopen(
    finding_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("findings:write")),
) -> dict[str, Any]:
    finding, grant, incident = _finding_or_404(db, finding_id)
    _ensure_not_closed(finding)
    finding.status = "open"
    finding.acknowledged_at = None
    finding.muted_until = None
    record(
        db,
        "finding.reopen",
        actor=principal,
        target_type="finding",
        target_id=finding.id,
        detail={},
        request=request,
    )
    db.commit()
    return _finding_dict(finding, grant=grant, incident=incident)


@router.get("/incidents")
def list_incidents(
    db: Session = Depends(get_db),
    app: str | None = None,
    state: str = "all",
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    stmt = select(VendorIncident)
    if app:
        stmt = stmt.where(VendorIncident.app == app)
    if state != "all":
        stmt = stmt.where(VendorIncident.state == state)
    rows = db.scalars(
        stmt.order_by(VendorIncident.started_at.desc().nulls_last()).limit(100)
    ).all()
    return {
        "total": len(rows),
        "incidents": [
            incident_dict(row) | {
                "external_id": row.external_id,
                "detail": row.detail,
                "resolved_at": row.resolved_at,
                "last_seen": row.last_seen,
            }
            for row in rows
        ],
    }


@router.get("/runs")
def list_runs(
    db: Session = Depends(get_db),
    limit: int = Query(20, ge=1, le=100),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    rows = db.scalars(select(ReconcileRun).order_by(ReconcileRun.started_at.desc()).limit(limit)).all()
    return {
        "runs": [
            {
                "id": r.id,
                "scope": r.scope,
                "status": r.status,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "grants": r.grants,
                "findings": r.findings,
                "error": r.error,
            }
            for r in rows
        ]
    }


@router.post("/reconcile")
def run_reconcile(
    request: Request,
    db: Session = Depends(get_db),
    scope: str = Query("full", pattern="^(fast|medium|full)$"),
    from_inventory: bool = Query(False),
    app: str | None = Query(None),
    person_id: str | None = Query(None),
    principal: Principal = Depends(require_write("reconcile:run")),
) -> dict[str, Any]:
    try:
        from .inventory_db import evaluate_from_inventory, sync_world_to_inventory

        spec = get_spec(db)
        if from_inventory:
            summary = evaluate_from_inventory(db, spec, scope=scope)
        elif app is not None or person_id is not None:
            from .connector_store import world_for

            world = world_for(db)
            if world is None:
                raise HTTPException(status_code=409,
                                    detail="No integration is set up. Add one in Settings > Integrations.")
            sync_world_to_inventory(
                db,
                spec,
                world,
                scope=scope,
                apps={app} if app else None,
                person_ids={person_id} if person_id else None,
            )
            db.commit()
            summary = evaluate_from_inventory(db, spec, scope=scope)
        else:
            from .connector_store import world_for

            world = world_for(db)
            if world is None:
                raise HTTPException(status_code=409,
                                    detail="No integration is set up. Add one in Settings > Integrations.")
            summary = reconcile(db, spec, world, scope=scope)
    except Exception:
        db.rollback()
        raise
    finally:
        from .staleness import run_watchdog

        run_watchdog(db)
    record(
        db,
        "reconcile.run",
        actor=principal,
        target_type="reconcile_run",
        target_id=summary.run_id,
        detail={
            "scope": summary.scope,
            "status": summary.status,
            "grants": summary.grants,
            "open_findings": summary.open_findings,
            "from_inventory": from_inventory,
            "app": app,
            "person_id": person_id,
        },
        request=request,
    )
    db.commit()
    return {
        "run_id": summary.run_id,
        "scope": summary.scope,
        "status": summary.status,
        "grants": summary.grants,
        "open_findings": summary.open_findings,
    }


# GET /api/v1/spec lives in spec_api.py with the versioned spec routes.
