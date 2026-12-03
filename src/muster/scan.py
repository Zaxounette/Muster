"""Ephemeral one-shot CLI scan (`muster scan --once --open`).

Runs a single read-only reconcile pass against a temporary SQLite database
(no Docker, no Postgres, no persistent daemon, no working-directory dependency
on ``alembic.ini``), collects the canonical Tests and Proof Strength views,
and renders a self-contained HTML, Markdown, or JSON report before cleaning up
all temporary database files.
"""

from __future__ import annotations

import logging
import re
import tempfile
import time
import webbrowser
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from . import db as db_module
from .config import settings, tenant_display_name
from .connectors import ConnectorError, build_world
from .connectors.plugin import app_label as plugin_app_label
from .connectors.plugin import discover_plugins, idp_label, selected_ids
from .coverage import coverage_report
from .groups.queries import get_group, list_unified_tests
from .models import NO_BASELINE, Base, DirectoryAccount, Grant, Leaver, SpecVersion, utcnow
from .security import Principal
from .service import reconcile
from .spec import Spec, parse_spec
from .specstore import sha256 as spec_sha256

log = logging.getLogger("muster.scan")

_CLI_PERMISSIONS = frozenset({"findings:read", "spec:read", "connectors:read"})

_EMPTY_SPEC_TEMPLATE = """\
version: 1
tenant: {tenant}
baselines: []
"""


def _bundled_demo_spec_text(tenant: str) -> str:
    """Locate the bundled Acme demo spec when running with --demo."""
    candidates = [
        Path(__file__).resolve().parents[2] / "specs" / "acme.yaml",
        Path("specs/acme.yaml"),
    ]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return _EMPTY_SPEC_TEMPLATE.format(tenant=tenant)


def _load_scan_spec(spec_path: str | None, *, demo: bool, tenant: str) -> tuple[Spec, str, str]:
    """Load the baseline spec for the scan (file, bundled demo, or zero-YAML empty spec)."""
    if spec_path:
        raw_text = Path(spec_path).read_text(encoding="utf-8")
        return parse_spec(yaml.safe_load(raw_text)), raw_text, str(spec_path)
    if demo:
        raw_text = _bundled_demo_spec_text(tenant)
        return parse_spec(yaml.safe_load(raw_text)), raw_text, "demo (bundled)"
    default_path = Path(settings.spec_path)
    if default_path.is_file():
        raw_text = default_path.read_text(encoding="utf-8")
        return parse_spec(yaml.safe_load(raw_text)), raw_text, str(default_path)
    raw_text = _EMPTY_SPEC_TEMPLATE.format(tenant=tenant)
    return parse_spec(yaml.safe_load(raw_text)), raw_text, "zero-yaml"


def _connector_labels(plugin_ids: list[str]) -> list[dict[str, str]]:
    plugins = discover_plugins()
    out: list[dict[str, str]] = []
    for pid in plugin_ids:
        spec = plugins.get(pid)
        label = plugin_app_label(pid) if pid != "demo_data" else "Demo data"
        out.append({"id": pid, "name": label, "description": spec.description if spec else ""})
    return out


