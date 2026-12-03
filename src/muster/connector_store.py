"""Connector configuration managed in the dashboard.

Secrets follow the standing rule: never stored in plaintext, never returned
to the browser. An admin either pastes a value, which is encrypted at rest
with the deployment's key (``MUSTER_SECRET_KEY``; several comma-separated keys
rotate, the first encrypts), or enters a reference: ``env:NAME`` or
``file:/path`` (only under ``MUSTER_SECRET_FILE_DIR``).

A plugin without a stored row keeps its environment configuration, and a field
a row does not set falls back to the environment, so an install moves to the
dashboard one connector at a time. A config version lets the scheduler and the
API rebuild the world on the next pass, without a restart.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from .audit import record
from .config import Settings, settings
from .connectors import ConnectorError, World, build_world
from .connectors.plugin import PluginSpec, discover_plugins, plugin_setting, selected_ids, setting_label
from .db import get_db
from .models import (
    ChangeEventRow,
    ConnectorConfig,
    ConnectorHealth,
    CoverageGap,
    DirectoryAccount,
    Finding,
    Grant,
    GrantPeriod,
    HopState,
    Leaver,
    ReconcileRun,
    Risk,
    RiskStep,
    VendorIncident,
    VendorStatus,
    Watermark,
    utcnow,
)
from .redaction import redact
from .security import Principal, require_write
from .timeutil import iso_z

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["connectors"])

VERSION_KEY = "connectors:config"
NO_PLUGINS = "none"
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")


# -- secrets -------------------------------------------------------------------------


class SecretError(ValueError):
    """A secret cannot be stored or resolved; the message is safe to show."""


def _cipher() -> MultiFernet:
    keys = [k.strip() for k in (settings.secret_key or "").split(",") if k.strip()]
    if not keys:
        raise SecretError("set MUSTER_SECRET_KEY on the server to store pasted secrets; references still work")
    try:
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except (ValueError, TypeError):
        raise SecretError("MUSTER_SECRET_KEY is not a valid Fernet key") from None


def can_encrypt() -> bool:
    try:
        _cipher()
        return True
    except SecretError:
        return False


def ensure_dev_secret_key(cfg: Settings, key_path: Path | None = None) -> bool:
    """Auto-generate or load a local Fernet key when running in dev/local without MUSTER_SECRET_KEY."""
    if (cfg.secret_key or "").strip() or cfg.env not in ("dev", "local"):
        return False
    target = key_path or Path(".muster_secret_key")
    if target.is_symlink():
        raise SecretError(f"refusing to use symlinked dev secret key: {target}")
    if target.exists():
        candidate = target.read_text(encoding="utf-8").strip()
        try:
            Fernet(candidate.encode())
        except (ValueError, TypeError):
            candidate = ""
        if candidate:
            cfg.secret_key = candidate
            log.info("loaded local dev secret key from %s", target)
            return True

    generated = Fernet.generate_key().decode()
    if target.is_symlink():
        raise SecretError(f"refusing to use symlinked dev secret key: {target}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(generated + "\n")
        if os.name != "nt":
            os.chmod(target, 0o600)
        log.info("generated local dev secret key at %s", target)
    except OSError as exc:
        log.warning(
            "could not write local dev secret key to %s (%s); using an ephemeral in-memory key",
            target,
            type(exc).__name__,
        )
    cfg.secret_key = generated
    return True


def encrypt(value: str) -> str:
    return _cipher().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _cipher().decrypt(token.encode()).decode()
    except InvalidToken:
        raise SecretError("a stored secret cannot be decrypted with MUSTER_SECRET_KEY (was the key changed?)") from None


def rotate_secrets(session: Session) -> int:
    """#37: re-encrypt every stored secret with the first MUSTER_SECRET_KEY key.

    MultiFernet decrypts with any listed key and encrypts with the first. After
    putting a new key first, run this, then remove the old key: no stored
    secret needs it any more. Returns how many secrets were re-encrypted.
    """
    cipher = _cipher()
    count = 0
    for row in session.scalars(select(ConnectorConfig)):
        stored = json.loads(row.secrets or "{}")
        changed = False
        for entry in stored.values():
            if isinstance(entry, dict) and entry.get("kind") == "encrypted" and entry.get("ciphertext"):
                try:
                    entry["ciphertext"] = cipher.rotate(entry["ciphertext"].encode()).decode()
                except InvalidToken:
                    raise SecretError(f"a secret of {row.plugin_id} cannot be decrypted with any key in MUSTER_SECRET_KEY") from None
                changed = True
                count += 1
        if changed:
            row.secrets = json.dumps(stored)
    session.commit()
    return count


def check_ref(ref: str, own: frozenset[str] | None = None) -> str:
    """Validate a reference without reading it.

    Q2: when an admin saves one (`own` = the plugin's settings), an env:
    reference names a variable meant for connectors (MUSTER_CONNECTOR_*) or this
    plugin's own setting (MUSTER_OKTA_TOKEN for Okta). Any other name could read a
    core secret (MUSTER_SECRET_KEY) or another connector's credential and send it
    to an address the admin chose.
    """
    ref = ref.strip()
    if ref.startswith("env:"):
        name = ref[4:]
        if not ENV_NAME.match(name):
            raise SecretError("env: references take an upper-case variable name, for example env:MUSTER_CONNECTOR_OKTA_TOKEN")
        if own is not None and not (name.startswith("MUSTER_CONNECTOR_") or name in {f"MUSTER_{s.upper()}" for s in own}):
            raise SecretError("env: references name MUSTER_CONNECTOR_<NAME> or this connector's own MUSTER_ setting")
        return ref
    if ref.startswith("file:"):
        base = (settings.secret_file_dir or "").strip()
        if not base:
            raise SecretError("file: references are off; set MUSTER_SECRET_FILE_DIR on the server to allow them")
        raw_path = ref[5:]
        if not raw_path or "\x00" in raw_path or "\x00" in base:
            raise SecretError("file: references must point to a valid file under MUSTER_SECRET_FILE_DIR")
        base_real = os.path.realpath(base)
        candidate = raw_path if os.path.isabs(raw_path) else os.path.join(base_real, raw_path)
        target_real = os.path.realpath(candidate)
        try:
            inside = os.path.commonpath([base_real, target_real]) == base_real
        except ValueError:
            inside = False
        if not inside or target_real == base_real:
            raise SecretError("file: references must point to a file under MUSTER_SECRET_FILE_DIR")
        return f"file:{target_real}"
    raise SecretError("a reference starts with env: or file:")


def resolve_ref(ref: str) -> str:
    ref = check_ref(ref)
    if ref.startswith("env:"):
        value = os.environ.get(ref[4:])
        if not value:
            raise SecretError(f"the environment variable {ref[4:]} is not set on the server")
        return value
    target_real = ref[5:]
    try:
        return Path(target_real).read_text(encoding="utf-8").strip()
    except OSError:
        raise SecretError("the referenced secret file cannot be read on the server") from None


def _resolve(entry: dict[str, Any]) -> str:
    if entry.get("kind") == "encrypted":
        return decrypt(entry["ciphertext"])
    return resolve_ref(entry["ref"])


# -- effective settings -----------------------------------------------------------------


def fields_of(spec: PluginSpec) -> list[tuple[str, bool, bool]]:
    """(setting, required, secret) for each setting the plugin reads."""
    out = []
    alternatives = dict(spec.setting_alternatives)
    for name in spec.requires_settings:
        out.append((name, True, name in spec.secret_settings))
        if name in alternatives:
            alt = alternatives[name]
            # Server-side file paths are env-var fallbacks only; the UI uses the JSON secret + file picker.
            if alt != "google_service_account_file":
                out.append((alt, False, alt in spec.secret_settings))
    for name in spec.optional_settings:
        out.append((name, False, name in spec.secret_settings))
    return out


def _rows(session: Session, tenant: str) -> dict[str, ConnectorConfig]:
    return {r.plugin_id: r for r in session.scalars(
        select(ConnectorConfig).where(ConnectorConfig.tenant == tenant))}


def _apply(base: Settings, rows: dict[str, ConnectorConfig], strict: bool = False) -> Settings:
    if not rows:
        return base
    plugins = discover_plugins()
    env_ids = selected_ids(base)
    enabled = [pid for pid in env_ids if pid not in rows or rows[pid].enabled]
    enabled += [pid for pid, row in rows.items() if row.enabled and pid not in enabled]
    # An empty list would fall back to the environment default: say "none".
    update: dict[str, object] = {"plugins": ",".join(enabled) or NO_PLUGINS}
    for pid, row in rows.items():
        spec = plugins.get(pid)
        if spec is None:
            continue
        # Q5 (#9): never a core setting, even if a plugin named one.
        allowed = {name for name, _, _ in fields_of(spec)} - set(Settings.model_fields)
        for name, value in json.loads(row.values or "{}").items():
            if name in allowed and value not in (None, ""):
                update[name] = value
        stored_secrets = json.loads(row.secrets or "{}")
        for field_name in sorted(allowed):
            if field_name not in stored_secrets:
                continue
            try:
                update[field_name] = _resolve(stored_secrets[field_name])
            except SecretError as exc:
                if strict:
                    raise SecretError(f"{field_name}: {exc}") from None
                log.warning(
                    "connector %s credential %s could not be resolved (%s)",
                    pid,
                    field_name,
                    type(exc).__name__,
                )
    return base.model_copy(update=update)


def effective_settings(session: Session, base: Settings | None = None) -> Settings:
    return _apply(base or settings, _rows(session, settings.tenant))


def config_version(session: Session) -> str:
    mark = session.get(Watermark, VERSION_KEY)
    return mark.cursor if mark else "0"


def _bump(session: Session, now: datetime) -> None:
    mark = session.get(Watermark, VERSION_KEY)
    if mark is None:
        session.add(Watermark(key=VERSION_KEY, cursor=now.isoformat()))
    else:
        mark.cursor = now.isoformat()
        mark.updated_at = now


_lock = threading.Lock()


class _WorldCache:
    version: str | None = None
    world: World | None = None


_cache = _WorldCache()


def world_for(session: Session) -> World | None:
    """The world for the current connector config; rebuilt when it changes.

    None when no connector is enabled: a normal state (a fresh install), in
    which passes read nothing.
    """
    eff = effective_settings(session)
    if not selected_ids(eff):
        return None
    # Keyed on the effective settings too: an env change must not reuse a world.
    key = config_version(session) + ":" + hashlib.sha256(
        json.dumps(eff.model_dump(), sort_keys=True, default=str).encode()).hexdigest()
    with _lock:
        if _cache.version != key or _cache.world is None:
            _cache.world = build_world(eff)
            _cache.version = key
            log.info("connector world built for config version %s", key.split(":", 1)[0])
        return _cache.world


# -- API ------------------------------------------------------------------------------


class SecretChange(BaseModel):
    value: str | None = Field(default=None, max_length=20000)
    ref: str | None = Field(default=None, max_length=500)
    clear: bool = False


class ConfigRequest(BaseModel):
    enabled: bool = True
    values: dict[str, str | None] = Field(default_factory=dict)
    secrets: dict[str, SecretChange] = Field(default_factory=dict)
    dry_run: bool = False  # test only, do not save
    force: bool = False  # save even when the credential test fails


def config_view(spec: PluginSpec, row: ConnectorConfig | None, effective: Settings) -> dict[str, Any]:
    values = json.loads(row.values or "{}") if row else {}
    secrets = json.loads(row.secrets or "{}") if row else {}
    spec_fields = fields_of(spec)
    field_names = {n for n, _, _ in spec_fields}
    alternatives = dict(spec.setting_alternatives)
    fields = []
    for name, required, secret in spec_fields:
        env_value = plugin_setting(settings, name)
        alt = alternatives.get(name)
        alt_env = plugin_setting(settings, alt) if (alt and alt not in field_names) else None
        item = {"name": name, "env": f"MUSTER_{name.upper()}", "label": setting_label(spec, name),
                "required": required, "secret": secret}
        if secret:
            entry = secrets.get(name)
            item["origin"] = "database" if entry else "environment" if (env_value or alt_env) else "unset"
            item["secret_state"] = None if not entry else {
                "kind": entry["kind"],
                # A reference says where the secret lives; it is not the secret.
                "ref": entry.get("ref"),
                "set_at": entry.get("set_at"),
                "set_by": entry.get("set_by"),
            }
        else:
            stored = values.get(name)
            item["origin"] = "database" if stored else "environment" if (env_value or alt_env) else "unset"
            item["value"] = stored or (str(env_value) if env_value else "")
        item["configured"] = bool(
            plugin_setting(effective, name)
            or (alt and alt not in field_names and plugin_setting(effective, alt))
        )
        fields.append(item)
    return {
        "source": "database" if row else "environment",
        "updated_at": iso_z(row.updated_at) if row and row.updated_at else None,
        "updated_by": row.updated_by if row else None,
        "fields": fields,
    }


def _candidate(session: Session, spec: PluginSpec, body: ConfigRequest, actor: str,
               now: datetime) -> tuple[ConnectorConfig, dict[str, Any]]:
    """The row as it would be saved, and a change summary without values."""
    tenant = settings.tenant
    current = _rows(session, tenant).get(spec.id)
    values = json.loads(current.values or "{}") if current else {}
    secrets = json.loads(current.secrets or "{}") if current else {}
    allowed = {name: secret for name, _, secret in fields_of(spec)}
    changes: dict[str, str] = {}
    for name, value in body.values.items():
        if allowed.get(name) is not False:
            raise HTTPException(status_code=422, detail=f"{name} is not a plain setting of {spec.id}")
        value = (value or "").strip()
        if len(value) > 500:
            raise HTTPException(status_code=422, detail=f"{name} is too long")
        if value and name.endswith("_file"):
            # Q2: a path saved here reads a file on the server: only under MUSTER_SECRET_FILE_DIR.
            try:
                value = check_ref("file:" + value).removeprefix("file:")
            except SecretError as exc:
                raise HTTPException(status_code=422, detail=f"{name}: {exc}") from None
        if value and name.endswith("_url"):
            from .outbound import DestinationError, check_destination

            try:
                check_destination(value, require_https=True)
            except DestinationError as exc:
                raise HTTPException(status_code=422, detail=f"{name}: {exc}") from None
            before = values.get(name) or str(plugin_setting(settings, name) or "")
            # #112: only freshly entered plaintext values prove the caller holds the credential;
            # a server-side ref must never satisfy the Q2 URL-change guard.
            given = {n for n, c in body.secrets.items() if c.value}
            kept = [n for n, _, secret in fields_of(spec)
                    if secret and n not in given and (n in secrets or plugin_setting(settings, n))]
            if value.rstrip("/") != before.rstrip("/") and kept:
                # Q2: a saved credential is never sent to a new address.
                raise HTTPException(status_code=422, detail=(
                    f"enter the credential again when you change {name}: a saved credential is never "
                    "sent to a new address"))
        if values.get(name, "") != value:
            changes[name] = "value"
        if value:
            values[name] = value
        else:
            values.pop(name, None)
    for name, change in body.secrets.items():
        if allowed.get(name) is not True:
            raise HTTPException(status_code=422, detail=f"{name} is not a secret setting of {spec.id}")
        try:
            if change.clear:
                if secrets.pop(name, None) is not None:
                    changes[name] = "cleared"
            elif change.ref:
                secrets[name] = {"kind": "ref", "ref": check_ref(change.ref, frozenset(allowed)),
                                 "set_at": iso_z(now),
                                 "set_by": actor}
                changes[name] = "reference"
            elif change.value:
                secrets[name] = {"kind": "encrypted", "ciphertext": encrypt(change.value.strip()),
                                 "set_at": iso_z(now), "set_by": actor}
                changes[name] = "encrypted"
        except SecretError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    if current is None or current.enabled != body.enabled:
        changes["enabled"] = "on" if body.enabled else "off"
    row = ConnectorConfig(tenant=tenant, plugin_id=spec.id, enabled=body.enabled,
                          values=json.dumps(values), secrets=json.dumps(secrets),
                          updated_at=now, updated_by=actor)
    return row, changes


@router.put("/connectors/{plugin_id}/config")
def save_config(plugin_id: str, body: ConfigRequest, request: Request, db: Session = Depends(get_db),
                principal: Principal = Depends(require_write("connectors:write"))) -> dict[str, Any]:
    """Test, then save, a connector's config. Secrets are write-only."""
    from .api import get_spec
    from .capabilities import features_dict
    from .connectors.plugin import DIRECTORY
    from .inventory import get_connector, run_test

    plugins = discover_plugins()
    spec = plugins.get(plugin_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="unknown connector")
    now = utcnow()
    row, changes = _candidate(db, spec, body, principal.email or "api", now)
    rows = _rows(db, settings.tenant)
    if body.enabled and DIRECTORY in spec.provides and not features_dict().get("multi_idp", False):
        current_enabled = selected_ids(_apply(settings, rows))
        other_dir = next(
            (
                pid for pid in current_enabled
                if pid != plugin_id and pid in plugins and DIRECTORY in plugins[pid].provides
            ),
            None,
        )
        if other_dir is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Multiple IdP integrations require Muster Team. Disable '{other_dir}' first to switch IdPs.",
            )
    rows[plugin_id] = row
    try:
        candidate = _apply(settings, rows, strict=True)
    except SecretError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    # Conflicts block a save. An incomplete set does not: an admin sets up
    # one connector at a time, so it is a warning until the set is complete.
    warnings: list[str] = []
    world = None
    if not selected_ids(candidate):
        warnings.append("no connector is enabled: Muster reads nothing until one is")
    else:
        try:
            world = build_world(candidate)
        except ConnectorError as exc:
            text = str(exc)
            log.warning("connector %s configuration incomplete: %s", plugin_id, redact(text))
            if "provided twice" in text or "unknown plugin" in text:
                raise HTTPException(
                    status_code=422,
                    detail="the selected integrations conflict; check the configuration and server logs",
                ) from None
            if "no directory" in text:
                warnings.append("syncs cannot run yet: no directory integration is enabled")
            else:
                warnings.append("syncs cannot run yet; check the integration configuration and server logs")
            world = None
        except Exception as exc:
            log.warning("connector %s cannot be built: %s", plugin_id, redact(str(exc)))
            raise HTTPException(
                status_code=422,
                detail="the connector cannot be built; check the configuration and server logs",
            ) from None
    if world is not None:
        needed = {t.app for b in get_spec(db).baselines for t in b.grants}
        uncovered = needed - world.supported_apps()
        if uncovered:
            warnings.append("the spec needs apps that no enabled connector covers: "
                            + ", ".join(sorted(uncovered)))

    test = None
    if body.enabled:
        test = run_test(spec, candidate)
        if body.dry_run:
            record(db, "connector.config.test", actor=principal, target_type="connector", target_id=plugin_id,
                   detail={"changes": changes, "tested": test["status"]}, request=request)
            db.commit()
        if test["status"] == "error" and not (body.force and not body.dry_run):
            raise HTTPException(status_code=422, detail={
                "message": "the test read failed; fix the config, or save anyway", "test": test})
    if body.dry_run:
        return {"saved": False, "changes": sorted(changes), "test": test, "warnings": warnings}

    existing = db.get(ConnectorConfig, (settings.tenant, plugin_id))
    if existing is None:
        db.add(row)
    else:
        existing.enabled, existing.values, existing.secrets = row.enabled, row.values, row.secrets
        existing.updated_at, existing.updated_by = now, row.updated_by
    if plugin_id == "demo_data" and not body.enabled:
        purge_demo_data(db, settings.tenant)
    _bump(db, now)
    record(db, "connector.config.update", actor=principal, target_type="connector", target_id=plugin_id,
           detail={"changes": changes, "tested": test["status"] if test else None,
                   "forced": bool(body.force and test and test["status"] == "error")},
           request=request)
    db.commit()
    if plugin_id == "demo_data" and body.enabled and world is not None:
        from .main import _seed_dev_history
        from .service import reconcile

        current_spec = get_spec(db)
        reconcile(db, current_spec, world, scope="full")
        if settings.synthetic_history:
            _seed_dev_history(current_spec)
    return {"saved": True, "changes": sorted(changes), "test": test, "warnings": warnings,
            "connector": get_connector(plugin_id, db, principal)}


