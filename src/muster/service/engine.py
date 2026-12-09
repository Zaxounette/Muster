from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, text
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
    parse_grant_id,
    unexplained_results,
)
from ..gaps import GapRecorder
from ..history import HistoryRecorder
from ..history import prune as prune_history
from ..inventory_db import InventoryDbWorld, sync_world_to_inventory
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
    sla_minutes_for,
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
)

log = logging.getLogger("muster.service")

_reconcile_lock = threading.Lock()
_DELETE_CHUNK_SIZE = 500


def _chunks(items: Iterable[str], size: int = _DELETE_CHUNK_SIZE) -> Iterator[list[str]]:
    buf: list[str] = []
    for item in items:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def _advisory_lock_key(tenant: str) -> int:
    digest = hashlib.sha256(f"muster:reconcile:{tenant}".encode()).digest()[:8]
    return int.from_bytes(digest, "big", signed=True)


def _is_postgres(session: Session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _acquire_pg_advisory_lock(session: Session, key: int) -> tuple[bool, Any]:
    """Acquire a session-level PostgreSQL advisory lock on a dedicated connection.

    Using a dedicated AUTOCOMMIT connection ensures the lock is always acquired
    and released on the exact same PostgreSQL backend session, regardless of
    commits or rollbacks on the caller's ORM session.
    """
    if not _is_postgres(session):
        return True, None
    bind = session.get_bind()
    conn = bind.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    try:
        acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar())
    except Exception:
        conn.close()
        raise
    if not acquired:
        conn.close()
        return False, None
    return True, conn


def _release_pg_advisory_lock(conn: Any, key: int) -> None:
    if conn is None:
        return
    try:
        conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    except Exception:
        log.exception("failed to release postgres advisory lock")
    finally:
        conn.close()


def reconcile(
    session: Session,
    spec: Spec,
    world: World,
    scope: str = "full",
) -> ReconcileSummary:
    """One pass over a cadence tier."""
    if scope not in SCOPES:
        raise ValueError(f"unknown scope: {scope}")
    if not _reconcile_lock.acquire(blocking=False):
        log.info("reconcile %s skipped: another pass is already running in this process", scope)
        return ReconcileSummary(
            run_id="", scope=scope, grants=0, open_findings=0, status="skipped",
        )
    lock_key = _advisory_lock_key(spec.tenant)
    pg_lock_conn: Any = None
    try:
        acquired, pg_lock_conn = _acquire_pg_advisory_lock(session, lock_key)
        if not acquired:
            log.info("reconcile %s skipped: another worker holds the advisory lock", scope)
            return ReconcileSummary(
                run_id="", scope=scope, grants=0, open_findings=0, status="skipped",
            )
        return _reconcile_locked(session, spec, world, scope)
    finally:
        if pg_lock_conn is not None:
            _release_pg_advisory_lock(pg_lock_conn, lock_key)
        _reconcile_lock.release()


