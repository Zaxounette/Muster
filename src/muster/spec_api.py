"""Spec routes: read, preview, publish and restore the baselines.

The live spec is versioned in the database (see specstore.py), unless the
deployment locks it to the file (``MUSTER_SPEC_SOURCE=file``), in which case these
routes only read and preview.

Every publish runs the same diff as the preview: rules that cannot be
evaluated and apps that no connector reads are rejected, and a change that
removes access needs a reason. Two routers share that path:

- ``/api/v1/spec``: the whole spec as YAML (the product's editor, CI);
- ``/api/v1/baselines/{id}``: one baseline as JSON, the shape a Terraform
  provider maps to a resource. Each write is one new spec version.
"""

from __future__ import annotations

import json
import re
from typing import Any, overload

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import specstore
from .api import get_spec
from .audit import record
from .config import settings
from .connectors import ConnectorError, World, build_world
from .connectors.base import Person
from .db import get_db
from .models import CoverageGap, SpecVersion
from .security import Principal, require_permission, require_write
from .spec import Spec, SpecError
from .spec_baselines import (
    AddToBaselineRequest,
    BaselineBody,
    DraftRequest,
    MatchRequest,
    baselines_router,
    conditions_of,
    findings_router,
)
from .specdiff import DiffContext, diff_specs, parse_yaml, to_markdown
from .timeutil import iso_z
from .wording import idp_title

router = APIRouter(prefix="/api/v1/spec", tags=["spec"])

__all__ = [
    "AddToBaselineRequest",
    "BaselineBody",
    "DraftRequest",
    "MatchRequest",
    "baselines_router",
    "conditions_of",
    "findings_router",
    "router",
]

MAX_SPEC_BYTES = 256_000
# A publish is refused when the new spec has one of these risks.
BLOCKING = {"no_connector", "invalid_when", "tenant_change"}
BASELINE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")


class PreviewRequest(BaseModel):
    proposed: str = Field(min_length=1, max_length=MAX_SPEC_BYTES)
    # Optional base to compare against (CI: the spec on the target branch).
    # Without it, the preview compares against the spec this server runs.
    current: str | None = Field(default=None, max_length=MAX_SPEC_BYTES)


class PublishRequest(BaseModel):
    yaml: str = Field(min_length=1, max_length=MAX_SPEC_BYTES)
    reason: str = Field(default="", max_length=500)
    # The version the editor started from; a newer live version is a conflict.
    base_version: int | None = None


class RestoreRequest(BaseModel):
    reason: str = Field(default="", max_length=500)
    base_version: int | None = None


def gap_requirements(db: Session) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for gap in db.scalars(select(CoverageGap).where(
        CoverageGap.tenant == settings.tenant, CoverageGap.status == "open"
    )):
        reqs = out.setdefault(gap.app, [])
        if gap.requirement not in reqs:
            reqs.append(gap.requirement)
    return out


def _world_and_people(world: World | None = None, db: Session | None = None) -> tuple[World, list[Person]]:
    if world is None and db is not None:
        from .connector_store import world_for

        try:
            world = world_for(db)
        except ConnectorError as exc:
            raise HTTPException(status_code=503, detail=f"the directory is not available: {exc}") from None
        if world is None:
            raise HTTPException(status_code=503,
                                detail="no integration is set up: add one in Settings > Integrations to read people")
    try:
        world = world or build_world(settings)
        return world, world.people()
    except ConnectorError as exc:
        raise HTTPException(status_code=503, detail=f"the directory is not available: {exc}") from None


def _diff(db: Session, current: Spec, proposed: Spec, world: World | None = None) -> dict[str, Any]:
    world, people = _world_and_people(world, db)
    context = DiffContext(
        supported_apps=world.supported_apps(),
        idp_group_size=lambda group: len(world.idp_group(group)),
        gap_requirements=gap_requirements(db),
        last_use=getattr(world, "last_use", None),
    )
    return diff_specs(current, proposed, people, context)


def _needs_reason(diff: dict[str, Any]) -> bool:
    return diff["summary"]["losses"] > 0 or any(r["code"] == "baseline_removed" for r in diff["risks"])


@overload
def _version_view(row: SpecVersion, *, with_yaml: bool = False) -> dict[str, Any]: ...


@overload
def _version_view(row: None, *, with_yaml: bool = False) -> None: ...


@overload
def _version_view(row: SpecVersion | None, *, with_yaml: bool = False) -> dict[str, Any] | None: ...


def _version_view(row: SpecVersion | None, *, with_yaml: bool = False) -> dict[str, Any] | None:
    if row is None:
        return None
    data = {
        "version": row.version,
        "source": row.source,
        "reason": row.reason,
        "created_by": row.created_by,
        "created_at": iso_z(row.created_at),
        "sha256": row.sha256,
        "summary": json.loads(row.summary or "{}"),
        "restored_from": row.restored_from,
    }
    if with_yaml:
        data["yaml"] = row.yaml
    return data


def _source_for(principal: Principal, request: Request) -> str:
    # The header is a label for the record, not a security check: a session
    # is always the dashboard; a token caller may be the dashboard in legacy mode.
    if principal.kind == "session" or request.headers.get("x-bw-client") == "dashboard":
        return "ui"
    return "api"


