"""In-process OPA/Rego v1 check evaluator backed by `regopy` (regorus).

Evaluates every executable `.rego` check (built-in `src/muster/checks/**/*.rego`
plus optional user checks in `MUSTER_CUSTOM_CHECKS_DIR`) against Muster's
normalized inventory input and converts each returned finding into a
`ConfigIssue` for the standard `Risk` + `Finding` reconcile pipeline.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import regopy

from ..connectors.plugin import ConfigIssue
from ..evaluate.core import STILL_ACTIVE_STATUSES, GrantResult
from ..spec import Spec, evaluate_when
from ..textkeys import email_key
from .metadata import RegoCheckMeta, RegoMetadataError, parse_rego_file, safe_rego_path

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..connectors.base import World

log = logging.getLogger("muster.rego")

BUILTIN_CHECKS_DIR = Path(__file__).resolve().parent.parent / "checks"


def _extract_expressions(output: Any) -> list[Any]:
    """Extract Python values from a `regopy.Output` object safely."""
    raw_json = str(output)
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return []
    exprs = parsed.get("expressions")
    if not isinstance(exprs, list) or not exprs:
        return []
    first = exprs[0]
    if isinstance(first, list):
        return first
    if isinstance(first, dict):
        return [first]
    return []


class RegoEngine:
    """Loads `.rego` check files and evaluates their `deny` rules via `regopy`."""

    def __init__(self, check_dirs: tuple[Path, ...] = ()) -> None:
        self.check_dirs = check_dirs
        self.checks: dict[str, RegoCheckMeta] = {}
        self._sources: dict[str, str] = {}
        self._load_all()

    def _load_all(self) -> None:
        for base in self.check_dirs:
            if not base.exists() or not base.is_dir():
                continue
            for path in sorted(base.rglob("*.rego")):
                try:
                    resolved = safe_rego_path(base, path)
                    meta = parse_rego_file(path, base_dir=base)
                    text = resolved.read_text(encoding="utf-8")
                except (OSError, RegoMetadataError) as exc:
                    log.warning("skipping invalid rego check %s: %s", path.name, exc)
                    continue
                if not meta.executable:
                    continue
                self.checks[meta.id] = meta
                self._sources[meta.id] = text

    def evaluate(
        self,
        inventory: dict[str, Any],
        *,
        only: set[str] | None = None,
        skip: set[str] | None = None,
    ) -> list[ConfigIssue]:
        """Evaluate all loaded executable `.rego` checks against `inventory`.

        Each check runs in its own isolated `regopy.Interpreter` so one broken
        or misconfigured policy never aborts other checks.
        """
        issues: list[ConfigIssue] = []
        for check_id, meta in sorted(self.checks.items()):
            if only is not None and check_id not in only:
                continue
            if skip is not None and check_id in skip:
                continue
            try:
                interp = regopy.Interpreter()
                interp.add_module(f"{meta.id}.rego", self._sources[check_id])
                interp.set_input_term(json.dumps(inventory))
                out = interp.query(f"data.{meta.package}.deny")
                matches = _extract_expressions(out)
            except Exception as exc:  # noqa: BLE001 - isolate failing Rego policy
                log.warning("rego check %s failed (%s)", check_id, type(exc).__name__)
                continue

            for item in matches:
                if not isinstance(item, dict):
                    continue
                issue = _finding_to_config_issue(meta, item)
                if issue is not None:
                    issues.append(issue)
        return issues


def _finding_to_config_issue(meta: RegoCheckMeta, item: dict[str, Any]) -> ConfigIssue | None:
    subject = str(item.get("subject") or item.get("group") or item.get("user_id") or "").strip()
    detail = str(item.get("item") or item.get("detail") or item.get("reason") or "").strip()
    app = str(item.get("app") or meta.app or "idp").strip()
    if not subject:
        return None
    raw_people = item.get("people")
    if isinstance(raw_people, list):
        people = tuple(str(p) for p in raw_people if p)
    elif item.get("user_id"):
        people = (str(item["user_id"]),)
    else:
        people = ()
    severity = str(item["severity"]).strip() if item.get("severity") else None
    raw_val = item.get("raw")
    if isinstance(raw_val, dict):
        raw = json.dumps(raw_val, sort_keys=True)
    elif isinstance(raw_val, str) and raw_val:
        raw = raw_val
    else:
        raw = None
    step_kind = str(item["step_kind"]).strip() if item.get("step_kind") else None
    shown = str(item["shown"]).strip() if item.get("shown") else None
    return ConfigIssue(
        code=meta.id,
        subject=subject[:160],
        severity=severity,
        step_kind=step_kind,
        app=app,
        item=detail[:200],
        people=people,
        raw=raw,
        shown=shown,
    )


def build_inventory_input(
    spec: Spec,
    world: World,
    results: list[GrantResult],
    session: Session | None = None,
) -> dict[str, Any]:
    """Build the normalized JSON input document passed to Rego checks."""
    everyone = world.people()
    users: dict[str, dict[str, Any]] = {}
    active_users: list[dict[str, Any]] = []
    for p in everyone:
        is_active = p.status in STILL_ACTIVE_STATUSES
        u = {
            "id": p.id,
            "email": p.email,
            "email_key": email_key(p.email),
            "name": p.name,
            "status": p.status,
            "active": is_active,
            "attributes": dict(p.attributes or {}),
        }
        users[p.id] = u
        if is_active:
            active_users.append(u)

    from ..connectors.plugin import app_label
    from ..spec import when_attributes

    baselines: list[dict[str, Any]] = []
    attr_readers: dict[str, list[str]] = {}
    for b in spec.baselines:
        matched_ids = [u["id"] for u in active_users if evaluate_when(b.when, u["attributes"])]
        for attr_name in when_attributes(b.when):
            attr_readers.setdefault(attr_name, []).append(b.id)
        baselines.append(
            {
                "id": b.id,
                "when": b.when,
                "matched_user_ids": matched_ids,
                "grants": [{"app": g.app, "group": g.group, "path": g.path} for g in b.grants],
            }
        )

    baseline_attributes = [
        {"name": name, "baselines": sorted(bl_ids)}
        for name, bl_ids in sorted(attr_readers.items())
    ]

    grants: list[dict[str, Any]] = []
    for g in results:
        grants.append(
            {
                "id": g.id,
                "baseline_id": g.baseline_id,
                "person_id": g.person_id,
                "person_name": g.person_name,
                "person_email": g.person_email,
                "app": g.app,
                "app_label": app_label(g.app),
                "group": g.group,
                "chain": g.chain,
                "result": g.result,
                "phase": g.phase,
                "lifecycle": g.lifecycle,
                "verification": g.verification,
                "hops": [
                    {
                        "kind": h.kind,
                        "name": h.name,
                        "status": h.status,
                        "detail": h.detail,
                        "evidence": h.evidence,
                    }
                    for h in g.hops
                ],
            }
        )

    accounts: list[dict[str, Any]] = []
    if session is not None:
        from sqlalchemy import select

        from ..models import DirectoryAccount

        rows = session.execute(select(DirectoryAccount).where(DirectoryAccount.tenant == spec.tenant)).scalars().all()
        for acc in rows:
            accounts.append(
                {
                    "id": acc.id,
                    "source": acc.source,
                    "app": acc.app,
                    "external_id": acc.external_id,
                    "email": acc.email,
                    "email_key": email_key(acc.email or ""),
                    "status": acc.status,
                }
            )

    return {
        "tenant": spec.tenant,
        "users": users,
        "active_users": active_users,
        "baselines": baselines,
        "baseline_attributes": baseline_attributes,
        "grants": grants,
        "accounts": accounts,
    }


def evaluate_rego_checks(
    spec: Spec,
    world: World,
    results: list[GrantResult],
    session: Session | None = None,
    *,
    custom_dir: str | Path | None = None,
    only: set[str] | None = None,
    skip: set[str] | None = None,
) -> list[ConfigIssue]:
    """Convenience helper to build inventory input and run all executable Rego checks."""
    dirs: list[Path] = [BUILTIN_CHECKS_DIR]
    if custom_dir:
        p = Path(custom_dir)
        if p.exists():
            dirs.append(p)
    engine = RegoEngine(tuple(dirs))
    if not engine.checks:
        return []
    inventory = build_inventory_input(spec, world, results, session)
    return engine.evaluate(inventory, only=only, skip=skip)
