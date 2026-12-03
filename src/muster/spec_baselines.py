"""Per-baseline (Terraform-friendly) and mover-fix routes (split from spec_api.py, #72)."""

from __future__ import annotations

import ast
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import specstore
from .api import get_spec
from .attributes import AttributeList
from .audit import record
from .config import settings
from .connectors import ConnectorError
from .db import get_db
from .models import Finding, Grant
from .security import Principal, require_permission, require_write
from .spec import SpecError, evaluate_when
from .specdiff import parse_yaml

baselines_router = APIRouter(prefix="/api/v1/baselines", tags=["spec"])
findings_router = APIRouter(prefix="/api/v1/findings", tags=["spec"])

BASELINE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
OPS = {ast.Eq: "is", ast.NotEq: "is_not", ast.In: "is_one_of", ast.NotIn: "is_not_one_of"}


def _live(db: Session) -> tuple[dict[str, Any], int | None]:
    spec = get_spec(db)
    row = specstore.latest(db)
    return json.loads(json.dumps(spec.raw)), (row.version if row else None)


def _baseline_view(raw: dict[str, Any], version: int | None) -> dict[str, Any]:
    return {
        "id": raw.get("id"),
        "when": raw.get("when"),
        "grant": raw.get("grant") or [],
        "spec_version": version,
    }