def _reconcile_locked(
    session: Session,
    spec: Spec,
    world: World,
    scope: str,
) -> ReconcileSummary:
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
                pending_apps = {
                    a
                    for (a,) in session.execute(
                        select(Grant.app).where(Grant.tenant == spec.tenant, Grant.phase == "transient").distinct()
                    ).all()
                    if a
                }
                extra = (
                    recheck_apps(
                        session,
                        spec.tenant,
                        _watermark_time(session, f"reconcile:{scope}") or _watermark_time(session, "reconcile:full"),
                        utcnow(),
                    )
                    | pending_apps
                ) - set(apps)
            except Exception:
                log.exception("recheck selection failed")
                extra = set()
            if extra:
                log.info("pass %s also checks %s again after recent changes or pending SLAs", scope, ", ".join(sorted(extra)))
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
        if not isinstance(world, InventoryDbWorld):
            try:
                with session.begin_nested():
                    sync_world_to_inventory(
                        session,
                        spec,
                        world,
                        scope=scope,
                        apps=apps,
                        skip_targets=skip_targets,
                        sync_run_id=run_id,
                        now=now,
                    )
            except Exception:
                log.exception("inventory db sync failed")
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
            unexplained_failed = False
            try:
                integrity += unexplained_results(spec, world)
            except Exception:
                log.exception("unexplained members check failed")
                unexplained_failed = True
            integrity_issues, failed, unread = _config_issues(
                spec, world, _active_emails(session, spec.tenant),
                app_active_emails=_app_active_emails(session, spec.tenant),
                mover_emails=_mover_emails(session, spec.tenant),
            )
            from ..connectors.plugin import ConfigIssue
            from ..evaluate import attribute_missing_issues, downstream_extra_issues, unused_grant_issues
            from ..identity import (
                admin_issues,
                config_unread_issues,
                join_issues,
                privilege_unread_issues,
                rehire_inherited_access_issues,
                ungoverned_group_membership_issues,
                unprovisioned_issues,
            )

            failed_check_types: set[str] = set()
            check_specs: tuple[tuple[str, Callable[[], list[tuple[str, ConfigIssue]]], tuple[str, ...]], ...] = (
                (
                    "join_issues",
                    lambda: join_issues(session, spec.tenant),
                    (
                        "email_mismatch",
                        "duplicate_app_accounts",
                        "duplicate_people",
                        "placeholder_email",
                        "subaddress_leaver_shadow",
                        "dormant_active_account",
                    ),
                ),
                ("admin_issues", lambda: admin_issues(session, spec.tenant), ("admin_role",)),
                (
                    "rehire_inherited_access_issues",
                    lambda: rehire_inherited_access_issues(session, spec.tenant, spec),
                    ("rehire_inherited_access",),
                ),
                (
                    "ungoverned_group_membership_issues",
                    lambda: ungoverned_group_membership_issues(session, spec.tenant, spec),
                    ("ungoverned_group_membership",),
                ),
                ("privilege_unread_issues", lambda: privilege_unread_issues(world), ("admin_role_not_read",)),
                ("config_unread_issues", lambda: config_unread_issues(unread), ("config_not_read",)),
                ("downstream_extra_issues", lambda: downstream_extra_issues(spec, world), ("extra_app_member",)),
                ("attribute_missing_issues", lambda: attribute_missing_issues(spec, world), ("attribute_missing",)),
                ("unused_grant_issues", lambda: unused_grant_issues(results), ("unused_grant",)),
            )
            for check_name, check_fn, check_codes in check_specs:
                try:
                    integrity_issues += check_fn()
                except Exception:
                    log.exception("integrity check %s failed", check_name)
                    failed_check_types.update(check_codes)

            try:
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
                log.exception("integrity check unprovisioned_issues failed")
                failed_check_types.add("unprovisioned_account")

            if settings.custom_checks_dir:
                try:
                    from pathlib import Path

                    from ..rego.engine import RegoEngine, build_inventory_input

                    custom_engine = RegoEngine((Path(settings.custom_checks_dir),))
                    if custom_engine.checks:
                        custom_inv = build_inventory_input(spec, world, results, session)
                        integrity_issues += [
                            ("custom", issue) for issue in custom_engine.evaluate(custom_inv)
                        ]
                except Exception:
                    log.exception("custom OPA/Rego checks failed")

            integrity += config_results(spec, world, integrity_issues)
            keep_prefixes = [f"{spec.tenant}:config:{pid}:" for pid in failed] + [
                f"{spec.tenant}:config:{pid}:{code}:"
                for pid, parts in unread.items() for part in parts for code in part.codes
            ]
            if keep_prefixes:
                keep_config |= {
                    rid for (rid,) in session.execute(select(Risk.id).where(
                        Risk.tenant == spec.tenant, Risk.source == CONFIG)).all()
                    if any(rid.startswith(prefix) for prefix in keep_prefixes)
                }
            if failed_check_types:
                keep_config |= {
                    rid for (rid,) in session.execute(select(Risk.id).where(
                        Risk.tenant == spec.tenant,
                        Risk.source == CONFIG,
                        Risk.type_id.in_(failed_check_types),
                    )).all()
                }
            if unexplained_failed:
                keep_config |= {
                    rid for (rid,) in session.execute(select(Risk.id).where(
                        Risk.tenant == spec.tenant,
                        Risk.source == UNEXPLAINED,
                    )).all()
                }
        movers = collect_movers(session, spec, world, now, results, apps=apps)
        revocations = evaluate_revocations(spec, world, movers, now)
        results = results + [r for r in exits + revocations + unmanaged + integrity if r.id not in joiner_ids]

        tenant_grants = session.execute(
            select(Grant.id, Grant.app, Grant.lifecycle, Grant.group_name).where(
                Grant.tenant == spec.tenant, Grant.lifecycle != "connector"
            )
        ).all()
        deferred_grant_ids: set[str] = set()
        if skip_targets:
            for gid, g_app, g_lifecycle, g_group in tenant_grants:
                if g_lifecycle in (UNEXPLAINED, CONFIG):
                    continue
                _, parsed_app, parsed_path, parsed_group, _, _ = parse_grant_id(gid)
                if (parsed_app or g_app, parsed_path, parsed_group or g_group) in skip_targets:
                    deferred_grant_ids.add(gid)

        keep_preserved = keep_config | deferred_grant_ids
        keep_ids = {r.id for r in results} | keep_preserved

        tenant_grant_ids = {grant_id for grant_id, _, _, _ in tenant_grants}
        stale = {
            grant_id for grant_id, app, lifecycle, _ in tenant_grants
            if apps is None or (app in apps and lifecycle not in (UNEXPLAINED, CONFIG))
        } - keep_ids
        if stale:
            for chunk in _chunks(stale):
                session.execute(delete(HopState).where(HopState.grant_id.in_(chunk)))
                session.execute(delete(Grant).where(Grant.id.in_(chunk)))
        tenant_risks = session.execute(
            select(Risk.id, Risk.app, Risk.source).where(Risk.tenant == spec.tenant, Risk.source != "connector")
        ).all()
        stale_risks = {
            rid for rid, app, source in tenant_risks
            if apps is None or (source == "unmanaged" and app in apps)
        } - keep_ids
        if stale_risks:
            for chunk in _chunks(stale_risks):
                session.execute(delete(RiskStep).where(RiskStep.risk_id.in_(chunk)))
                session.execute(delete(Risk).where(Risk.id.in_(chunk)))

        history = HistoryRecorder(session, spec.tenant, run_id, now)
        history.withdraw(stale)

        known_grants = tenant_grant_ids | keep_ids | {rid for rid, _, _ in tenant_risks}
        existing_findings = {
            f.id: f
            for f in session.scalars(select(Finding).where(Finding.tenant == spec.tenant))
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
                mover = result.lifecycle == "mover" or (
                    result.lifecycle == "active" and result.expected == "removed"
                )
                if result.result == "drifted" and result.lifecycle not in (UNEXPLAINED, CONFIG):
                    root_step = culprit.caused_by or culprit.kind
                    window = sla_minutes_for(
                        result.lifecycle,
                        spec,
                        app=result.app,
                        step=root_step,
                    )
                    phase = _phase_for(age, window) if window is not None else "stuck"

                if finding is None:
                    finding = Finding(id=fid, tenant=spec.tenant, grant_id=None if is_risk else result.id,
                                      risk_id=result.id if is_risk else None, first_seen=first_seen)
                    session.add(finding)
                else:
                    finding.tenant = spec.tenant
                    finding.first_seen = first_seen
                finding.hop_kind = culprit.kind
                finding.hop_name = culprit.name
                finding.root_kind = culprit.caused_by or culprit.kind
                finding.group_id = root_group_id(spec.tenant, result, finding.root_kind)
                finding.kind = kind_for(result.region, phase, culprit)
                if leaver and culprit.status in ("drift", "warn"):
                    finding.kind = "retained_access"
                if result.lifecycle == "unmanaged":
                    finding.kind = "unmanaged_account"
                if result.lifecycle == UNEXPLAINED:
                    finding.kind = "unexplained_member"
                if result.lifecycle == CONFIG:
                    finding.kind = "directory_config"
                if mover and culprit.status in ("drift", "warn"):
                    finding.kind = "stale_access"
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
            if (
                grant.lifecycle != result.lifecycle
                or (grant.expected == "removed") != (result.expected == "removed")
                or grant.lifecycle_since is None
            ):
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

        tier_grant_ids = (keep_ids - keep_preserved) | stale | stale_risks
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

        try:
            from ..groups.detail import record_run_evidence_snapshots

            observed_by_app = world.observed_at_by_app() if isinstance(world, InventoryDbWorld) else None
            with session.begin_nested():
                record_run_evidence_snapshots(
                    session,
                    spec,
                    run_id,
                    scope,
                    run.finished_at,
                    observed_at_by_app=observed_by_app,
                )
        except Exception:
            log.exception("run evidence snapshot failed")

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
        failed_run.error = redact(str(exc))
        failed_run.finished_at = utcnow()
        session.add(failed_run)
        _record_health(session, spec, world, failed_run.finished_at)
        session.commit()
        raise
