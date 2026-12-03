from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..connectors.base import RAW_LIMIT, World
from ..connectors.plugin import ConfigIssue
from ..evaluate import GrantResult, HopResult
from ..health import record_pass
from ..models import NO_BASELINE, Finding, Risk, RiskStep, Watermark, utcnow
from ..redaction import redact
from ..spec import Spec

log = logging.getLogger("muster.service")


class _Scopes(dict[str, set[str] | None]):
    """{tier: apps}: each plugin says which tier reads its apps; full reads all."""

    def __getitem__(self, scope: str) -> set[str] | None:
        if scope == "full":
            return None
        if scope in ("fast", "medium"):
            from ..connectors.plugin import tier_apps

            return tier_apps(scope)
        raise KeyError(scope)

    def __contains__(self, scope: object) -> bool:
        return scope in ("fast", "medium", "full")


SCOPES: dict[str, set[str] | None] = _Scopes()


@dataclass
class ReconcileSummary:
    run_id: str
    scope: str
    grants: int
    open_findings: int
    status: str


def finding_id(grant: str, hop: HopResult) -> str:
    """Content-addressed identity: the same problem keeps the same row."""
    return hashlib.sha256(f"{grant}|{hop.kind}".encode()).hexdigest()[:16]


def _config_issues(
    spec: Spec,
    world: World,
    active_emails: frozenset[str] = frozenset(),
    app_active_emails: Mapping[str, frozenset[str]] | None = None,
    mover_emails: frozenset[str] = frozenset(),
) -> tuple[list[tuple[str, ConfigIssue]], set[str], dict[str, list[Any]]]:
    """Issues from every plugin that audits its own configuration; the plugins that failed;
    and, per plugin, the parts whose read failed (#60, ``config_unread``)."""
    from ..connectors.plugin import ConfigAuditContext, discover_plugins

    audits = getattr(world, "config_audits", None)
    if not callable(audits):
        return [], set(), {}
    attributes: set[str] = set()
    for baseline in spec.baselines:
        attributes |= _when_attributes(baseline.when)
    context = ConfigAuditContext(
        attributes=frozenset(attributes),
        groups=frozenset(t.group for b in spec.baselines for t in b.grants),
        grants=frozenset((t.app, t.path, t.group) for b in spec.baselines for t in b.grants),
        scopes=frozenset(t.scope for b in spec.baselines for t in b.grants if t.scope),
        active_emails=active_emails,
        target_bindings=frozenset((t.app, t.path, t.scope or "", t.binding or "")
                                  for b in spec.baselines for t in b.grants),
        app_active_emails=dict(app_active_emails or {}),
        expected_ous=frozenset((t.group, t.expected_ou)
                               for b in spec.baselines for t in b.grants
                               if t.app == "workspace" and t.expected_ou),
        mover_emails=mover_emails,
    )
    issues: list[tuple[str, ConfigIssue]] = []
    failed: set[str] = set()
    unread: dict[str, list[Any]] = {}
    specs = discover_plugins()
    for plugin_id, plugin in audits():
        declared = set(getattr(specs.get(plugin_id), "finding_types", ()))
        try:
            found = plugin.config_issues(context)
        except Exception as exc:  # noqa: BLE001 - keep the last findings; never fail a pass
            log.warning("configuration check of %s failed: %s", plugin_id, exc)
            failed.add(plugin_id)
            continue
        report = getattr(plugin, "config_unread", None)
        parts = list(report()) if callable(report) else []
        if parts:
            unread[plugin_id] = parts
        for issue in found:
            if issue.code not in declared:
                log.warning("plugin %s reported finding type %s, which it does not declare", plugin_id, issue.code)
                continue
            issues.append((plugin_id, issue))
    return issues, failed, unread


def _active_emails(session: Session, tenant: str) -> frozenset[str]:
    """S9: emails of the active IdP people, from the directory this pass refreshed."""
    from ..models import DirectoryAccount

    return frozenset(e for (e,) in session.execute(select(DirectoryAccount.email).where(
        DirectoryAccount.tenant == tenant, DirectoryAccount.app == "idp", DirectoryAccount.status == "active")) if e)


def _app_active_emails(session: Session, tenant: str) -> dict[str, frozenset[str]]:
    """#214: active downstream app account emails keyed by app."""
    from ..models import DirectoryAccount

    by_app: dict[str, set[str]] = {}
    rows = session.execute(select(DirectoryAccount.app, DirectoryAccount.email).where(
        DirectoryAccount.tenant == tenant, DirectoryAccount.app != "idp", DirectoryAccount.status == "active"))
    for app, email in rows:
        if app and email:
            by_app.setdefault(app, set()).add(email)
    return {app: frozenset(emails) for app, emails in by_app.items()}


def _mover_emails(session: Session, tenant: str) -> frozenset[str]:
    """#219: emails of active movers (active grants awaiting revocation after role change)."""
    from sqlalchemy import or_

    from ..models import Grant

    return frozenset(e for (e,) in session.execute(select(Grant.person_email).where(
        Grant.tenant == tenant,
        or_(
            Grant.lifecycle == "mover",
            (Grant.lifecycle == "active") & (Grant.expected == "removed"),
        ),
    )) if e)


def _when_attributes(when: str) -> set[str]:
    """Attribute names that a `when` expression reads."""
    from ..spec import when_attributes

    return when_attributes(when)