def _cel_to_py_expr(when: str) -> str:
    """Translate CEL boolean operators (``&&``, ``||``, ``!``) outside string literals to Python."""
    out: list[str] = []
    i = 0
    n = len(when)
    while i < n:
        ch = when[i]
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = when[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(when[i])
                    i += 1
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "&" and i + 1 < n and when[i + 1] == "&":
            out.append(" and ")
            i += 2
            continue
        if ch == "|" and i + 1 < n and when[i + 1] == "|":
            out.append(" or ")
            i += 2
            continue
        if ch == "!" and (i + 1 >= n or when[i + 1] != "="):
            out.append(" not ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def conditions_of(when: str) -> list[dict[str, Any]] | None:
    """`a == "x" && b in ["y", "z"]` (or legacy `and`) as rows; None when the editor cannot show it."""
    translated = _cel_to_py_expr(when).strip()
    try:
        tree = ast.parse(translated, mode="eval").body
    except SyntaxError:
        return None
    parts = tree.values if isinstance(tree, ast.BoolOp) and isinstance(tree.op, ast.And) else [tree]
    rows: list[dict[str, Any]] = []
    for part in parts:
        # Support CEL `!(a in ["x", "y"])` as `is_not_one_of`.
        if (
            isinstance(part, ast.UnaryOp)
            and isinstance(part.op, ast.Not)
            and isinstance(part.operand, ast.Compare)
            and isinstance(part.operand.left, ast.Name)
            and len(part.operand.ops) == 1
            and isinstance(part.operand.ops[0], ast.In)
        ):
            right = part.operand.comparators[0]
            if not isinstance(right, ast.List | ast.Tuple):
                return None
            items = [e.value for e in right.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(items) != len(right.elts):
                return None
            rows.append({"attribute": part.operand.left.id, "op": "is_not_one_of", "value": items})
            continue
        # Support same-attribute CEL `a == "x" || a == "y"` as `is_one_of`.
        if isinstance(part, ast.BoolOp) and isinstance(part.op, ast.Or):
            attr_name: str | None = None
            or_values: list[str] = []
            for branch in part.values:
                if not (
                    isinstance(branch, ast.Compare)
                    and isinstance(branch.left, ast.Name)
                    and len(branch.ops) == 1
                    and isinstance(branch.ops[0], ast.Eq)
                    and isinstance(branch.comparators[0], ast.Constant)
                    and isinstance(branch.comparators[0].value, str)
                ):
                    return None
                if attr_name is None:
                    attr_name = branch.left.id
                elif attr_name != branch.left.id:
                    return None
                or_values.append(branch.comparators[0].value)
            if attr_name is None:
                return None
            rows.append({"attribute": attr_name, "op": "is_one_of", "value": or_values})
            continue
        if not (isinstance(part, ast.Compare) and isinstance(part.left, ast.Name)
                and len(part.ops) == 1 and type(part.ops[0]) in OPS):
            return None
        op = OPS[type(part.ops[0])]
        right = part.comparators[0]
        if op in ("is", "is_not"):
            if not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
                return None
            value: str | list[str] = right.value
        else:
            if not isinstance(right, ast.List | ast.Tuple):
                return None
            items = [e.value for e in right.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(items) != len(right.elts):
                return None
            value = items
        rows.append({"attribute": part.left.id, "op": op, "value": value})
    return rows


def _baseline_stats(db: Session) -> dict[str, dict[str, Any]]:
    """People with the baseline now, and its open findings, by baseline id."""
    people = dict(db.execute(
        select(Grant.baseline_id, func.count(func.distinct(Grant.person_id)))
        .where(
            Grant.tenant == settings.tenant,
            Grant.lifecycle == "active",
            Grant.expected != "removed",
        )
        .group_by(Grant.baseline_id)
    ).all())
    findings = dict(db.execute(
        select(Grant.baseline_id, func.count(Finding.id))
        .join(Grant, Grant.id == Finding.grant_id)
        .where(Grant.tenant == settings.tenant, Finding.status == "open")
        .group_by(Grant.baseline_id)
    ).all())
    return {
        bid: {"people": people.get(bid, 0), "open_findings": findings.get(bid, 0)}
        for bid in set(people) | set(findings)
    }


@baselines_router.get("")
def list_baselines(
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    data, version = _live(db)
    stats = _baseline_stats(db)
    out = []
    for raw in data.get("baselines") or []:
        view = _baseline_view(raw, version)
        view["conditions"] = conditions_of(str(raw.get("when") or ""))
        view.update(stats.get(str(raw.get("id")), {"people": 0, "open_findings": 0}))
        out.append(view)
    return {"spec_version": version, "baselines": out}


class MatchRequest(BaseModel):
    when: str = Field(default="", max_length=2000)


@baselines_router.post("/match")
def match_people(
    body: MatchRequest,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    """Who a `when` expression matches now, and the values the IdP sends."""
    from .spec_api import _world_and_people

    _world, people = _world_and_people(db=db)
    active = [p for p in people if p.status == "active"]
    values: dict[str, set[str]] = {}
    for person in active:
        for key, value in (person.attributes or {}).items():
            if isinstance(value, str | int | float | bool) and str(value):
                values.setdefault(str(key), set()).add(str(value))
    attributes = {k: sorted(v)[:30] for k, v in sorted(values.items())}
    when = body.when.strip()
    if not when:
        return {"valid": True, "error": None, "count": None, "people": [], "attributes": attributes}
    matched = []
    try:
        for person in active:
            try:
                if evaluate_when(when, dict(person.attributes or {})):
                    matched.append(person.name)
            except SpecError as exc:
                if "unknown attribute" in str(exc):
                    continue
                raise
    except SpecError:
        return {
            "valid": False,
            "error": 'Invalid filter expression. Use comparisons like department == "Engineering".',
            "count": None,
            "people": [],
            "attributes": attributes,
        }
    return {
        "valid": True,
        "error": None,
        "count": len(matched),
        "people": sorted(matched)[:12],
        "attributes": attributes,
    }


class DraftRequest(BaseModel):
    when: str = Field(default="", max_length=2000)
    grant: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    previous_id: str | None = Field(default=None, max_length=80)
    remove: bool = False


@baselines_router.get("/discover")
def discover_baselines_route(
    min_confidence: float = Query(0.7, ge=0.5, le=1.0),
    min_cohort_size: int = Query(2, ge=1, le=50),
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    """Discover candidate baselines from active DirectoryAccount memberships."""
    from .baseline_discovery import discover_baselines_report

    return discover_baselines_report(
        db,
        settings.tenant,
        min_confidence=min_confidence,
        min_cohort_size=min_cohort_size,
    )


@baselines_router.get("/attributes")
def attribute_list(
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    """#61: the attribute names a baseline may read, from the identity provider's profile schema."""
    from . import attributes

    current = attributes.stored(db)
    if current.read_at is None and current.error is None:
        current = _refresh_attributes(db)
    return current.as_dict()


@baselines_router.post("/attributes/refresh")
def attribute_refresh(
    db: Session = Depends(get_db),
    _: Principal = Depends(require_write("spec:write")),
) -> dict[str, Any]:
    """#61: read the profile schema now."""
    return _refresh_attributes(db).as_dict()


def _refresh_attributes(db: Session) -> AttributeList:
    from . import attributes
    from .connector_store import world_for

    try:
        world = world_for(db)
    except ConnectorError as exc:
        return attributes.refresh(db, None, error=str(exc))
    return attributes.refresh(db, world)


@baselines_router.post("/{baseline_id}/draft")
def draft_baseline(
    baseline_id: str,
    body: DraftRequest,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    """The whole spec as YAML with this one baseline changed. Publishes nothing."""
    if not BASELINE_ID.match(baseline_id):
        raise HTTPException(
            status_code=422,
            detail="A baseline name uses a-z, 0-9, '.', '_' and '-' (80 characters or fewer).",
        )
    data, _version = _live(db)
    baselines = data.get("baselines") or []
    old_id = body.previous_id or baseline_id
    index = next((i for i, b in enumerate(baselines) if b.get("id") == old_id), None)
    if body.remove:
        if index is None:
            raise HTTPException(status_code=404, detail="no such baseline")
        baselines.pop(index)
    else:
        if not body.when.strip():
            raise HTTPException(status_code=422, detail="Add a condition: who matches this baseline.")
        if not body.grant:
            raise HTTPException(status_code=422, detail="Add the access this baseline gives.")
        clash = next((b for b in baselines if b.get("id") == baseline_id), None)
        if clash is not None and baseline_id != old_id:
            raise HTTPException(status_code=422, detail=f"A baseline named {baseline_id} exists.")
        if index is None and body.previous_id:
            raise HTTPException(status_code=404, detail="no such baseline")
        entry = {
            "id": baseline_id,
            "when": body.when.strip(),
            "grant": [{k: v for k, v in g.items() if v not in (None, "")} for g in body.grant],
        }
        if index is None:
            baselines.append(entry)
        else:
            baselines[index] = entry
    data["baselines"] = baselines
    text = specstore.dump(data)
    try:
        parse_yaml(text)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=f"spec error: {exc}") from None
    return {"yaml": text}


@baselines_router.post("/{baseline_id}/preview")
def preview_baseline(
    baseline_id: str,
    body: DraftRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("spec:read")),
) -> dict[str, Any]:
    """What this one baseline change does to people. Publishes nothing."""
    from .spec_api import BLOCKING, _diff, _needs_reason, _source_for

    if body.previous_id:
        raise HTTPException(status_code=422, detail="A preview does not rename a baseline.")
    text = draft_baseline(baseline_id, body, db, principal)["yaml"]
    try:
        proposed = parse_yaml(text)
    except SpecError as exc:
        raise HTTPException(status_code=422, detail=f"spec error: {exc}") from None
    diff = _diff(db, get_spec(db), proposed)
    record(
        db,
        "spec.preview",
        actor=principal,
        target_type="baseline",
        target_id=baseline_id,
        detail={
            **{k: diff["summary"][k] for k in ("gains", "losses", "moved")},
            "risks": diff["summary"]["risks"],
            "source": _source_for(principal, request),
        },
        request=request,
    )
    db.commit()
    return {
        "baseline_id": baseline_id,
        "summary": diff["summary"],
        "gains": diff["gains"],
        "losses": diff["losses"],
        "moved": diff["moved"],
        "risks": diff["risks"],
        "publish": {
            "blocked": [r["message"] for r in diff["risks"] if r["code"] in BLOCKING],
            "needs_reason": _needs_reason(diff),
        },
    }


@baselines_router.get("/{baseline_id}")
def read_baseline(
    baseline_id: str,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("spec:read")),
) -> dict[str, Any]:
    data, version = _live(db)
    for raw in data.get("baselines") or []:
        if raw.get("id") == baseline_id:
            return _baseline_view(raw, version)
    raise HTTPException(status_code=404, detail="no such baseline")


class BaselineBody(BaseModel):
    when: str = Field(min_length=1, max_length=2000)
    grant: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    reason: str = Field(default="", max_length=500)
    base_version: int | None = None


@baselines_router.put("/{baseline_id}")
def put_baseline(
    baseline_id: str,
    body: BaselineBody,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("spec:write")),
) -> dict[str, Any]:
    """Create or replace one baseline."""
    from .spec_api import _publish, _source_for, _version_view

    if not BASELINE_ID.match(baseline_id):
        raise HTTPException(
            status_code=422,
            detail="A baseline id uses a-z, 0-9, '.', '_' and '-' (80 characters or fewer).",
        )
    data, version = _live(db)
    entry = {"id": baseline_id, "when": body.when, "grant": body.grant}
    baselines = data.get("baselines") or []
    index = next((i for i, b in enumerate(baselines) if b.get("id") == baseline_id), None)
    if index is not None and baselines[index] == entry:
        if body.base_version is not None and version is not None and body.base_version != version:
            raise HTTPException(status_code=409, detail=f"The live spec is version {version}.")
        row = specstore.latest(db)
        return {
            "created": False,
            "version": _version_view(row),
            "summary": None,
            "baseline": _baseline_view(entry, version),
        }
    if index is None:
        baselines.append(entry)
    else:
        baselines[index] = entry
    data["baselines"] = baselines
    result = _publish(
        db, request, principal, specstore.dump(data),
        reason=body.reason,
        base_version=body.base_version,
        source=_source_for(principal, request),
    )
    return {**result, "baseline": _baseline_view(entry, result["version"]["version"])}


@baselines_router.delete("/{baseline_id}")
def delete_baseline(
    baseline_id: str,
    request: Request,
    reason: str = Query("", max_length=500),
    base_version: int | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("spec:write")),
) -> dict[str, Any]:
    from .spec_api import _publish, _source_for

    data, _version = _live(db)
    baselines = data.get("baselines") or []
    kept = [b for b in baselines if b.get("id") != baseline_id]
    if len(kept) == len(baselines):
        raise HTTPException(status_code=404, detail="no such baseline")
    data["baselines"] = kept
    return _publish(
        db, request, principal, specstore.dump(data),
        reason=reason, base_version=base_version, source=_source_for(principal, request),
    )


class AddToBaselineRequest(BaseModel):
    baseline_id: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=500)
    dry_run: bool = False


def _mover_context(db: Session, finding_id: str) -> dict[str, Any]:
    finding = db.get(Finding, finding_id)
    grant = db.get(Grant, finding.grant_id) if finding else None
    if finding is None or grant is None or grant.tenant != settings.tenant:
        raise HTTPException(status_code=404, detail="finding not found")
    if not (grant.lifecycle == "mover" or (grant.lifecycle == "active" and grant.expected == "removed")):
        raise HTTPException(status_code=422, detail="Only the old access of a mover can go into a baseline.")
    raw = json.loads(json.dumps(get_spec(db).raw))
    old = next((b for b in raw.get("baselines") or [] if b.get("id") == grant.baseline_id), None)
    from .evaluate import find_target, parse_grant_id

    path = parse_grant_id(grant.id)[2] or "auto"
    target = None
    if old is not None:
        spec_old = next((b for b in get_spec(db).baselines if b.id == grant.baseline_id), None)
        parsed = find_target(spec_old.grants, grant.id) if spec_old is not None else None
        if spec_old is not None and parsed is not None:
            index = list(spec_old.grants).index(parsed)
            raw_targets = old.get("grant") or []
            target = raw_targets[index] if index < len(raw_targets) else None
    if target is None:
        raise HTTPException(status_code=409, detail="The spec no longer has this access in the old baseline.")
    current = sorted({g.baseline_id for g in db.scalars(select(Grant).where(
        Grant.tenant == settings.tenant,
        Grant.person_id == grant.person_id,
        Grant.lifecycle == "active",
        Grant.expected != "removed",
    ))})
    by_id = {b.get("id"): b for b in raw.get("baselines") or []}
    options = []
    for baseline_id in current:
        entry = by_id.get(baseline_id)
        if entry is None:
            continue
        has = any(
            (t.get("app"), str(t.get("path", "auto")), t.get("group")) == (grant.app, path, grant.group_name)
            for t in entry.get("grant") or []
        )
        options.append({"baseline_id": baseline_id, "when": entry.get("when"), "has_access": has})
    return {"finding": finding, "grant": grant, "raw": raw, "target": target, "options": options}


@findings_router.get("/{finding_id}/baseline-options")
def baseline_options(
    finding_id: str,
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    ctx = _mover_context(db, finding_id)
    grant = ctx["grant"]
    return {
        "person": {"id": grant.person_id, "name": grant.person_name},
        "access": {
            "app": grant.app,
            "group": grant.group_name,
            "chain": grant.chain,
            "from_baseline": grant.baseline_id,
            "target": ctx["target"],
        },
        "options": ctx["options"],
    }


@findings_router.post("/{finding_id}/add-to-baseline")
def add_to_baseline(
    finding_id: str,
    body: AddToBaselineRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_write("spec:write")),
) -> dict[str, Any]:
    """Fix a misconfigured baseline: give its people the access a mover kept."""
    from .spec_api import _diff, _publish, _source_for, _world_and_people

    ctx = _mover_context(db, finding_id)
    option = next((o for o in ctx["options"] if o["baseline_id"] == body.baseline_id), None)
    if option is None:
        raise HTTPException(status_code=422, detail="Choose one of the person's current baselines.")
    grant = ctx["grant"]
    raw = ctx["raw"]
    if not option["has_access"]:
        entry = next(b for b in raw["baselines"] if b.get("id") == body.baseline_id)
        entry.setdefault("grant", []).append(dict(ctx["target"]))
    text = specstore.dump(raw)
    access = f"{grant.app}:{grant.group_name}"
    if body.dry_run:
        world, people = _world_and_people(db=db)
        diff = _diff(db, get_spec(db), parse_yaml(text), world)
        when = next(b.get("when") for b in raw["baselines"] if b.get("id") == body.baseline_id)
        matched = []
        for person in people:
            if person.status != "active":
                continue
            try:
                if evaluate_when(when, person.attributes):
                    matched.append({"id": person.id, "name": person.name, "email": person.email})
            except SpecError:
                continue
        matched.sort(key=lambda m: m["name"])
        gaining = sorted(
            ({"id": g["person"]["id"], "name": g["person"]["name"], "email": g["person"]["email"]}
             for g in diff["gains"] if g["app"] == grant.app and g["group"] == grant.group_name),
            key=lambda m: m["name"],
        )
        gaining_ids = {g["id"] for g in gaining}
        try:
            idp_members = world.idp_group(grant.group_name)
        except ConnectorError:
            idp_members = None
        not_in_idp = [] if idp_members is None else [g for g in gaining if g["id"] not in idp_members]
        live = specstore.latest(db)
        return {
            "baseline_id": body.baseline_id,
            "when": when,
            "access": access,
            "target": ctx["target"],
            "chain": grant.chain,
            "mover": {"id": grant.person_id, "name": grant.person_name},
            "already_in_baseline": option["has_access"],
            "matched": matched,
            "people_gaining": gaining,
            "already_have": [m for m in matched if m["id"] not in gaining_ids],
            "change_yaml": "" if option["has_access"] else specstore.dump(
                {"baselines": [{"id": body.baseline_id, "grant": [ctx["target"]]}]}),
            "spec_version": {"current": live.version if live else None, "next": (live.version + 1) if live else None},
            "summary": diff["summary"],
            "other_changes": len(diff["gains"]) - len(gaining) + diff["summary"]["losses"],
            "not_in_idp_group": not_in_idp if idp_members is not None else None,
            "idp_group": grant.group_name,
            "risks": diff["risks"],
        }
    reason = body.reason.strip() or (
        f"Add {access} to {body.baseline_id}: kept by {grant.person_name} after a move from {grant.baseline_id}"
    )
    result = _publish(
        db, request, principal, text, reason=reason, base_version=None, source=_source_for(principal, request),
    )
    record(
        db,
        "finding.add_to_baseline",
        actor=principal,
        target_type="finding",
        target_id=finding_id,
        detail={
            "baseline_id": body.baseline_id,
            "access": access,
            "from_baseline": grant.baseline_id,
            "spec_version": result["version"]["version"] if result["version"] else None,
        },
        request=request,
    )
    db.commit()
    return {**result, "baseline_id": body.baseline_id, "access": access}
