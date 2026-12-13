"""People directory: every person the connectors know, merged by email.

The identity provider's people come from the existing directory read; app
accounts come from plugins that implement ``AccountSource``. No vendor logic
here: the core only knows apps by the names the plugins give them.

Two kinds of findings come from the directory:

- account exits: a leaver's app account that no baseline covers is checked
  too (Leavers Watch, retained_access when it is still active);
- unmanaged accounts: an active app account the IdP does not know (Baseline
  Watch, ``unmanaged_account``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import settings
from .connectors.base import Person, World
from .db import get_db
from .evaluate import GrantResult, HopResult, LeaverInput
from .models import (
    ACCESS_LIFECYCLES,
    NO_BASELINE,
    DirectoryAccount,
    Finding,
    Grant,
    Risk,
    Watermark,
    sla_minutes_for,
    utcnow,
)
from .redaction import redact
from .redaction import redact as redact_full
from .security import Principal, require_permission
from .spec import Spec
from .subjects import Subject
from .textkeys import email_key
from .timeutil import iso_z
from .wording import idp_title, the_idp

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["directory"])

IDP = "idp"
ACTIVE = "active"
ACCOUNT = "account"


# -- refresh ------------------------------------------------------------------------


def _replace(session: Session, tenant: str, source: str, rows: list[DirectoryAccount], now: datetime) -> None:
    session.execute(delete(DirectoryAccount).where(
        DirectoryAccount.tenant == tenant, DirectoryAccount.source == source))
    seen: set[str] = set()
    for row in rows:
        if row.id in seen:
            continue
        seen.add(row.id)
        session.add(row)
    key = f"accounts:{source}"
    mark = session.get(Watermark, key)
    if mark is None:
        session.add(Watermark(key=key, cursor=now.isoformat()))
    else:
        mark.cursor = now.isoformat()
        mark.updated_at = now


def _row(tenant: str, source: str, app: str, external_id: str, email: str, name: str, status: str,
         raw: str | None, now: datetime, attributes: Iterable[tuple[object, object]] = (),
         groups: Iterable[str] | None = None, privilege: str | None = None,
         source_idp: str | None = None) -> DirectoryAccount:
    return DirectoryAccount(
        id=f"{tenant}:{source}:{app}:{external_id}"[:320], tenant=tenant, source=source,
        source_idp=(source_idp or None) and str(source_idp)[:40],
        app=app,
        external_id=external_id[:200], email=email_key(email)[:320], name=(name or "")[:160],
        status=(status or "unknown").lower()[:24], last_seen=now, raw=redact_full(raw) if raw else raw,  # Q7 (#9): credentials out, no cut
        attributes=json.dumps([[str(k), str(v)] for k, v in attributes]),
        groups=None if groups is None else json.dumps(sorted(set(groups))),
        privilege=(privilege or None) and str(privilege)[:80],
    )


def _idp_attributes(person: Person) -> list[tuple[str, str]]:
    out = [("Status", person.status)]
    for key, value in sorted(person.attributes.items()):
        if value is None or value == "" or isinstance(value, (dict, list, tuple, set)):
            continue
        out.append((key, "yes" if value is True else "no" if value is False else str(value)))
    if person.status_changed:
        out.append(("Status changed", iso_z(person.status_changed)))
    return out


@runtime_checkable
class _NamedDirectory(Protocol):
    """Optional: a world whose people directory names its own source."""

    def directory_source(self) -> str: ...


def refresh_directory(session: Session, world: World, tenant: str, now: datetime | None = None) -> dict[str, int]:
    """Read every account source; replace each source's rows on success."""
    now = now or utcnow()
    counts: dict[str, int] = {}
    idp_source = world.directory_source() if isinstance(world, _NamedDirectory) else IDP
    try:
        people = world.people()
        groups_fn = getattr(world, "person_groups", None)
        try:
            groups = groups_fn() if callable(groups_fn) else None
        except Exception as exc:
            log.warning("directory groups read failed: %s", redact(str(exc)))
            groups = None
        source = f"{idp_source}:{IDP}"
        _replace(session, tenant, source, [
            _row(tenant, source, IDP, p.id, p.email, p.name, p.status, p.raw, now,
                 _idp_attributes(p), None if groups is None else groups.get(p.id, []),
                 getattr(p, "privilege", None),
                 source_idp=getattr(p, "source_idp", None) or idp_source)
            for p in people
        ], now)
        counts[IDP] = len(people)
    except Exception as exc:
        log.warning("directory people read failed: %s", redact(str(exc)))
        counts[IDP] = -1
    sources = getattr(world, "account_sources", None)
    for plugin_id, source in (sources() if callable(sources) else []):
        try:
            accounts = source.accounts()
        except Exception as exc:
            log.warning("account source %s failed: %s", plugin_id, redact(str(exc)))
            counts[plugin_id] = -1
            continue
        _replace(session, tenant, plugin_id, [
            _row(tenant, plugin_id, a.app, a.external_id, a.email, a.name, a.status, a.raw, now,
                 a.attributes, a.groups, getattr(a, "privilege", None))
            for a in accounts
        ], now)
        counts[plugin_id] = len(accounts)
    return counts


