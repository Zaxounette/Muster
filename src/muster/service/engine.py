from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..changes import ingest_changes, recheck_apps
from ..config import settings
from ..connectors.base import NON_VERDICT_KINDS, RAW_LIMIT, World
from ..directory import account_exit_results, refresh_directory, unmanaged_results
from ..evaluate import (
    CONFIG,
    UNEXPLAINED,
    GrantResult,
    HopResult,
    config_results,
    evaluate,
    evaluate_exits,
    evaluate_revocations,
    unexplained_results,
)
from ..gaps import GapRecorder
from ..history import HistoryRecorder
from ..history import prune as prune_history
from ..leavers import collect_leavers, collect_movers
from ..models import (
    ACCESS_LIFECYCLES,
    RISK_LIFECYCLES,
    Finding,
    Grant,
    HopState,
    ReconcileRun,
    Risk,
    RiskStep,
    utcnow,
)
from ..outages import attribute_outages
from ..push_deferral import deferred_targets
from ..pushfail import active_person_push_failures, active_push_failures, apply_push_failures
from ..redaction import redact
from ..spec import Spec
from .helpers import (
    SCOPES,
    ReconcileSummary,
    _active_emails,
    _advance_watermark,
    _app_active_emails,
    _config_issues,
    _mover_emails,
    _next_status,
    _phase_for,
    _record_health,
    _run_id,
    _store_risk,
    _watermark_time,
    finding_id,
    kind_for,
    root_group_id,
    severity_for,
)

log = logging.getLogger("muster.service")