def _collect_snapshot(
    session: Session,
    *,
    demo: bool,
    spec_source: str,
    plugin_ids: list[str],
    duration_seconds: float,
) -> dict[str, Any]:
    """Collect the complete scan snapshot from the ephemeral database."""
    tenant = settings.tenant
    principal = Principal(
        kind="cli",
        tenant=tenant,
        role="auditor",
        permissions=_CLI_PERMISSIONS,
        email="muster-scan@local",
        name="Muster CLI",
    )
    tests_resp = list_unified_tests(
        db=session,
        lifecycle="all",
        status="all",
        phase=None,
        app=None,
        kind="all",
        q=None,
        principal=principal,
    )
    items: list[dict[str, Any]] = list(tests_resp.get("items") or [])
    summary: dict[str, Any] = dict(tests_resp.get("summary") or {})

    # Enrich tests with full detail (what happened, fix, members, passing description).
    idp_name = idp_label()

    def _scrub_idp(text: str) -> str:
        return re.sub(r"\bidp\b", idp_name, text)

    enriched_items: list[dict[str, Any]] = []
    for item in items:
        entry = dict(item)
        entry["summary"] = _scrub_idp(str(entry.get("summary") or ""))
        if item.get("status") in ("failing", "pending", "not_provable"):
            try:
                detail = get_group(gid=str(item["id"]), db=session, principal=principal)
                entry["root_kind"] = str((detail.get("root") or {}).get("kind") or "")
                entry["no_baseline"] = str(detail.get("baseline_id") or "") == NO_BASELINE
                entry["what_happened"] = [_scrub_idp(str(s)) for s in (detail.get("what_happened") or [])]
                entry["fix"] = [_scrub_idp(str(s)) for s in (detail.get("fix") or [])]
                entry["members"] = [
                    {
                        "person_name": str((m.get("person") or {}).get("name") or ""),
                        "person_email": str((m.get("person") or {}).get("email") or ""),
                        "lifecycle": str(m.get("lifecycle") or ""),
                        "baseline_id": str(m.get("baseline_id") or ""),
                        "resource": _scrub_idp(str(m.get("resource") or m.get("group") or "")),
                        "resource_type": str(m.get("resource_type") or ""),
                        "resource_url": str(m.get("resource_url") or ""),
                        "detail": _scrub_idp(str(m.get("detail") or m.get("line") or "")),
                        "status": str(m.get("status") or item.get("status") or ""),
                        "overdue_minutes": m.get("overdue_minutes", item.get("overdue_minutes")),
                    }
                    for m in (detail.get("members") or [])[:50]
                ]
                entry["total_members"] = len(detail.get("members") or [])
            except Exception as exc:  # pragma: no cover - defensive enrichment fallback
                log.debug("scan detail enrichment failed for %s: %s", item.get("id"), exc)
                entry["root_kind"] = ""
                entry["no_baseline"] = False
                entry["what_happened"] = [str(entry.get("summary") or "")]
                entry["fix"] = []
                entry["members"] = []
                entry["total_members"] = int(item.get("affected_count") or 0)
        else:
            try:
                detail = get_group(gid=str(item["id"]), db=session, principal=principal)
                ftype_desc = str((detail.get("finding_type") or {}).get("description") or "")
                logic_sum = str((detail.get("logic") or {}).get("summary") or "")
                entry["verifies"] = _scrub_idp(ftype_desc or logic_sum)
                wh = [_scrub_idp(str(s)) for s in (detail.get("what_happened") or []) if str(s).strip()]
                entry["what_happened"] = wh or [_scrub_idp(str(detail.get("summary") or entry.get("summary") or ""))]
            except Exception as exc:  # pragma: no cover - defensive enrichment fallback
                log.debug("scan passing enrichment failed for %s: %s", item.get("id"), exc)
                entry["verifies"] = ""
                entry["what_happened"] = [str(entry.get("summary") or "")]
            entry["fix"] = []
            entry["members"] = []
            entry["total_members"] = 0
        enriched_items.append(entry)

    cov = coverage_report(session, tenant)
    cov_summary = cov.get("summary") or {}
    cov_by_app = [
        {
            "app": str(row.get("app") or ""),
            "app_label": idp_label() if row.get("app") == "idp" else plugin_app_label(str(row.get("app") or "")),
            "total": int(row.get("total") or 0),
            "levels": dict(row.get("levels") or {}),
        }
        for row in (cov.get("by_app") or [])
    ]
    actionable_backlog = [
        {
            "code": str(b.get("code") or ""),
            "label": str(b.get("label") or ""),
            "actor": str(b.get("actor") or ""),
            "explanation": str(b.get("explanation") or ""),
            "next_step": str(b.get("next_step") or ""),
            "grants": int(b.get("grants") or 0),
            "apps": [
                {
                    "app": str(a),
                    "label": idp_label() if a == "idp" else plugin_app_label(str(a)),
                }
                for a in (b.get("apps") or [])
            ],
        }
        for b in (cov.get("backlog") or [])
        if not str(b.get("next_step") or "").strip().lower().startswith("no action now")
    ]

    people_count = int(
        session.scalar(
            select(func.count(func.distinct(DirectoryAccount.email))).where(
                DirectoryAccount.tenant == tenant,
            )
        )
        or 0
    )
    leaver_rows = list(
        session.scalars(
            select(Leaver)
            .where(Leaver.tenant == tenant)
            .order_by(Leaver.left_at.desc(), Leaver.name.asc())
        )
    )
    idp_status_by_email: dict[str, str] = {}
    for acct in session.scalars(
        select(DirectoryAccount).where(
            DirectoryAccount.tenant == tenant,
            DirectoryAccount.app == "idp",
        )
    ):
        if acct.email:
            idp_status_by_email[acct.email.strip().lower()] = str(acct.status or "")
    leavers_list = [
        {
            "person_id": str(lv.person_id),
            "name": str(lv.name or ""),
            "email": str(lv.email or ""),
            "status": str(lv.status or ""),
            "left_at": lv.left_at.strftime("%Y-%m-%d") if lv.left_at else "",
            "idp_status": idp_status_by_email.get(str(lv.email or "").strip().lower(), ""),
        }
        for lv in leaver_rows
    ]
    leavers_count = len(leavers_list)
    grants_count = int(
        session.scalar(select(func.count()).select_from(Grant).where(Grant.tenant == tenant)) or 0
    )

    return {
        "schema_version": 1,
        "mode": "demo" if demo else "live",
        "tenant_name": tenant_display_name(tenant),
        "idp_label": idp_name,
        "spec_source": spec_source,
        "connectors": _connector_labels(plugin_ids),
        "scanned_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "duration_seconds": round(duration_seconds, 2),
        "counts": {
            "people": people_count,
            "leavers": leavers_count,
            "access_entries": grants_count,
        },
        "leavers": leavers_list,
        "summary": summary,
        "tests": enriched_items,
        "coverage": {
            "grants": int(cov_summary.get("grants") or 0),
            "verified_share": float(cov_summary.get("verified_share") or 0.0),
            "levels": dict(cov_summary.get("levels") or {}),
            "by_app": cov_by_app,
            "actionable": actionable_backlog,
        },
    }