# -- findings from the directory -------------------------------------------------------


def _accounts(session: Session, tenant: str) -> list[DirectoryAccount]:
    return list(session.scalars(select(DirectoryAccount).where(DirectoryAccount.tenant == tenant)).all())


def _read_at(row: DirectoryAccount) -> str:
    return f"account list read {row.last_seen:%Y-%m-%d %H:%M}Z"


def account_exit_results(session: Session, spec: Spec, leavers: list[LeaverInput], now: datetime,
                         apps: set[str] | None = None) -> list[GrantResult]:
    """A leaver's app accounts that no baseline covers: active means access remains."""
    if not leavers:
        return []
    by_email: dict[str, list[DirectoryAccount]] = {}
    for row in _accounts(session, spec.tenant):
        if row.app != IDP and row.email:
            by_email.setdefault(row.email, []).append(row)
    results = []
    for leaver in leavers:
        person = leaver.person
        covered = {target.app for _, target in leaver.targets}
        age = max(0, int((now - leaver.left_at).total_seconds() // 60))
        for row in by_email.get(email_key(person.email), []):
            if row.app in covered or (apps is not None and row.app not in apps):
                continue
            active = row.status == ACTIVE
            hops = (
                HopResult("idp_profile", f"{idp_title()} profile", "ok",
                          f"{person.email} · {person.status} since {leaver.left_at:%Y-%m-%d %H:%M}Z",
                          "directory read · the account cannot sign in"),
                HopResult(
                    "app_presence", f"{row.app.title()} account", "drift" if active else "ok",
                    f"account {row.external_id} is {row.status} · no baseline covers it",
                    _read_at(row),
                    "No baseline gives this account, so only the account list proves the exit. "
                    "Deactivate the account in the app." if active else None,
                    raw=row.raw,
                ),
            )
            leaver_sla = sla_minutes_for("leaver", spec, app=row.app)
            results.append(GrantResult(
                id=f"{spec.tenant}:{ACCOUNT}:{row.app}:{person.id}", baseline_id=NO_BASELINE,
                person_id=person.id, person_name=person.name, person_email=person.email,
                app=row.app, group=ACCOUNT, chain=f"{row.app} account",
                result="drifted" if active else "conformant",
                phase=("transient" if (leaver_sla is not None and age < leaver_sla) else "stuck") if active else None,
                region=None, verification="app_presence", expected="removed",
                actual="access remains" if active else "removed", age_minutes=age,
                hops=hops, lifecycle="leaver",
            ))
    return results


def unmanaged_results(session: Session, spec: Spec, now: datetime,
                      apps: set[str] | None = None,
                      world: object | None = None) -> list[GrantResult]:
    """Active app accounts whose email the IdP does not know."""
    rows = _accounts(session, spec.tenant)
    idp_emails = {r.email for r in rows if r.app == IDP and r.email}
    if not idp_emails:
        return []  # no IdP read yet: do not call everyone unmanaged
    from .identity import idp_names, likely_person

    creator_fn = getattr(world, "account_creator", None) if world is not None else None
    names = idp_names(rows)
    results = []
    for row in rows:
        if row.app == IDP or row.status != ACTIVE or (row.email and row.email in idp_emails):
            continue
        if likely_person(row, idp_emails, names) is not None:
            continue  # S6: a broken join (email_mismatch), not an unknown account
        if apps is not None and row.app not in apps:
            continue
        who = row.email or row.external_id
        hops = [
            HopResult(
                "idp_profile", f"{idp_title()} profile", "drift", f"no {idp_title()} user with the email {who}",
                "directory read",
                f"No baseline applies to this account. Remove it from the app, add the person to {the_idp()}, "
                "or accept it with a waiver (for example a guest or a shared mailbox).",
            ),
            HopResult("app_presence", f"{row.app.title()} account", "ok",
                      f"account {row.external_id} is active", _read_at(row), raw=row.raw),
        ]
        if callable(creator_fn) and row.email:
            creator = creator_fn(row.app, row.email)
            if creator is not None:
                kind, detail, _when, ev_raw = creator
                if kind in ("okta", "person"):
                    hops.append(HopResult("evidence", "Created by", "ok", detail, "audit log", raw=ev_raw))
                elif kind == "missing":
                    hops.append(HopResult("evidence", "Created by", "unk", detail, "audit log",
                                          proof_limit="usage_not_observed"))
                elif kind == "unreadable":
                    hops.append(HopResult("evidence", "Created by", "unk", detail, "audit log",
                                          proof_limit="missing_scope"))
        results.append(GrantResult(
            id=f"{spec.tenant}:unmanaged:{row.app}:{row.external_id}"[:200], baseline_id=NO_BASELINE,
            person_id=f"acct:{row.app}:{row.external_id}"[:80], person_name=row.name or who,
            person_email=row.email, app=row.app, group=ACCOUNT, chain=f"{row.app} account",
            result="drifted", phase=None, region=None, verification="app_presence",
            expected=f"known to {the_idp()}", actual=f"not in {the_idp()}", age_minutes=0,
            hops=tuple(hops), lifecycle="unmanaged",
        ))
    return results


# -- API ------------------------------------------------------------------------------


def _lifecycle(lifecycles: set[str]) -> str | None:
    for value in ("leaver", "mover", "active", "unmanaged"):
        if value in lifecycles:
            return value
    return None


def _merge(db: Session) -> tuple[dict[str, dict[str, Any]], list[DirectoryAccount]]:
    tenant = settings.tenant
    rows = _accounts(db, tenant)
    people: dict[str, dict[str, Any]] = {}
    idp_key: dict[str, str] = {}  # IdP person id -> merge key

    def entry(key: str) -> dict[str, Any]:
        return people.setdefault(key, {
            "key": key, "name": "", "email": "", "person_id": None, "idp_status": None,
            "accounts": [], "rows": [], "lifecycles": set(), "grants": 0,
            "findings": {
                "open": 0, "baseline": 0, "leavers": 0,
                "lifecycle_past_sla": 0, "lifecycle_inside_sla": 0, "risks": 0,
            },
        })

    # IdP rows first, so the IdP name wins and person ids are known.
    for row in sorted(rows, key=lambda r: r.app != IDP):
        key = row.email or f"{row.app}:{row.external_id}"
        item = entry(key)
        item["email"] = item["email"] or row.email
        if row.app == IDP:
            item["name"] = row.name
            item["person_id"] = row.external_id
            item["idp_status"] = row.status
            idp_key[row.external_id] = key
        else:
            item["name"] = item["name"] or row.name
        item["rows"].append(row)
        item["accounts"].append({
            "app": row.app, "source": row.source, "external_id": row.external_id,
            "status": row.status, "last_seen": iso_z(row.last_seen),
            **({"source_idp": row.source_idp} if row.source_idp else {}),
        })

    def key_for(person_id: str, email: str | None) -> str:
        return idp_key.get(person_id) or email_key(email) or f"grant:{person_id}"

    def not_a_person(grant: Subject) -> bool:
        # A connector, or a configuration issue that names no person (S1).
        return grant.lifecycle == "connector" or (grant.lifecycle == "config" and grant.person_id.startswith("config:"))

    # M1: a person shows from their access and from the risks that name them.
    subjects = list(db.scalars(select(Grant).where(Grant.tenant == tenant)).all()) +         list(db.scalars(select(Risk).where(Risk.tenant == tenant)).all())
    for grant in subjects:
        if not_a_person(grant):
            continue
        item = entry(key_for(grant.person_id, grant.person_email))
        if grant.lifecycle in ACCESS_LIFECYCLES:
            item["grants"] += 1  # M1: a person's access count is access only
        item["lifecycles"].add(
            "mover" if (grant.lifecycle == "active" and grant.expected == "removed") else grant.lifecycle
        )
        if not item["person_id"]:
            item["person_id"] = grant.person_id
            item["name"] = item["name"] or grant.person_name
            item["email"] = item["email"] or (grant.person_email or "")

    from .subjects import finding_rows

    open_rows = finding_rows(db, tenant, Finding.status == "open")
    for _finding, grant in open_rows:
        if not_a_person(grant):
            continue
        item = entry(key_for(grant.person_id, grant.person_email))
        counts = item["findings"]
        counts["open"] += 1
        counts["leavers" if grant.lifecycle == "leaver" else "baseline"] += 1
        if grant.lifecycle in ACCESS_LIFECYCLES:
            if grant.phase == "stuck":
                counts["lifecycle_past_sla"] += 1
            else:
                counts["lifecycle_inside_sla"] += 1
        else:
            counts["risks"] += 1

    for item in people.values():
        apps = [a for a in item["accounts"] if a["app"] != IDP]
        idp_active = item["idp_status"] == ACTIVE
        flags = []
        if item["idp_status"] is None:
            flags.append("not_in_idp")
        elif not idp_active and any(a["status"] == ACTIVE for a in apps):
            flags.append("active_after_exit")
        elif idp_active and any(a["status"] != ACTIVE for a in apps):
            flags.append("blocked_in_app")
        findings = item["findings"]
        item["lifecycle"] = _lifecycle(item.pop("lifecycles"))
        item["flags"] = flags
        item["account_mark"] = None
        if not item["person_id"] and item["accounts"]:
            first_acc = item["accounts"][0]
            item["person_id"] = f"acct:{first_acc['app']}:{first_acc['external_id']}"[:80]
        item["name"] = item["name"] or item["email"] or item["key"]
        # Where "Open findings" goes: Leavers Watch only when all of the
        # person's open findings are there.
        item["product"] = "leavers" if findings["leavers"] and not findings["baseline"] else "baseline"
    return people, rows


def _public(item: dict[str, Any]) -> dict[str, Any]:
    from .person_page import person_summary_fields

    base = {k: v for k, v in item.items() if k != "rows"}
    base.update(person_summary_fields(item.get("rows", [])))
    return base


def _people_sort_key(p: dict[str, Any]) -> tuple[int, str]:
    f = p["findings"]
    if f["lifecycle_past_sla"] > 0:
        bucket = 0
    elif f["lifecycle_inside_sla"] > 0:
        bucket = 1
    else:
        bucket = 2
    return (bucket, p["name"].lower())


@router.get("/people")
def list_people(db: Session = Depends(get_db),
                _: Principal = Depends(require_permission("findings:read"))) -> dict[str, Any]:
    """Each person, the accounts each connector reads for them, and their findings."""
    people, rows = _merge(db)
    out = sorted((_public(p) for p in people.values()), key=_people_sort_key)
    sources = []
    for mark in db.scalars(select(Watermark).where(Watermark.key.like("accounts:%"))).all():
        source = mark.key.removeprefix("accounts:")
        source_rows = [r for r in rows if r.source == source]
        sources.append({
            "source": source,
            "apps": sorted({r.app for r in source_rows}),
            "accounts": len(source_rows),
            "read_at": mark.cursor + "Z",
        })
    sources.sort(key=lambda s: str(s["source"]))
    return {
        "total": len(out),
        "counts": {
            "not_in_idp": sum("not_in_idp" in p["flags"] for p in out),
            "active_after_exit": sum("active_after_exit" in p["flags"] for p in out),
            "blocked_in_app": sum("blocked_in_app" in p["flags"] for p in out),
            "with_findings": sum(p["findings"]["open"] > 0 for p in out),
        },
        "sources": sources,
        "people": out,
    }


@router.get("/people/detail")
def person_detail(
    key: str | None = Query(None, min_length=1, max_length=400),
    person_id: str | None = Query(None, min_length=1, max_length=200),
    db: Session = Depends(get_db),
    _: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    """One person: the attributes and the groups or teams each tool reads."""
    if not key and not person_id:
        raise HTTPException(status_code=422, detail="key or person_id is required")
    people, _rows = _merge(db)
    item: dict[str, Any] | None = None
    if person_id:
        item = next((p for p in people.values() if p.get("person_id") == person_id), None)
        if item is None:
            item = people.get(person_id)
    if item is None and key:
        item = people.get(key)
        if item is None:
            item = next((p for p in people.values() if p.get("person_id") == key), None)
    if item is None:
        raise HTTPException(status_code=404, detail="person not found")
    tools = []
    for row in sorted(item["rows"], key=lambda r: (r.app != IDP, r.app, r.external_id)):
        tools.append({
            "app": row.app, "source": row.source, "external_id": row.external_id,
            "status": row.status, "last_seen": iso_z(row.last_seen),
            "privilege": row.privilege.strip() if row.privilege else None,
            "attributes": [{"name": n, "value": v} for n, v in json.loads(row.attributes or "[]")],
            "groups": None if row.groups is None else json.loads(row.groups),
            **({"source_idp": row.source_idp} if row.source_idp else {}),
        })
    # M8 (P5): expected access with its arrival, and open risks, above the accounts.
    from .person_page import build_person_profile, person_story

    story = person_story(db, item.get("person_id"))
    profile = build_person_profile(item["rows"], story.get("risks"))
    return {**_public(item), "tools": tools, "profile": profile, **story}
