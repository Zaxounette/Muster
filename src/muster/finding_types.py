"""Finding-type catalog (user decision, 2026-11-16; v0.57.0).

A finding type is data: a title, a description, fix steps, a default
severity and its place in the chain, in general words. The core file holds
the types any vendor can have; a connector ships a file for the types only
its vendor has. Connectors give type ids and the affected items, never
words. Which connectors use a type comes from their declarations.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .security import Principal, require_permission, require_write
from .timeutil import iso_z
from .wording import idp_title

if TYPE_CHECKING:
    from .models import AuditEvent

log = logging.getLogger(__name__)

CHECKS_DIR = Path(__file__).with_name("checks")
CORE_FILE = CHECKS_DIR / "core"
ACCESS_KINDS_DIR = CHECKS_DIR / "access_kinds"
SEVERITIES = ("critical", "high", "medium", "low")
STEPS = ("rule", "idp_profile", "idp_group", "push", "app_state")
# M9: what a check protects, for Settings > Checks. A catalog may set `group`;
# else it comes from the step.
GROUPS = ("rules", "people", "apps", "limits")
GROUP_TITLES = {"rules": "Rules and groups", "people": "People and accounts", "apps": "Apps and keys",
                "limits": "{idp} limits"}
STEP_GROUPS = {"rule": "rules", "idp_group": "rules", "idp_profile": "people", "push": "apps", "app_state": "apps"}
# Types the core finds itself (no plugin declares them).
# M6: every check the core runs itself (evaluate.py, identity.py), so none is
# labelled "Nothing installed reports it".
CORE_USES = frozenset({
    "unexplained_member", "admin_role", "duplicate_app_accounts", "duplicate_people", "email_mismatch",
    "placeholder_email", "extra_app_member", "unused_grant", "admin_role_not_read",
    "attribute_missing", "config_not_read", "unprovisioned_account", "rehire_inherited_access",
    "subaddress_leaver_shadow", "dormant_active_account",
})


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class FindingType:
    id: str
    title: str
    description: str
    fix: tuple[str, ...]
    severity: str | None  # the default; None for an access kind (computed per finding)
    step: str | None
    source: str  # "core" or the plugin id whose file defines it
    updated: str = ""  # the date its words last changed (YYYY-MM-DD)
    kind: str = "type"  # "type" (a catalog type) or "access_kind"
    # M3: the "what" of an issue title ("Late deactivation"); the title when empty.
    short: str = ""
    # M9: rules, people, apps or limits (Settings > Checks).
    group: str = ""
    # Optional explicit permanent 6-digit numeric Test ID (1..999999).
    test_id: int | None = None

    @property
    def note(self) -> str:
        """The fix steps as one text, for the step's note."""
        return " ".join(step if step.endswith(".") else step + "." for step in self.fix)


def _date(value: object, where: str) -> str:
    """The `updated` date as YYYY-MM-DD (YAML reads a bare date as a date)."""
    if isinstance(value, dt.date):
        return value.isoformat()
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise CatalogError(f"{where}: updated must be a date (YYYY-MM-DD)") from None