def purge_demo_data(db: Session, tenant: str) -> dict[str, int]:
    """Delete all synced demo_data rows for ``tenant`` when demo_data is disabled.

    Deletes children before parents for SQLite/PostgreSQL FK safety and never
    touches User, AuthSession, ApiToken, AuditEvent, SpecVersion, CheckSetting,
    RemediationLink, ConnectorConfig, or Watermark[VERSION_KEY].
    """
    grant_ids = select(Grant.id).where(Grant.tenant == tenant)
    risk_ids = select(Risk.id).where(Risk.tenant == tenant)
    counts: dict[str, int] = {}

    def _del(name: str, stmt: Any) -> None:
        res = db.execute(stmt)
        counts[name] = int(getattr(res, "rowcount", 0) or 0)

    _del(
        "findings",
        delete(Finding).where(
            or_(Finding.tenant == tenant, Finding.grant_id.in_(grant_ids), Finding.risk_id.in_(risk_ids))
        ),
    )
    _del("hop_states", delete(HopState).where(HopState.grant_id.in_(grant_ids)))
    _del("grants", delete(Grant).where(Grant.tenant == tenant))
    _del("risk_steps", delete(RiskStep).where(RiskStep.risk_id.in_(risk_ids)))
    _del("risks", delete(Risk).where(Risk.tenant == tenant))
    _del("grant_periods", delete(GrantPeriod).where(GrantPeriod.tenant == tenant))
    _del("directory_accounts", delete(DirectoryAccount).where(DirectoryAccount.tenant == tenant))
    _del("leavers", delete(Leaver).where(Leaver.tenant == tenant))
    _del("coverage_gaps", delete(CoverageGap).where(CoverageGap.tenant == tenant))
    _del("change_events", delete(ChangeEventRow).where(ChangeEventRow.tenant == tenant))

    other_enabled = [
        pid for pid in selected_ids(_apply(settings, _rows(db, tenant))) if pid != "demo_data"
    ]
    if other_enabled:
        _del(
            "connector_health",
            delete(ConnectorHealth).where(
                ConnectorHealth.tenant == tenant, ConnectorHealth.plugin_id == "demo_data"
            ),
        )
        _del(
            "vendor_incidents",
            delete(VendorIncident).where(VendorIncident.external_id.like("synthetic-%")),
        )
    else:
        _del("connector_health", delete(ConnectorHealth).where(ConnectorHealth.tenant == tenant))
        _del("vendor_incidents", delete(VendorIncident))
        _del("vendor_status", delete(VendorStatus))
        _del("reconcile_runs", delete(ReconcileRun))
        _del("watermarks", delete(Watermark).where(Watermark.key != VERSION_KEY))
    return counts