IDP_ROOT_HOPS = frozenset({"push", "rule", "idp_group", "idp_profile"})


def root_group_id(tenant: str, result: GrantResult, root_kind: str) -> str:
    """Stable id for one test: baseline-agnostic, lifecycle-agnostic, and phase/region-agnostic."""
    if result.type_key:
        key = f"{tenant}|type|{result.type_key}"
        return "rc-" + hashlib.sha256(key.encode()).hexdigest()[:16]
    displayed_app = "idp" if root_kind in IDP_ROOT_HOPS else result.app
    no_baseline = "no-baseline" if result.baseline_id == "no-baseline" else ""
    key = f"{tenant}|{displayed_app}|{root_kind}|{no_baseline}"
    return "rc-" + hashlib.sha256(key.encode()).hexdigest()[:16]


def legacy_group_id_candidates(
    tenant: str,
    displayed_app: str,
    root_kind: str,
    region: str | None = None,
    type_key: str | None = None,
    no_baseline: str = "",
) -> set[str]:
    """Legacy pre-unified rc-* hashes so bookmarked/open tabs resolve."""
    out: set[str] = set()
    regions = {region or "", "", "systemic", "config", "out-of-band"}
    for lc in ("active", "mover", "leaver", "config", "unexplained", "unmanaged", "connector"):
        if type_key:
            out.add("rc-" + hashlib.sha256(f"{tenant}|type|{type_key}|{lc}".encode()).hexdigest()[:16])
        else:
            for reg in regions:
                out.add("rc-" + hashlib.sha256(f"{tenant}|{displayed_app}|{root_kind}|{lc}|{reg}|{no_baseline}".encode()).hexdigest()[:16])
                out.add("rc-" + hashlib.sha256(f"{tenant}|{displayed_app}|{root_kind}|{reg}|{no_baseline}".encode()).hexdigest()[:16])
    return out


def severity_for(region: str | None, phase: str | None, hop: HopResult) -> str:
    if hop.status == "unk":
        return "low"
    if hop.status == "warn":
        return "medium"
    if region == "systemic" and phase == "stuck":
        return "critical"
    return "high"


def kind_for(region: str | None, phase: str | None, hop: HopResult) -> str:
    if hop.status == "unk":
        return "config"
    if region in ("systemic", "config", "out-of-band"):
        return region
    return phase or "stuck"


def _store_risk(session: Session, tenant: str, result: GrantResult, finding: Finding | None, run_id: str,
                now: datetime) -> None:
    """M1: a check's result is a risk, never a grant: store it and what the check read."""
    risk = session.get(Risk, result.id)
    if risk is None:
        risk = Risk(id=result.id, tenant=tenant, first_seen=now)
        session.add(risk)
    risk.source = result.lifecycle
    risk.type_id = (finding.type_id if finding is not None
                    else (result.type_key or "").rsplit("|", 1)[-1] or None)
    risk.app = result.app
    risk.label = (result.chain or "")[:80]
    risk.group_name = result.group or ""
    risk.person_id = result.person_id
    risk.person_name = result.person_name
    risk.person_email = result.person_email or risk.person_email
    risk.baseline_id = "" if result.baseline_id == NO_BASELINE else result.baseline_id
    risk.expected = (result.expected or "")[:200]
    risk.actual = (result.actual or "")[:200]
    risk.updated_at = now
    risk.last_run_id = run_id
    session.flush()
    session.execute(delete(RiskStep).where(RiskStep.risk_id == risk.id))
    for ordinal, hop in enumerate(result.hops, start=1):
        session.add(RiskStep(
            risk_id=risk.id, ordinal=ordinal, kind=hop.kind, name=hop.name, status=hop.status,
            detail=hop.detail, evidence=hop.evidence, note=hop.note, caused_by=hop.caused_by, gap=hop.gap,
            raw=redact(hop.raw, RAW_LIMIT) if hop.raw else None, proof_limit=hop.proof_limit,
        ))


def _phase_for(age_minutes: int, sla_minutes: int) -> str:
    return "transient" if age_minutes < sla_minutes else "stuck"


def _record_health(session: Session, spec: Spec, world: World, when: datetime) -> None:
    drain = getattr(world, "drain_health", None)
    if callable(drain):
        record_pass(session, spec.tenant, drain(), when)


def _next_status(finding: Finding, now: datetime) -> str:
    """Acknowledgements and mutes survive reconciles; mutes expire on their own."""
    if finding.status == "accepted":
        return "accepted"
    if finding.status == "acknowledged":
        return "acknowledged"
    if finding.status == "muted":
        if finding.muted_until is None or finding.muted_until > now:
            return "muted"
        return "open"
    return "open"


def _watermark_time(session: Session, key: str) -> datetime | None:
    mark = session.get(Watermark, key)
    if mark is None:
        return None
    try:
        return datetime.fromisoformat(mark.cursor)
    except ValueError:
        return None


def _advance_watermark(session: Session, key: str, when: datetime) -> None:
    watermark = session.get(Watermark, key)
    if watermark is None:
        session.add(Watermark(key=key, cursor=when.isoformat()))
    else:
        watermark.cursor = when.isoformat()
        watermark.updated_at = when


def _run_id() -> str:
    return f"run-{utcnow().strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3)}"