def _read_rego_entry(path: Path, source: str) -> FindingType:
    from .rego.metadata import RegoMetadataError, parse_rego_file

    try:
        meta = parse_rego_file(path)
    except RegoMetadataError as exc:
        raise CatalogError(f"cannot read the finding type in {path}: {exc}") from None

    where = f"{path.name}: {meta.id}"
    kind = meta.kind
    needed: tuple[tuple[str, object], ...] = (
        ("title", meta.title),
        ("description", meta.description),
        ("fix", meta.fix),
        ("updated", meta.updated),
    ) + ((("severity", meta.severity), ("step", meta.step)) if kind == "type" else ())
    missing = [key for key, val in needed if not val]
    if missing:
        raise CatalogError(f"{where} has no {', '.join(missing)}")
    if kind == "type" and meta.severity not in SEVERITIES:
        raise CatalogError(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
    if kind == "type" and meta.step not in STEPS:
        raise CatalogError(f"{where}: step must be one of {', '.join(STEPS)}")
    if len(meta.short) > 40:
        raise CatalogError(f"{where}: short must be 40 characters or fewer")
    group = meta.group
    if group and group not in GROUPS:
        raise CatalogError(f"{where}: group must be one of {', '.join(GROUPS)}")
    if kind == "type" and not group:
        group = STEP_GROUPS.get(str(meta.step), "apps")
    return FindingType(
        meta.id,
        meta.title,
        meta.description,
        meta.fix,
        meta.severity if kind == "type" else None,
        meta.step if kind == "type" else None,
        source,
        _date(meta.updated, where),
        kind,
        meta.short,
        group,
        meta.test_id,
    )


def _read(path: Path, source: str) -> dict[str, FindingType]:
    if path.is_dir():
        out: dict[str, FindingType] = {}
        dirs = [path]
        if source == "core" and path == CORE_FILE and ACCESS_KINDS_DIR.is_dir():
            dirs.append(ACCESS_KINDS_DIR)
        for directory in dirs:
            pattern = "*.rego"
            iter_paths = sorted(directory.rglob(pattern)) if source == "custom" else sorted(directory.glob(pattern))
            for rego_path in iter_paths:
                if source == "custom":
                    from .rego.metadata import RegoMetadataError, safe_rego_path

                    try:
                        safe_rego_path(directory, rego_path)
                    except RegoMetadataError as exc:
                        raise CatalogError(str(exc)) from None
                ftype = _read_rego_entry(rego_path, source)
                if ftype.id in out:
                    raise CatalogError(f"finding type {ftype.id} is defined twice in {directory.name}")
                out[ftype.id] = ftype
        return out
    if path.suffix == ".rego":
        ftype = _read_rego_entry(path, source)
        return {ftype.id: ftype}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise CatalogError(f"cannot read the finding types in {path}: {exc}") from None
    out = {}
    sections = [("types", "type")] + ([("kinds", "access_kind")] if source == "core" else [])
    for section, kind in sections:
        for type_id, raw in (data.get(section) or {}).items():
            where = f"{path.name}: {type_id}"
            if not isinstance(raw, dict):
                raise CatalogError(f"{where} must be a mapping")
            needed = ("title", "description", "fix", "updated") + (("severity", "step") if kind == "type" else ())
            missing = [key for key in needed if not raw.get(key)]
            if missing:
                raise CatalogError(f"{where} has no {', '.join(missing)}")
            if kind == "type" and raw["severity"] not in SEVERITIES:
                raise CatalogError(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
            if kind == "type" and raw["step"] not in STEPS:
                raise CatalogError(f"{where}: step must be one of {', '.join(STEPS)}")
            if type_id in out:
                raise CatalogError(f"finding type {type_id} is defined twice in {path.name}")
            short = str(raw.get("short") or "").strip()
            if len(short) > 40:
                raise CatalogError(f"{where}: short must be 40 characters or fewer")
            group = str(raw.get("group") or "").strip()
            if group and group not in GROUPS:
                raise CatalogError(f"{where}: group must be one of {', '.join(GROUPS)}")
            if kind == "type" and not group:
                group = STEP_GROUPS.get(str(raw.get("step")), "apps")
            fix = raw["fix"] if isinstance(raw["fix"], list) else [raw["fix"]]
            out[type_id] = FindingType(
                type_id, str(raw["title"]).strip(), " ".join(str(raw["description"]).split()),
                tuple(str(s).strip() for s in fix), raw.get("severity") if kind == "type" else None,
                raw.get("step") if kind == "type" else None, source, _date(raw["updated"], where), kind, short,
                group)
    return out


def build_catalog(plugins: dict[str, Any], *, custom_dir: str | Path | None = None) -> dict[str, FindingType]:
    """The core `.rego` checks plus each plugin's catalog and optional custom `.rego` checks."""
    catalog = _read(CORE_FILE, "core")
    for plugin_id, spec in plugins.items():
        path = getattr(spec, "finding_catalog", None)
        if not path:
            continue
        for type_id, ftype in _read(Path(path), plugin_id).items():
            if type_id in catalog:
                raise CatalogError(f"finding type {type_id} is defined twice ({catalog[type_id].source} and {plugin_id})")
            catalog[type_id] = ftype
    if custom_dir:
        cpath = Path(custom_dir)
        if cpath.is_dir():
            for type_id, ftype in _read(cpath, "custom").items():
                if type_id in catalog:
                    raise CatalogError(
                        f"finding type {type_id} is defined twice ({catalog[type_id].source} and custom)"
                    )
                catalog[type_id] = ftype
    for plugin_id, spec in plugins.items():
        for type_id in getattr(spec, "finding_types", ()):
            if type_id not in catalog:
                raise CatalogError(f"plugin {plugin_id} uses finding type {type_id}, which no catalog defines")
    return catalog


@lru_cache(maxsize=4)
def _cached(key: tuple[int, str]) -> dict[str, FindingType]:
    from .connectors.plugin import discover_plugins

    return build_catalog(discover_plugins(), custom_dir=key[1] or None)


def catalog() -> dict[str, FindingType]:
    from .config import settings
    from .connectors import plugin as plugin_mod

    return _cached((id(plugin_mod.discover_plugins), settings.custom_checks_dir))


def get(type_id: str) -> FindingType | None:
    return catalog().get(type_id)


def used_by(type_id: str, plugins: dict[str, Any]) -> list[str]:
    return sorted(
        spec.label or pid
        for pid, spec in plugins.items()
        if pid != "demo_data"
        and getattr(spec, "dev_seed", None) is None
        and type_id in getattr(spec, "finding_types", ())
    )


def access_kinds() -> list[str]:
    return [t.id for t in catalog().values() if t.kind == "access_kind"]


def _who(ftype: FindingType, plugins: dict[str, Any]) -> list[str]:
    core = ["Muster"] if ftype.id in CORE_USES or ftype.kind == "access_kind" else []
    return core + used_by(ftype.id, plugins)


def _defined_in(ftype: FindingType, plugins: dict[str, Any]) -> str:
    if ftype.source == "core":
        return "core"
    spec = plugins.get(ftype.source)
    return (spec.label or ftype.source) if spec is not None else ftype.source


def _row(ftype: FindingType, plugins: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": ftype.id, "kind": ftype.kind, "title": ftype.title,
        "description": ftype.description,
        "fix": list(ftype.fix), "severity": ftype.severity, "step": ftype.step,
        "updated": ftype.updated,
        "defined_in": _defined_in(ftype, plugins), "used_by": _who(ftype, plugins),
        "group": ftype.group or None, "short": ftype.short or None,
    }


# -- API ----------------------------------------------------------------------------

router = APIRouter(prefix="/api/v1", tags=["findings"])


@router.get("/finding-types")
def list_finding_types(all: bool = False, _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    """Every finding type and access kind, also the ones that nothing has found yet.

    M6: a check that neither the core nor an installed plugin can report is
    hidden unless `all` asks for it; `hidden` says how many.
    """
    from .connectors.plugin import discover_plugins

    plugins = discover_plugins()
    types = sorted((t for t in catalog().values() if t.kind == "type"),
                   key=lambda t: (SEVERITIES.index(t.severity or "low"), t.title))
    rows = [_row(t, plugins) for t in types]
    shown = rows if all else [r for r in rows if r["used_by"]]
    kinds = [t for t in catalog().values() if t.kind == "access_kind"]
    off = disabled_checks()
    for row in shown:
        row["enabled"] = row["id"] not in off
    groups = [{"id": g, "title": GROUP_TITLES[g].format(idp=idp_title())} for g in GROUPS]
    return {"types": shown, "kinds": [_row(t, plugins) for t in kinds], "hidden": len(rows) - len(shown),
            "groups": groups}


def disabled_checks(db: Session | None = None) -> set[str]:
    """M9: the checks this tenant turned off."""
    from .config import settings
    from .db import get_session_factory
    from .models import CheckSetting

    def read(session: Session) -> set[str]:
        return set(session.scalars(select(CheckSetting.type_id).where(
            CheckSetting.tenant == settings.tenant, CheckSetting.enabled.is_(False))))

    if db is not None:
        return read(db)
    with get_session_factory()() as session:
        return read(session)


class CheckSwitch(BaseModel):
    enabled: bool


@router.put("/finding-types/{type_id}/enabled")
def set_check_enabled(type_id: str, body: CheckSwitch, request: Request, db: Session = Depends(get_db),
                      principal: Principal = Depends(require_write("settings:write"))) -> dict[str, Any]:
    """M9: turn a check on or off. Off: the next check does not report it; its open issues close."""
    from .audit import record
    from .config import settings
    from .models import CheckSetting, utcnow

    ftype = get(type_id)
    if ftype is None or ftype.kind != "type":
        raise HTTPException(status_code=404, detail="no such check")
    row = db.get(CheckSetting, (settings.tenant, type_id))
    before = row.enabled if row else True
    if row is None:
        row = CheckSetting(tenant=settings.tenant, type_id=type_id)
        db.add(row)
    row.enabled, row.set_by, row.set_at = body.enabled, principal.email, utcnow()
    record(db, "check.on" if body.enabled else "check.off", actor=principal, target_type="check",
           target_id=type_id, detail={"from": before, "to": body.enabled}, request=request)
    db.commit()
    return {"id": type_id, "enabled": body.enabled}


@router.get("/finding-types/{type_id}")
def finding_type_detail(type_id: str, db: Session = Depends(get_db),
                        _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    """Everything about one type that is not about one finding (v0.59.0)."""
    from sqlalchemy import select

    from .config import settings
    from .connectors.plugin import discover_plugins
    from .models import AuditEvent, Finding

    ftype = catalog().get(type_id)
    if ftype is None:
        raise HTTPException(status_code=404, detail="no such finding type")
    from .subjects import finding_rows

    rows = finding_rows(db, settings.tenant, Finding.type_id == type_id, Finding.status != "closed")
    by_group: dict[str, dict[str, Any]] = {}
    for finding, grant in rows:
        entry = by_group.setdefault(finding.group_id or "", {
            "id": finding.group_id, "group": grant.group_name, "app": grant.app, "affected": 0,
            "severity": finding.severity,
            "product": "leavers" if grant.lifecycle == "leaver" else "baseline",
        })
        entry["affected"] += 1
        if SEVERITIES.index(finding.severity) < SEVERITIES.index(entry["severity"]):
            entry["severity"] = finding.severity
    history = db.scalars(
        select(AuditEvent).where(AuditEvent.tenant == settings.tenant,
                                 AuditEvent.action.in_(("severity.recast", "severity.recast_removed")),
                                 AuditEvent.target_type == "severity_type", AuditEvent.target_id == type_id)
        .order_by(AuditEvent.created_at.desc()).limit(20)
    ).all()
    return {
        **_row(ftype, discover_plugins()),
        # M9: a check that is off says so on its page.
        "enabled": ftype.kind != "type" or type_id not in disabled_checks(db),
        "now": {
            "open_findings": len(rows),
            "root_causes": sorted(by_group.values(), key=lambda g: (SEVERITIES.index(g["severity"]), -g["affected"]))[:20],
            "root_cause_count": len(by_group),
            "first_seen": iso_z(min(f.first_seen for f, _ in rows)) if rows else None,
            "last_seen": iso_z(max(f.last_seen for f, _ in rows)) if rows else None,
        },
        "history": [_history(e) for e in history],
    }


def _history(event: AuditEvent) -> dict[str, Any]:
    import json as _json

    try:
        detail = _json.loads(event.detail or "{}") if isinstance(event.detail, str) else (event.detail or {})
    except ValueError:
        detail = {}
    return {"at": iso_z(event.created_at), "actor": event.actor_email, "action": event.action,
            "from": detail.get("from") or detail.get("was"), "to": detail.get("to"), "reason": detail.get("reason")}
