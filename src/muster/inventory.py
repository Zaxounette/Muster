"""Read-only connector inventory: what is configured, healthy and provable.

The inventory is a trust feature: it states exactly what each connector can and
cannot see, and why (plan, scope, missing optional token). It never returns a
setting value, only whether it is configured.

Everything vendor-specific comes from the plugin (PluginSpec.capabilities and
an optional ``test_read``); this module stays generic.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import datetime, timedelta
from importlib import metadata
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .api import get_spec
from .audit import record
from .config import Settings, settings
from .connector_store import can_encrypt, config_view, effective_settings
from .connectors.base import ConnectorError
from .connectors.plugin import (
    DIRECTORY,
    ENTRY_POINT_GROUP,
    PluginSpec,
    TestCheck,
    TestReadable,
    TestReadContext,
    TestReadResult,
    builtin_plugins,
    discover_plugins,
    instance_for,
    plugin_setting,
    selected_ids,
    setting_label,
)
from .db import get_db
from .health import get_or_create
from .models import ConnectorConfig, ConnectorHealth, VendorStatus, Watermark, utcnow
from .redaction import redact
from .scheduler import tier_intervals
from .security import Principal, require_permission, require_write
from .service import SCOPES
from .spec import Spec
from .timeutil import iso_z as _iso

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["connectors"])

TEST_COOLDOWN_SECONDS = 30
_STATE_RANK = {"error": 4, "unavailable": 3, "skipped": 2, "ok": 1}


# -- helpers -----------------------------------------------------------------




def _settings_view(spec: PluginSpec, eff: Settings | None = None) -> list[dict[str, Any]]:
    eff = eff or settings
    alternatives = dict(spec.setting_alternatives)
    rows = []
    for name, required in [(n, True) for n in spec.requires_settings] + [
        (n, False) for n in spec.optional_settings
    ]:
        configured = bool(plugin_setting(eff, name))
        if not configured and name in alternatives:
            configured = bool(plugin_setting(eff, alternatives[name]))
        rows.append({
            "name": f"MUSTER_{name.upper()}",
            "label": setting_label(spec, name),
            "required": required,
            "configured": configured,
        })
    return rows


def run_test(spec: PluginSpec, eff: Settings) -> dict[str, Any]:
    """Build the plugin with these settings and test-read it; redacted."""
    tenant_spec = get_spec()
    try:
        instance = instance_for(spec.id, eff)
    except ConnectorError as exc:
        result = TestReadResult(checks=(TestCheck("Build connector", "error", redact(str(exc), 300)),))
    except Exception as exc:
        log.warning("connector %s build failed during test_read: %s", spec.id, redact(str(exc)))
        result = TestReadResult(checks=(TestCheck("Build connector", "error", "connector could not be initialized"),))
    else:
        if isinstance(instance, TestReadable):
            try:
                result = instance.test_read(_context(spec, tenant_spec))
            except Exception as exc:
                log.warning("connector %s test_read failed: %s", spec.id, redact(str(exc)))
                result = TestReadResult(checks=(TestCheck("Test read", "error", "test read failed"),))
        else:
            result = TestReadResult(checks=(
                TestCheck("Test read", "skipped", "this plugin does not implement test_read"),
            ))
    result = TestReadResult(
        checks=tuple(TestCheck(c.name, c.state, redact(c.detail, 300), c.capability) for c in result.checks),
        granted_scopes=result.granted_scopes,
        missing_scopes=result.missing_scopes,
        rate_limit=result.rate_limit,
        credential_expires_at=result.credential_expires_at,
    )
    status_ = _test_status(result, spec)
    if all(c.state == "skipped" for c in result.checks):
        status_ = "unknown"
    return {"status": status_, **_result_dict(result)}


def _context(spec: PluginSpec, tenant_spec: Spec) -> TestReadContext:
    apps = spec.apps
    targets = [
        target
        for baseline in tenant_spec.baselines
        for target in baseline.grants
        if DIRECTORY in spec.provides or target.app in apps
    ]
    groups = list(dict.fromkeys(t.group for t in targets))
    scopes = list(dict.fromkeys(t.scope for t in targets if t.scope))
    return TestReadContext(groups=tuple(groups), resource_scopes=tuple(scopes))


def _test_status(result: TestReadResult, spec: PluginSpec) -> str:
    optional = {c.key for c in spec.capabilities if c.optional}
    checks = [c for c in result.checks if c.state != "skipped"]
    if not checks:
        return "unknown"
    errors = [c for c in checks if c.state == "error"]
    if errors and (len(errors) == len(checks) or any(c.capability == "credential" for c in errors)):
        return "error"
    if errors or any(c.state == "unavailable" and c.capability not in optional for c in checks):
        return "degraded"
    return "ok"


def _result_dict(result: TestReadResult) -> dict[str, Any]:
    data = asdict(result)
    data["credential_expires_at"] = _iso(result.credential_expires_at)
    return data


def _last_test(row: ConnectorHealth | None) -> dict[str, Any] | None:
    if row is None or row.last_test is None:
        return None
    try:
        body = json.loads(row.last_test)
    except ValueError:
        body = {"checks": []}
    return {
        "at": _iso(row.last_test_at),
        "status": row.last_test_status,
        "by": row.last_test_by,
        **body,
    }


def _capabilities(spec: PluginSpec, last_test: dict[str, Any] | None, enabled: bool) -> list[dict[str, Any]]:
    by_capability: dict[str, dict[str, Any]] = {}
    for check in (last_test or {}).get("checks", []):
        key = check.get("capability")
        if not key:
            continue
        current = by_capability.get(key)
        if current is None or _STATE_RANK.get(check["state"], 0) > _STATE_RANK.get(current["state"], 0):
            by_capability[key] = check
    rows = []
    for cap in spec.capabilities:
        check = by_capability.get(cap.key)
        if not enabled:
            state, detail = "not_enabled", ""
        elif check is None:
            state, detail = "untested", ""
        else:
            state, detail = check["state"], check.get("detail", "")
        rows.append({**asdict(cap), "state": state, "detail": detail})
    return rows


def _watermarks(db: Session) -> dict[str, datetime]:
    marks: dict[str, datetime] = {}
    for mark in db.scalars(select(Watermark).where(Watermark.key.like("reconcile:%"))):
        try:
            marks[mark.key.removeprefix("reconcile:")] = datetime.fromisoformat(mark.cursor)
        except ValueError:
            continue
    return marks


def _schedule(spec: PluginSpec, marks: dict[str, datetime]) -> dict[str, Any]:
    apps = spec.apps
    always = not apps or DIRECTORY in spec.provides
    tiers = []
    next_at: datetime | None = None
    last_at: datetime | None = None
    for scope, interval in tier_intervals():
        covered = SCOPES[scope]
        if not (always or covered is None or covered & apps):
            continue
        last = marks.get(scope)
        nxt = last + timedelta(seconds=interval) if (last and interval > 0) else None
        tiers.append({
            "scope": scope,
            "interval_seconds": interval,
            "last_run_at": _iso(last),
            "next_run_at": _iso(nxt) if settings.scheduler_enabled else None,
        })
        if last and (last_at is None or last > last_at):
            last_at = last
        if nxt and settings.scheduler_enabled and (next_at is None or nxt < next_at):
            next_at = nxt
    return {
        "scheduler_enabled": settings.scheduler_enabled,
        "tiers": tiers,
        "last_pass_at": _iso(last_at),
        "next_poll_at": _iso(next_at),
    }


def _status(enabled: bool, missing: list[str], row: ConnectorHealth | None) -> tuple[str, str]:
    if not enabled:
        return "disabled", "Not enabled. Turn it on in Configuration, or in MUSTER_PLUGINS on the server"
    if missing:
        return "misconfigured", "Missing " + ", ".join(missing)
    if row is None:
        return "unknown", "No pass or test read yet"

    signals: list[tuple[datetime, str, str]] = []
    if row.last_pass_at is not None and (row.last_pass_ok or row.last_pass_errors):
        if row.last_pass_errors == 0:
            signals.append((row.last_pass_at, "healthy", f"{row.last_pass_ok} reads ok in the last pass"))
        elif row.last_pass_ok == 0:
            signals.append((row.last_pass_at, "error", row.last_error or "every read failed in the last pass"))
        else:
            signals.append((
                row.last_pass_at, "degraded",
                f"{row.last_pass_errors} of {row.last_pass_ok + row.last_pass_errors} reads failed in the last pass",
            ))
    if row.last_test_at is not None and row.last_test_status:
        mapped = {"ok": "healthy", "degraded": "degraded", "error": "error"}.get(row.last_test_status, "unknown")
        signals.append((row.last_test_at, mapped, f"Test read: {row.last_test_status}"))
    if not signals:
        return "unknown", "No pass or test read yet"
    _, state, reason = max(signals, key=lambda s: s[0])
    return state, reason


def _sources() -> dict[str, str]:
    builtin = set(builtin_plugins())
    sources = {pid: "builtin" for pid in builtin}
    for entry_point in metadata.entry_points(group=ENTRY_POINT_GROUP):
        sources.setdefault(entry_point.name, "entry_point")
    return sources


def _connector_tests(
    spec: PluginSpec,
    *,
    enabled: bool,
    live_tests: list[dict[str, Any]],
    all_types: dict[str, Any],
    disabled: set[str],
) -> list[dict[str, Any]]:
    """List the Access (Active & Leaver) and Risk tests powered/unlocked by this connector."""
    from .groups.queries import _ACTIVE_RISK_TYPES, _LEAVER_RISK_TYPES
    from .test_ids import format_test_id, test_number_for_passing_access, test_number_for_type

    conn_apps = list(sorted(spec.apps))
    if DIRECTORY in spec.provides and "idp" not in conn_apps:
        conn_apps.insert(0, "idp")
    primary_app = "idp" if DIRECTORY in spec.provides else (conn_apps[0] if conn_apps else spec.id)

    tests: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_access_keys: set[tuple[str, str]] = set()
    seen_risk_types: set[str] = set()
    declared_types = set(spec.finding_types)

    if enabled:
        for it in live_tests:
            it_app = str(it.get("app") or "")
            it_cat = str(it.get("category") or "")
            it_type = str(it.get("type_id") or "")
            matches_app = it_app in conn_apps
            matches_declared = it_cat == "risk" and it_type in declared_types
            if not (matches_app or matches_declared):
                continue
            tid = str(it["id"])
            if tid in seen_ids:
                continue
            seen_ids.add(tid)
            if it_cat == "access":
                scen = "leaver" if it.get("lifecycle") == "leaver" else "active"
                seen_access_keys.add((it_app, scen))
            else:
                seen_risk_types.add(it_type)
            tests.append({
                "id": tid,
                "display_id": str(it["display_id"]),
                "title": str(it["title"]),
                "category": it_cat,
                "lifecycle": str(it.get("lifecycle") or "all"),
                "status": str(it.get("status") or "passing"),
            })

    # Ensure every connector exposes its Active & Leaver baseline access tests and declared risk checks.
    default_status = "passing" if enabled else "available"
    access_apps = conn_apps if conn_apps else ([primary_app] if DIRECTORY in spec.provides else [])
    for a in access_apps:
        for scen, title in (("active", "Active baseline access"), ("leaver", "Leaver offboarding access")):
            if (a, scen) in seen_access_keys:
                continue
            seen_access_keys.add((a, scen))
            t_num = test_number_for_passing_access(a, scenario=scen)
            tests.append({
                "id": f"access:{scen}:{a}",
                "display_id": format_test_id(t_num),
                "title": title,
                "category": "access",
                "lifecycle": scen,
                "status": default_status,
            })

    for t_id in sorted(declared_types):
        if t_id in seen_risk_types:
            continue
        ftype = all_types.get(t_id)
        if ftype is None or ftype.kind != "type":
            continue
        seen_risk_types.add(t_id)
        t_num = test_number_for_type(t_id, custom_code=ftype.test_id)
        lc = "leaver" if t_id in _LEAVER_RISK_TYPES else ("active" if t_id in _ACTIVE_RISK_TYPES else "all")
        st = ("deactivated" if t_id in disabled else "passing") if enabled else "available"
        tests.append({
            "id": f"type:{t_id}:{primary_app}",
            "display_id": format_test_id(t_num),
            "title": ftype.title,
            "category": "risk",
            "lifecycle": lc,
            "status": st,
        })

    tests.sort(key=lambda t: (0 if t["category"] == "access" else 1, 0 if t["lifecycle"] == "active" else 1, t["title"].lower()))
    return tests


def _connector_dict(
    spec: PluginSpec,
    *,
    enabled: bool,
    source: str,
    row: ConnectorHealth | None,
    eff: Settings | None = None,
    config_row: ConnectorConfig | None = None,
    marks: dict[str, datetime],
    vendor: dict[str, VendorStatus],
    tests: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    settings_rows = _settings_view(spec, eff)
    missing = [s["name"] for s in settings_rows if s["required"] and not s["configured"]]
    state, reason = _status(enabled, missing, row)
    last_test = _last_test(row)
    status_apps = list(dict.fromkeys(s.app for s in spec.status_sources))
    connector_tests = tests or []
    return {
        "id": spec.id,
        "label": spec.label or spec.id,
        "description": spec.description,
        "mapping": {"setting": spec.mapping.setting, "title": spec.mapping.title} if spec.mapping else None,
        "enabled": enabled,
        "source": source,
        "provides_directory": DIRECTORY in spec.provides,
        "provides": sorted(spec.provides),
        "requires": sorted(spec.requires),
        "apps": sorted(spec.apps),
        "settings": settings_rows,
        "status": state,
        "status_reason": reason,
        "health": None if row is None else {
            "last_success_at": _iso(row.last_success_at),
            "last_error_at": _iso(row.last_error_at),
            "last_error": row.last_error,
            "last_pass_at": _iso(row.last_pass_at),
            "last_pass_ok": row.last_pass_ok,
            "last_pass_errors": row.last_pass_errors,
        },
        "schedule": _schedule(spec, marks) if enabled else None,
        "capabilities": _capabilities(spec, last_test, enabled),
        "last_test": last_test,
        "config": config_view(spec, config_row, eff or settings),
        "status_pages": [
            {
                "app": app,
                "state": vendor[app].state if app in vendor else "unknown",
                "checked_at": _iso(vendor[app].checked_at) if app in vendor else None,
            }
            for app in status_apps
        ],
        "test_count": len(connector_tests),
        "tests": connector_tests,
    }


def _inventory(db: Session, tenant: str, principal: Principal | None = None) -> list[dict[str, Any]]:
    from .finding_types import catalog, disabled_checks
    from .groups.queries import list_unified_tests

    plugins = discover_plugins()
    eff = effective_settings(db)
    enabled_ids = selected_ids(eff)
    configs = {r.plugin_id: r for r in db.scalars(select(ConnectorConfig).where(ConnectorConfig.tenant == tenant))}
    sources = _sources()
    rows = {r.plugin_id: r for r in db.scalars(select(ConnectorHealth).where(ConnectorHealth.tenant == tenant))}
    marks = _watermarks(db)
    vendor = {v.app: v for v in db.scalars(select(VendorStatus))}
    all_types = catalog()
    disabled = set(disabled_checks(db))
    live_tests: list[dict[str, Any]] = []
    if principal is not None:
        live_tests = list(
            list_unified_tests(
                db=db,
                lifecycle="all",
                status="all",
                phase=None,
                app=None,
                kind="all",
                q=None,
                principal=principal,
            ).get("items")
            or []
        )
    ordered = [pid for pid in enabled_ids if pid in plugins] + sorted(
        pid for pid in plugins if pid not in enabled_ids
    )
    return [
        _connector_dict(
            plugins[pid],
            enabled=pid in enabled_ids,
            source=sources.get(pid, "entry_point"),
            row=rows.get(pid),
            marks=marks,
            vendor=vendor,
            eff=eff,
            config_row=configs.get(pid),
            tests=_connector_tests(
                plugins[pid],
                enabled=pid in enabled_ids,
                live_tests=live_tests,
                all_types=all_types,
                disabled=disabled,
            ),
        )
        for pid in ordered
    ]


# -- routes ------------------------------------------------------------------


@router.get("/connectors")
def list_connectors(
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("connectors:read")),
) -> dict[str, Any]:
    connectors = _inventory(db, get_spec(db).tenant, principal=principal)
    enabled = [c for c in connectors if c["enabled"]]
    summary = {state: 0 for state in ("healthy", "degraded", "error", "misconfigured", "unknown")}
    for connector in enabled:
        summary[connector["status"]] = summary.get(connector["status"], 0) + 1
    return {
        "mode": settings.mode,
        "enabled": len(enabled),
        "available": len(connectors) - len(enabled),
        "summary": summary,
        "can_test": principal.has("connectors:test"),
        "can_write": principal.has("connectors:write"),
        # Pasted secrets need a server key; file references need a directory.
        "secret_key_configured": can_encrypt(),
        "file_refs_enabled": bool(settings.secret_file_dir),
        "connectors": connectors,
    }


@router.get("/connectors/{plugin_id}")
def get_connector(
    plugin_id: str,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("connectors:read")),
) -> dict[str, Any]:
    for connector in _inventory(db, get_spec(db).tenant, principal=principal):
        if connector["id"] == plugin_id:
            return connector
    raise HTTPException(status_code=404, detail="unknown connector")


@router.get("/connectors/{plugin_id}/bootstrap")
def get_bootstrap(
    plugin_id: str,
    _: Principal = Depends(require_permission("connectors:read")),
) -> dict[str, Any]:
    """Return zero-trust quick-setup bootstrapper metadata for a connector."""
    from .connector_bootstrappers import bootstrap_for
    from .connectors.plugin import discover_plugins

    if plugin_id not in discover_plugins():
        raise HTTPException(status_code=404, detail="unknown connector")
    return {"plugin_id": plugin_id, "bootstrap": bootstrap_for(plugin_id)}


@router.get("/connectors/{plugin_id}/mapping")
def get_mapping(
    plugin_id: str,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("connectors:read")),
) -> dict[str, Any]:
    """M14: one line per tool a baseline grants, the current choice, the vendor's choices."""
    from .config import settings as base
    from .connector_store import _apply, _rows
    from .connectors.plugin import discover_plugins, plugin_setting

    plugins = discover_plugins()
    spec = plugins.get(plugin_id)
    if spec is None or spec.mapping is None:
        raise HTTPException(status_code=404, detail="this connector has no mapping")
    by_app = {app: p for p in plugins.values() for app in p.apps}
    tools: list[str] = []
    for baseline in get_spec(db).baselines:
        for target in baseline.grants:
            owner = by_app.get(target.app)
            if target.app in spec.apps or target.app in tools:
                continue
            if owner is not None and owner.pushed is not None and not owner.pushed(target):
                continue
            tools.append(target.app)
    tools.sort()
    effective = _apply(base, _rows(db, base.tenant))
    raw = plugin_setting(effective, spec.mapping.setting) or ""
    current = {k.strip(): v.strip() for k, _, v in (p.partition("=") for p in raw.split(",")) if k.strip() and v.strip()}
    error = None
    found: dict[str, Any] = {"options": [], "proposed": {}}
    try:
        connector = spec.factory(effective, {}) if spec.factory else None
        if connector is None:
            raise RuntimeError("the connector cannot be built")
        found = spec.mapping.choices(connector, tools)
    except Exception as exc:
        log.warning("connector %s mapping choices failed: %s", plugin_id, redact(str(exc)))
        error = "Muster cannot read the choices right now. Check the connector configuration and server logs."
    from .tools_text import app_name as app_label

    return {
        "setting": spec.mapping.setting, "title": spec.mapping.title, "help": spec.mapping.help,
        "tools": [{"app": t, "label": app_label(t), "current": current.get(t),
                   "proposed": found.get("proposed", {}).get(t)} for t in tools],
        "options": found.get("options", []),
        "error": error,
    }