def run_ephemeral_scan(
    *,
    demo: bool = False,
    connectors: str | None = None,
    spec_path: str | None = None,
) -> dict[str, Any]:
    """Execute one ephemeral in-memory/temp-SQLite scan and return the structured snapshot."""
    started = time.monotonic()

    orig_db_url = settings.database_url
    orig_connectors = settings.connectors
    orig_plugins = settings.plugins
    orig_spec_path = settings.spec_path
    orig_engine = db_module._engine
    orig_factory = db_module._session_factory

    with tempfile.TemporaryDirectory(prefix="muster-scan-") as tmpdir:
        db_file = Path(tmpdir) / "scan.db"
        temp_url = f"sqlite:///{db_file.as_posix()}"

        if demo:
            settings.connectors = "demo_data"
            settings.plugins = ""
        elif connectors is not None:
            cleaned = connectors.strip()
            if cleaned in ("none", "demo_data", "live"):
                settings.connectors = cleaned  # type: ignore[assignment]
                settings.plugins = ""
            else:
                settings.connectors = "live"
                settings.plugins = cleaned

        if spec_path:
            settings.spec_path = spec_path

        settings.database_url = temp_url
        temp_engine = db_module._build_engine(temp_url)
        temp_factory = sessionmaker(bind=temp_engine, expire_on_commit=False)
        db_module._engine = temp_engine
        db_module._session_factory = temp_factory

        try:
            Base.metadata.create_all(bind=temp_engine)
            spec, raw_spec_text, spec_source = _load_scan_spec(
                spec_path, demo=demo, tenant=settings.tenant
            )

            plugin_ids = selected_ids(settings)
            if not plugin_ids:
                raise ConnectorError(
                    "no connectors configured; set MUSTER_CONNECTORS (or pass --connectors / --demo)"
                )
            world = build_world(settings)

            session = temp_factory()
            try:
                # Seed the loaded spec into the ephemeral DB so queries never depend on CWD.
                session.add(
                    SpecVersion(
                        tenant=settings.tenant,
                        version=1,
                        yaml=raw_spec_text,
                        sha256=spec_sha256(raw_spec_text),
                        source="scan",
                        reason=f"Ephemeral scan ({spec_source})",
                        created_by="muster-scan",
                        created_at=utcnow(),
                        summary="{}",
                    )
                )
                session.commit()
                reconcile(session, spec, world, scope="full")
                duration = time.monotonic() - started
                return _collect_snapshot(
                    session,
                    demo=demo,
                    spec_source=spec_source,
                    plugin_ids=plugin_ids,
                    duration_seconds=duration,
                )
            finally:
                session.close()
        finally:
            temp_engine.dispose()
            db_module._engine = orig_engine
            db_module._session_factory = orig_factory
            settings.database_url = orig_db_url
            settings.connectors = orig_connectors
            settings.plugins = orig_plugins
            settings.spec_path = orig_spec_path


def write_html_report(snapshot: dict[str, Any], output: str | None) -> Path:
    """Render and write the self-contained HTML report, returning its resolved path."""
    from .scan_report import render_html_report

    html_doc = render_html_report(snapshot)
    if output:
        target = Path(output).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        target = Path(tempfile.gettempdir()) / f"muster-scan-{stamp}.html"
    target.write_text(html_doc, encoding="utf-8")
    return target


def open_report_in_browser(path: Path) -> bool:
    """Open the generated HTML report in the user's default browser."""
    return bool(webbrowser.open(path.resolve().as_uri()))
