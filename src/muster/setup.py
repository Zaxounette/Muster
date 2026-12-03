"""First-run setup checklist (design critique, Later 13, board 9).

Five steps, computed from what is in the database and the plugin registry. The
core knows no vendors: the choices for each step are the plugins that provide
the capability, with their own label, description and requirements.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .api import get_spec
from .audit import record
from .config import settings
from .connectors.plugin import PluginSpec
from .db import get_db
from .models import AuditEvent, ReconcileRun, SpecVersion
from .security import Principal, require_permission, require_write

router = APIRouter(prefix="/api/v1/setup", tags=["setup"])

REVIEWED = "setup.baselines_reviewed"


def _plugin_card(spec: PluginSpec) -> dict[str, Any]:
    """What a plugin says about itself: label, description, what it needs."""
    needs = sorted({c.requirement for c in spec.capabilities if c.requirement and not c.optional})
    optional = sorted({c.requirement for c in spec.capabilities if c.requirement and c.optional})
    return {
        "id": spec.id,
        "label": spec.label or spec.id,
        "description": spec.description,
        "apps": sorted(spec.apps),
        "needs": needs,
        "optional": optional,
    }


def setup_state(db: Session) -> dict[str, Any]:
    from .connector_store import effective_settings
    from .connectors.plugin import DIRECTORY, discover_plugins, selected_ids

    plugins = discover_plugins()
    enabled = [plugins[pid] for pid in selected_ids(effective_settings(db)) if pid in plugins]
    # Development-only plugins (the synthetic tenant) are not a setup choice.
    real = [p for p in plugins.values() if p.dev_seed is None]
    spec = get_spec(db)
    tenant = settings.tenant

    # 1. HRIS (optional).
    step0 = {
        "key": "hris", "necessary": False, "done": False,
        "enabled": [], "choices": [],
    }

    # 2. The identity provider.
    directory_on = [p for p in enabled if DIRECTORY in p.provides]
    step1 = {
        "key": "directory", "necessary": True, "done": bool(directory_on),
        "enabled": [p.label or p.id for p in directory_on],
        "choices": [_plugin_card(p) for p in real if DIRECTORY in p.provides],
    }

    # 3. Each app the baselines use.
    used = sorted({t.app for b in spec.baselines for t in b.grants})
    covered = {app for p in enabled for app in p.apps}
    step2 = {
        "key": "apps", "necessary": True, "done": bool(directory_on) and bool(used) and set(used) <= covered,
        "blocked": not directory_on,
        "apps_used": used,
        "apps_missing": [a for a in used if a not in covered],
        "choices": [{**_plugin_card(p), "enabled": p in enabled} for p in real if p.apps],
    }

    # 4. The baselines: reviewed when someone changed or confirmed them.
    published = db.scalar(select(func.count(SpecVersion.id)).where(
        SpecVersion.tenant == tenant, SpecVersion.source.in_(("ui", "api", "restore")))) or 0
    confirmed = db.scalars(select(AuditEvent).where(
        AuditEvent.tenant == tenant, AuditEvent.action == REVIEWED).order_by(AuditEvent.created_at.desc()).limit(1)).first()
    step3 = {
        "key": "baselines", "necessary": True, "done": bool(published or confirmed),
        "baselines": len(spec.baselines), "path": settings.spec_path,
        "reviewed_by": confirmed.actor_email if confirmed else None,
    }

    steps = [step1, step2, step3, step0]
    ran = db.scalar(select(func.count(ReconcileRun.id)).where(ReconcileRun.finished_at.is_not(None))) or 0
    return {
        "steps": steps,
        "done": sum(s["done"] for s in steps),
        "total": len(steps),
        "necessary_open": sum(1 for s in steps if s["necessary"] and not s["done"]),
        # M5: the identity provider's name for the UI's own words ("" when none is connected).
        "idp_name": __import__("muster.wording", fromlist=["idp_name"]).idp_name(),
        "connectors": len(enabled),
        "passes": ran,
    }


@router.get("")
def read_setup(db: Session = Depends(get_db),
               _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    return setup_state(db)


@router.post("/baselines-reviewed")
def baselines_reviewed(request: Request, db: Session = Depends(get_db),
                       principal: Principal = Depends(require_write("settings:write"))) -> dict[str, Any]:
    """An admin says the imported baselines agree with the company's rules."""
    record(db, REVIEWED, actor=principal, target_type="spec", target_id=settings.tenant,
           detail={"baselines": len(get_spec(db).baselines)}, request=request)
    db.commit()
    return setup_state(db)