@router.post("/connectors/{plugin_id}/test")
def test_connector(
    plugin_id: str,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("connectors:test")),
) -> dict[str, Any]:
    plugins = discover_plugins()
    spec = plugins.get(plugin_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="unknown connector")
    eff = effective_settings(db)
    if plugin_id not in selected_ids(eff):
        raise HTTPException(status_code=409, detail="connector is not enabled")

    tenant_spec = get_spec(db)
    row = get_or_create(db, tenant_spec.tenant, plugin_id)
    now = utcnow()
    if row.last_test_at is not None:
        wait = TEST_COOLDOWN_SECONDS - (now - row.last_test_at).total_seconds()
        if wait > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"test read ran recently; retry in {int(wait) + 1}s",
                headers={"Retry-After": str(int(wait) + 1)},
            )

    # Redacted inside run_test, before it is stored or returned.
    tested = run_test(spec, eff)
    test_status = tested.pop("status")
    result = TestReadResult(
        checks=tuple(TestCheck(**c) for c in tested["checks"]),
        granted_scopes=tuple(tested.get("granted_scopes") or ()),
        missing_scopes=tuple(tested.get("missing_scopes") or ()),
        rate_limit=tested.get("rate_limit"),
    )

    row.last_test_at = utcnow()
    row.last_test_status = test_status
    row.last_test = json.dumps(_result_dict(result))
    row.last_test_by = principal.email
    if test_status == "ok":
        row.last_success_at = row.last_test_at
    elif test_status == "error":
        row.last_error_at = row.last_test_at
        first_error = next((c for c in result.checks if c.state == "error"), None)
        row.last_error = first_error.detail if first_error else None

    record(
        db,
        "connector.test",
        actor=principal,
        target_type="connector",
        target_id=plugin_id,
        detail={"status": test_status, "checks": len(result.checks)},
        request=request,
    )
    db.commit()
    db.refresh(row)
    response.headers["Cache-Control"] = "no-store"
    return get_connector(plugin_id, db, principal)


# Re-export Inventory DB primitives (#114) for callers importing from muster.inventory.
from .inventory_db import (  # noqa: E402, F401
    InventoryDbWorld,
    InventorySyncSummary,
    evaluate_from_inventory,
    store_evidence_blob,
    sync_world_to_inventory,
)