def reconcile(
    session: Session,
    spec: Spec,
    world: World,
    scope: str = "full",
) -> ReconcileSummary:
    """One pass over a cadence tier."""
    if scope not in SCOPES:
        raise ValueError(f"unknown scope: {scope}")
    apps = SCOPES[scope]

    run = ReconcileRun(id=_run_id(), scope=scope, status="running")
    run_id = run.id
    session.add(run)
    session.flush()

    try:
        try:
            with session.begin_nested():
                ingest_changes(session, world, spec.tenant)
        except Exception:
            log.exception("change ingestion failed")
        if apps is not None:
            try:
                extra = recheck_apps(session, spec.tenant, _watermark_time(session, f"reconcile:{scope}")
                                     or _watermark_time(session, "reconcile:full"), utcnow()) - set(apps)
            except Exception:
                log.exception("recheck selection failed")
                extra = set()
            if extra:
                log.info("pass %s also checks %s again after recent changes", scope, ", ".join(sorted(extra)))
                apps = set(apps) | extra
        skip_targets: set[tuple[str, str, str]] | None = None
        if apps is not None:
            tier_interval = settings.tier_fast_seconds if scope == "fast" else settings.tier_medium_seconds
            candidates = [(t.app, t.path, t.group) for b in spec.baselines for t in b.grants if t.app in apps]
            skip_targets = deferred_targets(
                session, scope=scope, targets=candidates, interval_seconds=tier_interval, now=utcnow(),
            ) or None
        results = evaluate(spec, world, apps=apps, usage_days=settings.usage_days, skip_targets=skip_targets)
        now = utcnow()
        try:
            results = apply_push_failures(results, active_push_failures(session, spec.tenant, now),
                                          active_person_push_failures(session, spec.tenant, now))
        except Exception:
            log.exception("push failure correlation failed")
        if apps is None:
            try:
                with session.begin_nested():
                    refresh_directory(session, world, spec.tenant, now)
            except Exception:
                log.exception("people directory refresh failed")
        joiner_ids = {r.id for r in results}
        leavers = collect_leavers(session, spec, world, now)
        exits = evaluate_exits(spec, world, leavers, now, apps=apps)
        exits += account_exit_results(session, spec, leavers, now, apps=apps)
        unmanaged = unmanaged_results(session, spec, now, apps=apps, world=world)
        integrity: list[GrantResult] = []
        keep_config: set[str] = set()
        if apps is None:
            try:
                integrity += unexplained_results(spec, world)
            except Exception:
                log.exception("unexplained members check failed")
            integrity_issues, failed, unread = _config_issues(
                spec, world, _active_emails(session, spec.tenant),
                app_active_emails=_app_active_emails(session, spec.tenant),
                mover_emails=_mover_emails(session, spec.tenant),
            )
            try:
                from ..evaluate import attribute_missing_issues, downstream_extra_issues, unused_grant_issues
                from ..identity import (
                    admin_issues,
                    config_unread_issues,
                    join_issues,
                    privilege_unread_issues,
                    rehire_inherited_access_issues,
                    unprovisioned_issues,
                )

                integrity_issues += join_issues(session, spec.tenant)
                integrity_issues += admin_issues(session, spec.tenant)
                integrity_issues += rehire_inherited_access_issues(session, spec.tenant, spec)
                integrity_issues += privilege_unread_issues(world)
                integrity_issues += config_unread_issues(unread)
                integrity_issues += downstream_extra_issues(spec, world)
                integrity_issues += attribute_missing_issues(spec, world)
                integrity_issues += unused_grant_issues(results)
                integrity_issues += rehire_inherited_access_issues(session, spec.tenant, spec)
                unprov_issues, unprov_acct_limits, unprov_app_limits = unprovisioned_issues(
                    session, spec.tenant, world
                )
                integrity_issues += unprov_issues
                if unprov_acct_limits or unprov_app_limits:
                    results = [
                        replace(
                            r,
                            hops=r.hops + (HopResult(
                                "evidence", "App provisioning", "ok",
                                "app user assignment is not provisioned or unreadable",
                                "IdP app users",
                                proof_limit=(unprov_acct_limits.get((r.app, r.person_email))
                                             or unprov_app_limits.get(r.app)),
                            ),),
                        )
                        if (r.app, r.person_email) in unprov_acct_limits or r.app in unprov_app_limits
                        else r
                        for r in results
                    ]
            except Exception:
                log.exception("identity join check failed")
            integrity += config_results(spec, world, integrity_issues)
            keep_prefixes = [f"{spec.tenant}:config:{pid}:" for pid in failed] + [
                f"{spec.tenant}:config:{pid}:{code}:"
                for pid, parts in unread.items() for part in parts for code in part.codes
            ]
            if keep_prefixes:
                keep_config = {
                    rid for (rid,) in session.execute(select(Risk.id).where(
                        Risk.tenant == spec.tenant, Risk.source == CONFIG)).all()
                    if any(rid.startswith(prefix) for prefix in keep_prefixes)
                }
        movers = collect_movers(session, spec, world, now, results, apps=apps)
        revocations = evaluate_revocations(spec, world, movers, now)
        results = results + [r for r in exits + revocations + unmanaged + integrity if r.id not in joiner_ids]
        keep_ids = {r.id for r in results} | keep_config

        tenant_grants = session.execute(
            select(Grant.id, Grant.app, Grant.lifecycle).where(Grant.tenant == spec.tenant,
                                                               Grant.lifecycle != "connector")
        ).all()
        tenant_grant_ids = {grant_id for grant_id, _, _ in tenant_grants}
        stale = {
            grant_id for grant_id, app, lifecycle in tenant_grants
            if apps is None or (app in apps and lifecycle not in (UNEXPLAINED, CONFIG))
        } - keep_ids
        if stale:
            session.execute(delete(HopState).where(HopState.grant_id.in_(stale)))
            session.execute(delete(Grant).where(Grant.id.in_(stale)))
        tenant_risks = session.execute(
            select(Risk.id, Risk.app, Risk.source).where(Risk.tenant == spec.tenant, Risk.source != "connector")
        ).all()
        stale_risks = {
            rid for rid, app, source in tenant_risks
            if apps is None or (source == "unmanaged" and app in apps)
        } - keep_ids
        if stale_risks:
            session.execute(delete(RiskStep).where(RiskStep.risk_id.in_(stale_risks)))
            session.execute(delete(Risk).where(Risk.id.in_(stale_risks)))

        history = HistoryRecorder(session, spec.tenant, run_id, now)
        history.withdraw(stale)

        known_grants = tenant_grant_ids | keep_ids | {rid for rid, _, _ in tenant_risks}
        existing_findings = {
            f.id: f
            for f in session.scalars(select(Finding))
            if (f.grant_id or f.risk_id) in known_grants
        }
        active_ids: set[str] = set()
        gaps = GapRecorder(session, spec.tenant, now)

        from ..finding_types import disabled_checks

        checks_off = disabled_checks(session)
        for result in results:
            if checks_off and result.lifecycle in RISK_LIFECYCLES:
                check = ("unexplained_member" if result.lifecycle == UNEXPLAINED
                         else result.type_key.rsplit("|", 1)[-1] if result.type_key else None)
                if check in checks_off:
                    continue
            culprit = next(
                (
                    h for h in result.hops
                    if h.kind not in NON_VERDICT_KINDS and h.gap is None
                    and h.status in ("drift", "warn", "unk")
                ),
                None,
            )
            is_risk = result.lifecycle in RISK_LIFECYCLES
            if not is_risk:
                gaps.observe(result)
            phase = result.phase
            age = result.age_minutes
            finding: Finding | None = None

            if culprit is not None:
                fid = finding_id(result.id, culprit)
                active_ids.add(fid)
                finding = existing_findings.get(fid)

                if finding is None:
                    first_seen = now - timedelta(minutes=result.age_minutes)
                    age = result.age_minutes
                elif finding.status == "closed":
                    first_seen = now - timedelta(minutes=result.age_minutes)
                    age = result.age_minutes
                    finding.acknowledged_at = None
                    finding.muted_until = None
                else:
                    first_seen = finding.first_seen
                    age = max(result.age_minutes, int((now - first_seen).total_seconds() // 60))

                leaver = result.lifecycle == "leaver"
                mover = result.lifecycle == "mover"
                if result.result == "drifted" and result.lifecycle not in (UNEXPLAINED, CONFIG):
                    window = (spec.leaver_sla_minutes if leaver
                              else spec.mover_overlap_minutes if mover else spec.sla_minutes)
                    phase = _phase_for(age, window)

                if finding is None:
                    finding = Finding(id=fid, grant_id=None if is_risk else result.id,
                                      risk_id=result.id if is_risk else None, first_seen=first_seen)
                    session.add(finding)
                else:
                    finding.first_seen = first_seen
                finding.hop_kind = culprit.kind
                finding.hop_name = culprit.name
                finding.root_kind = culprit.caused_by or culprit.kind
                finding.group_id = root_group_id(spec.tenant, result, finding.root_kind)
                finding.kind = kind_for(result.region, phase, culprit)
                finding.severity = severity_for(result.region, phase, culprit)
                if leaver and culprit.status in ("drift", "warn"):
                    finding.kind = "retained_access"
                    finding.severity = "critical" if phase == "stuck" else "high"
                if result.lifecycle == "unmanaged":
                    finding.kind = "unmanaged_account"
                    finding.severity = "medium"
                if result.lifecycle == UNEXPLAINED:
                    finding.kind = "unexplained_member"
                    finding.severity = "medium"
                if result.lifecycle == CONFIG:
                    finding.kind = "directory_config"
                if result.severity:
                    finding.severity = result.severity
                if mover and culprit.status in ("drift", "warn"):
                    finding.kind = "stale_access"
                    finding.severity = "high" if phase == "stuck" else "medium"
                finding.computed_severity = finding.severity
                finding.type_id = (result.type_key.rsplit("|", 1)[-1] if result.type_key and result.lifecycle == CONFIG
                                   else "unexplained_member" if result.lifecycle == UNEXPLAINED else finding.kind)
                finding.age_minutes = age
                finding.last_seen = now
                finding.status = _next_status(finding, now)
                if finding.status != "closed":
                    finding.closed_at = None

            if is_risk:
                _store_risk(session, spec.tenant, result, finding, run_id, now)
                continue

            grant = session.get(Grant, result.id)
            if grant is None:
                grant = Grant(id=result.id, tenant=spec.tenant, baseline_id=result.baseline_id,
                              person_id=result.person_id, person_name=result.person_name,
                              app=result.app, group_name=result.group, chain=result.chain)
                session.add(grant)
            grant.result = result.result
            grant.person_email = result.person_email or grant.person_email
            grant.phase = phase
            grant.region = result.region
            grant.verification = result.verification
            grant.expected = result.expected
            grant.actual = result.actual
            grant.updated_at = now
            grant.last_run_id = run_id
            if grant.lifecycle != result.lifecycle or grant.lifecycle_since is None:
                grant.lifecycle_since = now
            grant.lifecycle = result.lifecycle
            history.observe(grant, result.hops)
            session.flush()

            session.execute(delete(HopState).where(HopState.grant_id == grant.id))
            for ordinal, hop in enumerate(result.hops, start=1):
                session.add(HopState(
                    grant_id=grant.id, ordinal=ordinal, kind=hop.kind, name=hop.name,
                    status=hop.status, detail=hop.detail, evidence=hop.evidence,
                    note=hop.note, caused_by=hop.caused_by, gap=hop.gap,
                    raw=redact(hop.raw, RAW_LIMIT) if hop.raw else None,
                    proof_limit=hop.proof_limit,
                ))

        tier_grant_ids = (keep_ids - keep_config) | stale | stale_risks
        for fid, finding in existing_findings.items():
            if finding.status == "closed":
                continue
            if (finding.grant_id or finding.risk_id) in tier_grant_ids and fid not in active_ids:
                finding.status = "closed"
                finding.last_seen = now
                finding.closed_at = now
        gaps.close_missing(tier_grant_ids)
        session.flush()

        open_count = (session.scalar(
            select(func.count()).select_from(Finding).join(Grant, Grant.id == Finding.grant_id)
            .where(Grant.tenant == spec.tenant, Finding.status != "closed")
        ) or 0) + (session.scalar(
            select(func.count()).select_from(Finding).join(Risk, Risk.id == Finding.risk_id)
            .where(Risk.tenant == spec.tenant, Finding.status != "closed")
        ) or 0)
        access_count = sum(1 for r in results if r.lifecycle in ACCESS_LIFECYCLES)

        run.status = "succeeded"
        run.finished_at = utcnow()
        run.grants = access_count
        run.findings = open_count

        try:
            with session.begin_nested():
                attribute_outages(session, spec.tenant, now)
        except Exception:
            log.exception("outage attribution failed")

        _advance_watermark(session, f"reconcile:{scope}", now)
        if scope == "full":
            prune_history(session, spec.tenant, settings.history_retention_days, now)

        _record_health(session, spec, world, now)

        session.commit()
        return ReconcileSummary(
            run_id=run_id, scope=scope, grants=access_count,
            open_findings=open_count, status="succeeded",
        )
    except Exception as exc:  # pragma: no cover - exercised via API failure path
        session.rollback()
        failed_run = session.get(ReconcileRun, run_id) or ReconcileRun(id=run_id)
        failed_run.scope = scope
        failed_run.status = "failed"
        failed_run.error = str(exc)
        failed_run.finished_at = utcnow()
        session.add(failed_run)
        _record_health(session, spec, world, failed_run.finished_at)
        session.commit()
        raise
