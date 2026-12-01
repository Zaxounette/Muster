"""Connector staleness: a connector with no successful read is a root cause.

A watchdog, not part of the pass. It runs after every scheduled or manual pass,
also when the pass failed: a failed directory read fails the whole pass, and
that is exactly when a silent connector would otherwise look like "nothing
changed". Vendor-neutral: it reads the stored per-plugin health and the people
directory watermarks.

Limit: when no pass runs at all (the process is down), nothing in the process
can report it. The health endpoint covers that case.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from typing import TypedDict

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import settings
from .connectors.plugin import DIRECTORY, PluginSpec, discover_plugins, selected_ids
from .models import ConnectorHealth, Finding, Grant, Risk, RiskStep, Watermark, utcnow
from .wording import idp_title

log = logging.getLogger(__name__)

LIFECYCLE = "connector"
KIND = "connector_stale"
ROOT_KIND = "connector_reads"



class _Hop(TypedDict):
    """One step of a connector's staleness risk, as RiskStep and Finding read it."""

    kind: str
    name: str
    status: str
    detail: str
    evidence: str
    note: str | None

def _ago(minutes: int) -> str:
    if minutes < 120:
        return f"{minutes} minutes"
    if minutes < 2880:
        return f"{minutes // 60} hours"
    return f"{minutes // 1440} days"


def _apps(spec: PluginSpec) -> set[str]:
    return {cap.removeprefix("app:") for cap in spec.provides if cap.startswith("app:")}