def _publish(db: Session, request: Request, principal: Principal, text: str, *,
             reason: str, base_version: int | None, source: str,
             restored_from: int | None = None, action: str = "spec.publish") -> dict[str, Any]:
    try:
        proposed = parse_yaml(text)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=f"spec error: {exc}") from None
    if proposed.tenant != settings.tenant:
        raise HTTPException(status_code=422, detail=f"spec error: the tenant must stay {settings.tenant}")

    # #61: a `when` may name only attributes in the identity provider's profile schema.
    from . import attributes

    schema = attributes.stored(db)
    if schema.known:
        unknown = attributes.unknown_in(proposed, schema.names)
        if unknown:
            listed = "; ".join(f"{a} (baseline {b})" for b, a in unknown[:10])
            raise HTTPException(status_code=422, detail=(
                f"{idp_title()} has no attribute with this name: {listed}. Choose an attribute from the list, "
                "or add it in " + idp_title() + " and select Refresh attributes."))

    diff = _diff(db, get_spec(db), proposed)
    blocking = [r["message"] for r in diff["risks"] if r["code"] in BLOCKING]
    if blocking:
        raise HTTPException(status_code=422, detail="The system cannot publish this spec. " + " ".join(blocking))
    if _needs_reason(diff) and len(reason.strip()) < 5:
        raise HTTPException(status_code=422,
                            detail="This change removes access. Give a reason (5 characters or more).")

    summary = {k: diff["summary"][k] for k in ("gains", "losses", "moved", "baselines_changed", "risks")}
    try:
        row, created = specstore.publish(
            db, text, actor=principal.email, source=source, reason=reason,
            base_version=base_version, summary=summary, restored_from=restored_from,
        )
    except specstore.VersionConflict as exc:
        raise HTTPException(status_code=409, detail=f"Someone published version {exc.current} after you "
                                                    "started. Load it, then make your change again.") from None
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=f"spec error: {exc}") from None
    if created:
        record(db, action, actor=principal, target_type="spec", target_id=str(row.version),
               detail={"version": row.version, "reason": row.reason, "source": source,
                       "restored_from": restored_from, **summary}, request=request)
    db.commit()
    return {"created": created, "version": _version_view(row), "summary": summary}


# --------------------------------------------------------------------------
# Whole spec
# --------------------------------------------------------------------------


@router.get("")
def read_spec(db: Session = Depends(get_db),
              _: Principal = Depends(require_permission("spec:read"))) -> dict[str, Any]:
    spec = get_spec(db)
    row = specstore.latest(db)
    file_text = specstore.read_file()
    return {
        "tenant": spec.tenant,
        "sla_minutes": spec.sla_minutes,
        "leaver_sla_minutes": spec.leaver_sla_minutes,
        "mover_overlap_minutes": spec.mover_overlap_minutes,
        "connector_grace_minutes": dict(spec.connector_grace_minutes),
        "spec": spec.raw,
        "yaml": row.yaml if row is not None else (file_text or ""),
        "path": settings.spec_path,
        "version": _version_view(row),
        # The file changed after it was imported or published.
        "file_differs": bool(row is not None and file_text is not None
                             and specstore.sha256(file_text) != row.sha256),
    }


@router.put("")
def publish_spec(body: PublishRequest, request: Request, db: Session = Depends(get_db),
                 principal: Principal = Depends(require_write("spec:write"))) -> dict[str, Any]:
    return _publish(db, request, principal, body.yaml, reason=body.reason,
                    base_version=body.base_version, source=_source_for(principal, request))


@router.get("/source")
def spec_source(_: Principal = Depends(require_permission("spec:read"))) -> dict[str, Any]:
    """The file as it is on disk (database mode: it may differ from the live spec)."""
    text = specstore.read_file()
    if text is None:
        raise HTTPException(status_code=500, detail="cannot read the spec file")
    return {"path": settings.spec_path, "yaml": text}


@router.get("/versions")
def list_versions(db: Session = Depends(get_db),
                  _: Principal = Depends(require_permission("spec:read"))) -> dict[str, Any]:
    return {"versions": [_version_view(r) for r in specstore.versions(db)]}


def _get_version(db: Session, number: int) -> SpecVersion:
    row = db.scalars(select(SpecVersion).where(
        SpecVersion.tenant == settings.tenant, SpecVersion.version == number
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="no such version")
    return row


@router.get("/versions/{number}")
def read_version(number: int, db: Session = Depends(get_db),
                 _: Principal = Depends(require_permission("spec:read"))) -> dict[str, Any]:
    return _version_view(_get_version(db, number), with_yaml=True)


@router.post("/versions/{number}/restore")
def restore_version(number: int, body: RestoreRequest, request: Request, db: Session = Depends(get_db),
                    principal: Principal = Depends(require_write("spec:write"))) -> dict[str, Any]:
    row = _get_version(db, number)
    reason = body.reason.strip() or f"Restore version {number}"
    return _publish(db, request, principal, row.yaml, reason=reason, base_version=body.base_version,
                    source="restore", restored_from=number, action="spec.restore")


@router.post("/preview", response_model=None)
def preview(
    body: PreviewRequest,
    request: Request,
    format: str = "json",
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("spec:write")),
) -> dict[str, Any]:
    try:
        proposed = parse_yaml(body.proposed)
        current = parse_yaml(body.current) if body.current else get_spec(db)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=f"spec error: {exc}") from None
    diff = _diff(db, current, proposed)
    record(db, "spec.preview", actor=principal, target_type="spec", target_id=None,
           detail={**{k: diff["summary"][k] for k in ("gains", "losses", "moved")},
                   "risks": diff["summary"]["risks"]}, request=request)
    db.commit()
    if format == "markdown":
        return {"markdown": to_markdown(diff), "summary": diff["summary"]}
    return {**diff, "publish": {
        "blocked": [r["message"] for r in diff["risks"] if r["code"] in BLOCKING],
        "needs_reason": _needs_reason(diff),
    }}