def check_staleness(session: Session, tenant: str | None = None, now: datetime | None = None) -> list[str]:
    """Open, update or close one finding per selected connector. Returns stale plugin ids."""
    tenant = tenant or settings.tenant
    now = now or utcnow()
    read_limit = max(1, settings.connector_stale_minutes)
    list_limit = max(read_limit, 2 * settings.tier_full_seconds // 60)
    plugins = discover_plugins()
    stale: list[str] = []
    for plugin_id in selected_ids(settings):
        spec = plugins.get(plugin_id)
        if spec is None:
            continue
        health = session.get(ConnectorHealth, (tenant, plugin_id))
        if health is None or health.last_pass_at is None:
            continue  # no pass has used this connector yet
        hops: list[_Hop] = []
        drift_age = 0

        # Reads made by the passes.
        apps = _apps(spec)
        depends = session.scalar(
            select(func.count()).select_from(Grant).where(
                Grant.tenant == tenant, Grant.lifecycle != LIFECYCLE,
                *([Grant.app.in_(apps)] if apps and DIRECTORY not in spec.provides else []),
            )
        ) or 0
        if health.last_success_at is None:
            reads_age = read_limit
            when = "no successful read yet"
        else:
            reads_age = int((now - health.last_success_at).total_seconds() // 60)
            when = f"last successful read {_ago(reads_age)} ago ({health.last_success_at:%Y-%m-%d %H:%M}Z)"
        reads_stale = health.last_success_at is None or reads_age >= read_limit
        hops.append({
            "kind": ROOT_KIND, "name": "Reads",
            "status": "drift" if reads_stale else "ok",
            "detail": when + (f" · {depends} grants show the state of that time" if reads_stale else ""),
            "evidence": "connector health"
                        + (f" · last error {health.last_error_at:%H:%M}Z" if health.last_error_at else ""),
            "note": (f"No read for {read_limit} minutes or more: the system cannot see changes in this tool. "
                     "Open Integrations, do a test read and look at the vendor status."
                     + (f" Last error: {health.last_error}" if health.last_error else "")) if reads_stale else None,
        })
        if reads_stale:
            drift_age = reads_age

        # The people directory's account list, when this plugin feeds it.
        marks = session.scalars(select(Watermark).where(
            Watermark.key.in_((f"accounts:{plugin_id}", f"accounts:{plugin_id}:idp")))).all()
        for mark in marks:
            try:
                read_at = datetime.fromisoformat(mark.cursor)
            except ValueError:
                continue
            age = int((now - read_at).total_seconds() // 60)
            list_stale = age >= list_limit
            label = f"{idp_title()} people list" if mark.key.endswith(":idp") else "Account list"
            hops.append({
                "kind": "account_list", "name": label,
                "status": "drift" if list_stale else "ok",
                "detail": f"last read {_ago(age)} ago ({read_at:%Y-%m-%d %H:%M}Z)",
                "evidence": "people directory",
                "note": "The people directory and its findings show the accounts of that time."
                        if list_stale else None,
            })
            if list_stale:
                drift_age = max(drift_age, age)

        grant_id = f"{tenant}:connector:{plugin_id}"
        fid = hashlib.sha256(f"{grant_id}|{ROOT_KIND}".encode()).hexdigest()[:16]
        finding = session.get(Finding, fid)
        if not any(h["status"] == "drift" for h in hops):
            # Fresh again: remove the risk (M1: a connection's read is a risk, not access).
            session.execute(delete(RiskStep).where(RiskStep.risk_id == grant_id))
            session.execute(delete(Risk).where(Risk.id == grant_id))
            if finding is not None and finding.status != "closed":
                finding.status = "closed"
                finding.last_seen = now
                finding.closed_at = now
            continue

        stale.append(plugin_id)
        label = spec.label or plugin_id
        risk = session.get(Risk, grant_id)
        if risk is None:
            risk = Risk(id=grant_id, tenant=tenant, source=LIFECYCLE, person_id=f"connector:{plugin_id}",
                        person_name=f"{label} connector", app=plugin_id, group_name="connector",
                        label=f"{label} connector", first_seen=now)
            session.add(risk)
        risk.type_id = KIND
        risk.expected = "a successful read"
        risk.actual = "no successful read"
        risk.updated_at = now
        session.flush()
        session.execute(delete(RiskStep).where(RiskStep.risk_id == grant_id))
        for ordinal, hop in enumerate(hops, start=1):
            session.add(RiskStep(risk_id=grant_id, ordinal=ordinal, kind=hop["kind"], name=hop["name"],
                                 status=hop["status"], detail=hop["detail"][:400], evidence=hop["evidence"],
                                 note=hop["note"], proof_limit="read_failed" if hop["status"] == "drift" else None))
        culprit = next(h for h in hops if h["status"] == "drift")
        if finding is None:
            finding = Finding(id=fid, tenant=tenant, risk_id=grant_id, first_seen=now - timedelta(minutes=drift_age))
            session.add(finding)
        elif finding.status == "closed":
            finding.first_seen = now - timedelta(minutes=drift_age)
            finding.acknowledged_at = None
            finding.muted_until = None
            finding.status = "open"
            finding.closed_at = None
        finding.tenant = tenant
        finding.hop_kind = culprit["kind"]
        finding.hop_name = culprit["name"]
        finding.root_kind = culprit["kind"]
        finding.group_id = "rc-" + hashlib.sha256(f"{tenant}|connector|{plugin_id}".encode()).hexdigest()[:16]
        finding.kind = KIND
        finding.severity = "high"
        finding.computed_severity = "high"
        finding.type_id = KIND
        finding.age_minutes = drift_age
        finding.last_seen = now
        if finding.status == "muted" and finding.muted_until and finding.muted_until <= now:
            finding.status = "open"
            finding.closed_at = None
    session.flush()
    return stale


def run_watchdog(session: Session) -> list[str]:
    """Check staleness and commit; never raises (a watchdog must not fail a pass)."""
    try:
        if not session.is_active:
            session.rollback()
        stale = check_staleness(session)
        session.commit()
        if stale:
            log.warning("connectors with no successful read: %s", ", ".join(stale))
        return stale
    except Exception:
        session.rollback()
        log.exception("connector staleness check failed")
        return []
