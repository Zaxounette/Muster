"""Inventory DB sync and database-backed World implementation (#114).

Persists normalized vendor state into ``inventory_entities`` and deduplicated
raw payloads into ``evidence_blobs``, allowing policy evaluation via
``InventoryDbWorld`` with zero outbound vendor HTTP calls.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .connectors.base import Observation, Person, PushMapping, Stage, Usage, World
from .connectors.plugin import (
    Account,
    ConfigAuditContext,
    ConfigIssue,
    push_mapping_of,
    rule_status_of,
)
from .evaluate.core import STILL_ACTIVE_STATUSES
from .models import EvidenceBlob, InventoryEntity, utcnow
from .spec import GrantTarget, Spec, evaluate_when, when_attributes

if TYPE_CHECKING:
    from .service.helpers import ReconcileSummary

log = logging.getLogger("muster.inventory_db")


@dataclass(frozen=True)
class InventorySyncSummary:
    """Counts and metadata from one ``sync_world_to_inventory`` pass."""

    tenant: str
    scope: str
    entities_upserted: int
    blobs_created: int
    blobs_reused: int
    observed_at: datetime
    sync_run_id: str | None = None


def _entity_id(tenant: str, app: str, entity_type: str, external_id: str) -> str:
    raw = f"{tenant}|{app}|{entity_type}|{external_id}"
    if len(raw) <= 320:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"{tenant}|{app}|{entity_type}|sha:{digest}"


def _cap_external_id(external_id: str) -> str:
    if len(external_id) <= 240:
        return external_id
    digest = hashlib.sha256(external_id.encode("utf-8")).hexdigest()[:32]
    return f"{external_id[:200]}|{digest}"


def _target_key(target: GrantTarget) -> str:
    return (
        f"{target.app}|{target.path}|{target.group}|"
        f"{target.role or ''}|{target.binding or ''}|{target.scope or ''}"
    )


def _json_dumps(data: Any) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def store_evidence_blob(
    db: Session,
    raw_text: str | None,
    *,
    now: datetime | None = None,
    _seen: set[str] | None = None,
) -> str | None:
    """Content-address ``raw_text`` by SHA-256 into ``evidence_blobs``.

    Returns ``None`` when ``raw_text`` is empty or ``None``. Inserts a new
    ``EvidenceBlob`` row only if the SHA-256 digest does not already exist.
    """
    if not raw_text:
        return None
    digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    if _seen is not None and digest in _seen:
        return digest
    existing = db.get(EvidenceBlob, digest)
    if existing is None:
        db.add(
            EvidenceBlob(
                sha256=digest,
                payload_json=raw_text,
                first_seen_at=now or utcnow(),
            )
        )
    if _seen is not None:
        _seen.add(digest)
    return digest


def _upsert_entity(
    db: Session,
    *,
    tenant: str,
    app: str,
    entity_type: str,
    external_id: str,
    email_key: str,
    data: Mapping[str, Any],
    raw_sha256: str | None,
    observed_at: datetime,
    sync_run_id: str | None,
) -> None:
    eid = _entity_id(tenant, app, entity_type, external_id)
    capped_ext = _cap_external_id(external_id)
    payload = _json_dumps(data)
    row = db.get(InventoryEntity, eid)
    if row is None:
        db.add(
            InventoryEntity(
                id=eid,
                tenant=tenant,
                app=app,
                entity_type=entity_type,
                external_id=capped_ext,
                email_key=email_key,
                data_json=payload,
                raw_sha256=raw_sha256,
                observed_at=observed_at,
                sync_run_id=sync_run_id,
            )
        )
    else:
        row.external_id = capped_ext
        row.email_key = email_key
        row.data_json = payload
        row.raw_sha256 = raw_sha256
        row.observed_at = observed_at
        row.sync_run_id = sync_run_id


def _serialize_observation(
    db: Session,
    obs: Observation,
    *,
    now: datetime,
    seen_blobs: set[str],
    usage: Usage | None = None,
) -> tuple[dict[str, Any], int, int]:
    created = 0
    reused = 0
    stages_data: list[dict[str, Any]] = []
    for st in obs.stages:
        raw_sha: str | None = None
        if st.raw:
            was_known = _blob_exists(db, st.raw, seen_blobs)
            raw_sha = store_evidence_blob(db, st.raw, now=now, _seen=seen_blobs)
            if raw_sha is not None:
                if was_known:
                    reused += 1
                else:
                    created += 1
        stages_data.append({
            "kind": st.kind,
            "name": st.name,
            "status": st.status,
            "detail": st.detail,
            "evidence": st.evidence,
            "note": st.note,
            "caused_by": st.caused_by,
            "gap": st.gap,
            "proof_limit": st.proof_limit,
            "raw_sha256": raw_sha,
        })
    usage_data: dict[str, Any] | None = None
    if usage is not None:
        usage_sha: str | None = None
        if usage.raw:
            was_known = _blob_exists(db, usage.raw, seen_blobs)
            usage_sha = store_evidence_blob(db, usage.raw, now=now, _seen=seen_blobs)
            if usage_sha is not None:
                if was_known:
                    reused += 1
                else:
                    created += 1
        usage_data = {
            "at": usage.at.isoformat() if usage.at else None,
            "since": usage.since.isoformat() if usage.since else None,
            "source": usage.source,
            "note": usage.note,
            "raw_sha256": usage_sha,
            "lookback_days": usage.lookback_days,
        }
    return (
        {
            "stages": stages_data,
            "age_minutes": obs.age_minutes,
            "cause": obs.cause,
            "expected": obs.expected,
            "actual": obs.actual,
            "usage": usage_data,
        },
        created,
        reused,
    )


def _blob_exists(db: Session, raw_text: str, seen_blobs: set[str]) -> bool:
    digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    return digest in seen_blobs or db.get(EvidenceBlob, digest) is not None


def _build_config_context(
    spec: Spec,
    people: list[Person],
    accounts: list[Account],
) -> ConfigAuditContext:
    attributes: set[str] = set()
    for baseline in spec.baselines:
        attributes |= when_attributes(baseline.when)
    active_emails = frozenset(
        p.email.strip().lower()
        for p in people
        if p.status in STILL_ACTIVE_STATUSES and p.email
    )
    app_active: dict[str, set[str]] = {}
    for acct in accounts:
        if acct.status == "active" and acct.app and acct.email:
            app_active.setdefault(acct.app, set()).add(acct.email.strip().lower())
    return ConfigAuditContext(
        attributes=frozenset(attributes),
        groups=frozenset(t.group for b in spec.baselines for t in b.grants),
        grants=frozenset((t.app, t.path, t.group) for b in spec.baselines for t in b.grants),
        scopes=frozenset(t.scope for b in spec.baselines for t in b.grants if t.scope),
        active_emails=active_emails,
        target_bindings=frozenset(
            (t.app, t.path, t.scope or "", t.binding or "")
            for b in spec.baselines
            for t in b.grants
        ),
        app_active_emails={k: frozenset(v) for k, v in app_active.items()},
        expected_ous=frozenset(
            (t.group, t.expected_ou)
            for b in spec.baselines
            for t in b.grants
            if t.app == "workspace" and t.expected_ou
        ),
    )


def sync_world_to_inventory(
    db: Session,
    spec: Spec,
    world: World,
    *,
    scope: str = "full",
    apps: set[str] | None = None,
    person_ids: set[str] | None = None,
    skip_targets: set[tuple[str, str, str]] | None = None,
    sync_run_id: str | None = None,
    now: datetime | None = None,
) -> InventorySyncSummary:
    """Persist normalized entities and deduplicated raw evidence from ``world``."""
    ts = now or utcnow()
    tenant = spec.tenant
    seen_blobs: set[str] = set()
    entities_upserted = 0
    blobs_created = 0
    blobs_reused = 0

    def _store_blob(raw_text: str | None) -> str | None:
        nonlocal blobs_created, blobs_reused
        if not raw_text:
            return None
        existed = _blob_exists(db, raw_text, seen_blobs)
        sha = store_evidence_blob(db, raw_text, now=ts, _seen=seen_blobs)
        if sha is not None:
            if existed:
                blobs_reused += 1
            else:
                blobs_created += 1
        return sha

    supported = set(world.supported_apps())
    dir_source_fn = getattr(world, "directory_source", None)
    dir_source = str(dir_source_fn()) if callable(dir_source_fn) else "idp"
    person_groups_fn = getattr(world, "person_groups", None)
    pgroups: dict[str, list[str]] | None = None
    if callable(person_groups_fn):
        try:
            raw_pg = person_groups_fn()
            if isinstance(raw_pg, dict):
                pgroups = {str(k): list(v) for k, v in raw_pg.items()}
        except Exception:
            log.debug("person_groups() failed during inventory sync", exc_info=True)

    is_full_sync = apps is None and person_ids is None and not skip_targets
    if is_full_sync:
        # Full sync replaces the tenant's inventory snapshot so hard-deleted
        # entities never linger (content-addressed evidence_blobs stay intact).
        db.execute(delete(InventoryEntity).where(InventoryEntity.tenant == tenant))
        db.flush()

    # Merge supported_apps with any existing meta row when doing a scoped sync.
    meta_id = _entity_id(tenant, "idp", "meta", "world")
    existing_meta = None if is_full_sync else db.get(InventoryEntity, meta_id)
    merged_supported = set(supported)
    if existing_meta is not None:
        try:
            prev_meta = json.loads(existing_meta.data_json or "{}")
            merged_supported |= set(prev_meta.get("supported_apps") or ())
            if pgroups is None and isinstance(prev_meta.get("person_groups"), dict):
                pgroups = prev_meta["person_groups"]
        except ValueError:
            pass
    _upsert_entity(
        db,
        tenant=tenant,
        app="idp",
        entity_type="meta",
        external_id="world",
        email_key="",
        data={
            "supported_apps": sorted(merged_supported),
            "directory_source": dir_source,
            "person_groups": pgroups,
        },
        raw_sha256=None,
        observed_at=ts,
        sync_run_id=sync_run_id,
    )
    entities_upserted += 1

    # 1. People
    all_people = list(world.people())
    people_to_sync = (
        [p for p in all_people if p.id in person_ids]
        if person_ids is not None
        else all_people
    )
    for person in people_to_sync:
        raw_sha = _store_blob(person.raw)
        _upsert_entity(
            db,
            tenant=tenant,
            app="idp",
            entity_type="person",
            external_id=person.id,
            email_key=(person.email or "").strip().lower(),
            data={
                "id": person.id,
                "name": person.name,
                "email": person.email,
                "status": person.status,
                "attributes": dict(person.attributes),
                "status_changed": person.status_changed.isoformat() if person.status_changed else None,
                "privilege": person.privilege,
                "source_idp": person.source_idp,
            },
            raw_sha256=raw_sha,
            observed_at=ts,
            sync_run_id=sync_run_id,
        )
        entities_upserted += 1

    # 2. IdP groups referenced in spec.baselines
    unique_groups = sorted({t.group for b in spec.baselines for t in b.grants})
    for group in unique_groups:
        try:
            members = sorted(world.idp_group(group))
        except Exception:
            log.debug("idp_group(%s) failed during inventory sync", group, exc_info=True)
            continue
        _upsert_entity(
            db,
            tenant=tenant,
            app="idp",
            entity_type="idp_group",
            external_id=group,
            email_key="",
            data={"group": group, "member_ids": members},
            raw_sha256=None,
            observed_at=ts,
            sync_run_id=sync_run_id,
        )
        entities_upserted += 1

    # 3. Push mappings for every unique (group, app) in spec.baselines
    unique_push = sorted({
        (t.group, t.app)
        for b in spec.baselines
        for t in b.grants
        if apps is None or t.app in apps
    })
    for group, target_app in unique_push:
        try:
            pm = push_mapping_of(world.push_mapping, group, target_app)
        except Exception:
            log.debug("push_mapping(%s, %s) failed during inventory sync", group, target_app, exc_info=True)
            continue
        raw_sha = _store_blob(pm.raw)
        _upsert_entity(
            db,
            tenant=tenant,
            app=target_app,
            entity_type="push_mapping",
            external_id=f"{group}|{target_app}",
            email_key="",
            data={
                "group": group,
                "app": target_app,
                "status": pm.status,
                "detail": pm.detail,
                "evidence": pm.evidence,
                "note": pm.note,
            },
            raw_sha256=raw_sha,
            observed_at=ts,
            sync_run_id=sync_run_id,
        )
        entities_upserted += 1

    # 4. Rule statuses for every (baseline_id, group) in spec.baselines
    unique_rules = sorted({
        (b.id, t.group)
        for b in spec.baselines
        for t in b.grants
    })
    for baseline_id, group in unique_rules:
        try:
            status = rule_status_of(world.rule_status, baseline_id, group)
        except Exception:
            log.debug("rule_status(%s, %s) failed during inventory sync", baseline_id, group, exc_info=True)
            continue
        _upsert_entity(
            db,
            tenant=tenant,
            app="idp",
            entity_type="rule_status",
            external_id=f"{baseline_id}|{group}",
            email_key="",
            data={"baseline_id": baseline_id, "group": group, "status": status},
            raw_sha256=None,
            observed_at=ts,
            sync_run_id=sync_run_id,
        )
        entities_upserted += 1

    # 5. Observations (active + exit) and app_members for active spec targets
    active_people = [p for p in people_to_sync if p.status in STILL_ACTIVE_STATUSES]
    inactive_people = [p for p in people_to_sync if p.status not in STILL_ACTIVE_STATUSES]
    observe_exit_fn = getattr(world, "observe_exit", None)
    app_members_fn = getattr(world, "app_members", None)
    last_use_fn = getattr(world, "last_use", None)

    seen_obs: set[tuple[str, str]] = set()
    seen_exit_obs: set[tuple[str, str]] = set()
    seen_targets: set[str] = set()

    for baseline in spec.baselines:
        matched_active = [p for p in active_people if evaluate_when(baseline.when, p.attributes)]
        for target in baseline.grants:
            if apps is not None and target.app not in apps:
                continue
            if skip_targets and (target.app, target.path, target.group) in skip_targets:
                continue
            if target.app not in supported:
                continue
            tkey = _target_key(target)
            if tkey not in seen_targets and callable(app_members_fn):
                seen_targets.add(tkey)
                try:
                    members_set = app_members_fn(target)
                except Exception:
                    members_set = None
                if members_set is not None:
                    _upsert_entity(
                        db,
                        tenant=tenant,
                        app=target.app,
                        entity_type="app_members",
                        external_id=tkey,
                        email_key="",
                        data={"target_key": tkey, "members": sorted(members_set)},
                        raw_sha256=None,
                        observed_at=ts,
                        sync_run_id=sync_run_id,
                    )
                    entities_upserted += 1

            obs_candidates: list[Person] = list(matched_active)
            if person_ids is not None:
                # Include explicitly requested people even if they no longer match `when` (e.g. movers).
                known_ids = {p.id for p in obs_candidates}
                obs_candidates.extend(p for p in active_people if p.id not in known_ids)
            for person in obs_candidates:
                obs_pair = (tkey, person.id)
                if obs_pair in seen_obs:
                    continue
                seen_obs.add(obs_pair)
                try:
                    obs = world.observe(target, person.id)
                except Exception:
                    log.debug("observe(%s, %s) failed during inventory sync", tkey, person.id, exc_info=True)
                    continue
                usage: Usage | None = None
                if callable(last_use_fn):
                    try:
                        usage = last_use_fn(target, person.id)
                    except Exception:
                        usage = None
                obs_data, c_add, r_add = _serialize_observation(
                    db, obs, now=ts, seen_blobs=seen_blobs, usage=usage
                )
                blobs_created += c_add
                blobs_reused += r_add
                _upsert_entity(
                    db,
                    tenant=tenant,
                    app=target.app,
                    entity_type="observation",
                    external_id=f"{tkey}|{person.id}",
                    email_key=(person.email or "").strip().lower(),
                    data=obs_data,
                    raw_sha256=None,
                    observed_at=ts,
                    sync_run_id=sync_run_id,
                )
                entities_upserted += 1

            if callable(observe_exit_fn):
                for leaver in inactive_people:
                    exit_pair = (tkey, leaver.id)
                    if exit_pair in seen_exit_obs:
                        continue
                    seen_exit_obs.add(exit_pair)
                    try:
                        exit_obs = observe_exit_fn(target, leaver.id)
                    except Exception:
                        log.debug(
                            "observe_exit(%s, %s) failed during inventory sync",
                            tkey,
                            leaver.id,
                            exc_info=True,
                        )
                        continue
                    exit_data, c_add, r_add = _serialize_observation(
                        db, exit_obs, now=ts, seen_blobs=seen_blobs
                    )
                    blobs_created += c_add
                    blobs_reused += r_add
                    _upsert_entity(
                        db,
                        tenant=tenant,
                        app=target.app,
                        entity_type="exit_observation",
                        external_id=f"{tkey}|{leaver.id}",
                        email_key=(leaver.email or "").strip().lower(),
                        data=exit_data,
                        raw_sha256=None,
                        observed_at=ts,
                        sync_run_id=sync_run_id,
                    )
                    entities_upserted += 1

    # 6. Accounts (from world.account_sources())
    synced_accounts: list[Account] = []
    account_sources_fn = getattr(world, "account_sources", None)
    if callable(account_sources_fn):
        try:
            sources = list(account_sources_fn())
        except Exception:
            sources = []
        for plugin_id, source in sources:
            try:
                accts = list(source.accounts())
            except Exception:
                log.debug("accounts() for %s failed during inventory sync", plugin_id, exc_info=True)
                continue
            for acct in accts:
                synced_accounts.append(acct)
                if apps is not None and acct.app not in apps:
                    continue
                if person_ids is not None:
                    allowed_emails = {(p.email or "").strip().lower() for p in people_to_sync}
                    if (acct.email or "").strip().lower() not in allowed_emails:
                        continue
                raw_sha = _store_blob(acct.raw)
                _upsert_entity(
                    db,
                    tenant=tenant,
                    app=acct.app,
                    entity_type="account",
                    external_id=f"{plugin_id}|{acct.app}|{acct.external_id}",
                    email_key=(acct.email or "").strip().lower(),
                    data={
                        "plugin_id": plugin_id,
                        "app": acct.app,
                        "external_id": acct.external_id,
                        "email": acct.email,
                        "name": acct.name,
                        "status": acct.status,
                        "attributes": [[k, v] for k, v in acct.attributes],
                        "groups": list(acct.groups) if acct.groups is not None else None,
                        "privilege": acct.privilege,
                    },
                    raw_sha256=raw_sha,
                    observed_at=ts,
                    sync_run_id=sync_run_id,
                )
                entities_upserted += 1

    # 7. Config issues (from world.config_audits() or world.config_issues())
    if scope == "full" and person_ids is None:
        config_audits_fn = getattr(world, "config_audits", None)
        config_issues_fn = getattr(world, "config_issues", None)
        audit_pairs: list[tuple[str, Any]] = []
        if callable(config_audits_fn):
            try:
                audit_pairs = list(config_audits_fn())
            except Exception:
                audit_pairs = []
        elif callable(config_issues_fn):
            audit_pairs = [("default", world)]

        if audit_pairs:
            ctx = _build_config_context(spec, all_people, synced_accounts)
            if apps is None:
                db.execute(
                    delete(InventoryEntity).where(
                        InventoryEntity.tenant == tenant,
                        InventoryEntity.entity_type == "config_issue",
                    )
                )
            for plugin_id, auditor in audit_pairs:
                try:
                    found_issues = list(auditor.config_issues(ctx))
                except Exception:
                    log.debug("config_issues() for %s failed during inventory sync", plugin_id, exc_info=True)
                    continue
                for idx, issue in enumerate(found_issues):
                    if apps is not None and issue.app not in apps:
                        continue
                    raw_sha = _store_blob(issue.raw)
                    ext = f"{plugin_id}|{issue.code}|{issue.subject}|{idx}"
                    _upsert_entity(
                        db,
                        tenant=tenant,
                        app=issue.app,
                        entity_type="config_issue",
                        external_id=ext,
                        email_key="",
                        data={
                            "plugin_id": plugin_id,
                            "code": issue.code,
                            "subject": issue.subject,
                            "step_kind": issue.step_kind,
                            "app": issue.app,
                            "item": issue.item,
                            "people": list(issue.people),
                            "shown": issue.shown,
                        },
                        raw_sha256=raw_sha,
                        observed_at=ts,
                        sync_run_id=sync_run_id,
                    )
                    entities_upserted += 1

    db.flush()
    return InventorySyncSummary(
        tenant=tenant,
        scope=scope,
        entities_upserted=entities_upserted,
        blobs_created=blobs_created,
        blobs_reused=blobs_reused,
        observed_at=ts,
        sync_run_id=sync_run_id,
    )


class _InventoryAccountSource:
    """In-memory AccountSource backed by InventoryDbWorld."""

    def __init__(self, accounts: list[Account]) -> None:
        self._accounts = accounts

    def accounts(self) -> list[Account]:
        return list(self._accounts)


class _InventoryConfigAudit:
    """In-memory ConfigAudit backed by InventoryDbWorld."""

    def __init__(self, issues: list[ConfigIssue]) -> None:
        self._issues = issues

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        del context
        return list(self._issues)


class InventoryDbWorld:
    """``World`` implementation reading strictly from ``inventory_entities`` + ``evidence_blobs``.

    Makes zero outbound vendor HTTP calls.
    """

    def __init__(self, db: Session, tenant: str) -> None:
        self._db = db
        self._tenant = tenant
        self._loaded = False
        self._blobs: dict[str, str] = {}
        self._supported: set[str] = set()
        self._directory_source: str = "idp"
        self._person_groups: dict[str, list[str]] | None = None
        self._people: list[Person] = []
        self._idp_groups: dict[str, set[str]] = {}
        self._push_mappings: dict[tuple[str, str], PushMapping] = {}
        self._push_by_group: dict[str, PushMapping] = {}
        self._rule_statuses: dict[tuple[str, str], str] = {}
        self._rule_by_baseline: dict[str, str] = {}
        self._observations: dict[str, Observation] = {}
        self._exit_observations: dict[str, Observation] = {}
        self._last_uses: dict[str, Usage] = {}
        self._app_members: dict[str, set[str]] = {}
        self._accounts_by_plugin: dict[str, list[Account]] = {}
        self._issues_by_plugin: dict[str, list[ConfigIssue]] = {}

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        rows = list(
            self._db.scalars(
                select(InventoryEntity).where(InventoryEntity.tenant == self._tenant)
            ).all()
        )
        if not rows:
            return

        # Pre-load all referenced evidence blobs in one query.
        sha_keys: set[str] = {r.raw_sha256 for r in rows if r.raw_sha256}
        parsed_rows: list[tuple[InventoryEntity, dict[str, Any]]] = []
        for row in rows:
            try:
                data = json.loads(row.data_json or "{}")
            except ValueError:
                data = {}
            parsed_rows.append((row, data))
            if row.entity_type in ("observation", "exit_observation"):
                for st in data.get("stages") or ():
                    if isinstance(st, dict) and st.get("raw_sha256"):
                        sha_keys.add(str(st["raw_sha256"]))
                usage = data.get("usage")
                if isinstance(usage, dict) and usage.get("raw_sha256"):
                    sha_keys.add(str(usage["raw_sha256"]))

        if sha_keys:
            for blob in self._db.scalars(
                select(EvidenceBlob).where(EvidenceBlob.sha256.in_(sorted(sha_keys)))
            ).all():
                self._blobs[blob.sha256] = blob.payload_json

        for row, data in parsed_rows:
            etype = row.entity_type
            raw_text = self._blobs.get(row.raw_sha256) if row.raw_sha256 else None

            if etype == "meta" and row.external_id == "world":
                self._supported |= set(data.get("supported_apps") or ())
                if data.get("directory_source"):
                    self._directory_source = str(data["directory_source"])
                if isinstance(data.get("person_groups"), dict):
                    self._person_groups = {
                        str(k): list(v) for k, v in data["person_groups"].items()
                    }
            elif etype == "person":
                self._people.append(
                    Person(
                        id=str(data.get("id") or row.external_id),
                        name=str(data.get("name") or ""),
                        email=str(data.get("email") or ""),
                        status=str(data.get("status") or "active"),
                        attributes=dict(data.get("attributes") or {}),
                        raw=raw_text,
                        status_changed=_parse_dt(data.get("status_changed")),
                        privilege=data.get("privilege"),
                        source_idp=data.get("source_idp"),
                    )
                )
            elif etype == "idp_group":
                grp = str(data.get("group") or row.external_id)
                self._idp_groups[grp] = {str(m) for m in (data.get("member_ids") or ())}
            elif etype == "push_mapping":
                grp = str(data.get("group") or "")
                app = str(data.get("app") or row.app)
                pm = PushMapping(
                    status=str(data.get("status") or "ok"),
                    detail=str(data.get("detail") or ""),
                    evidence=str(data.get("evidence") or ""),
                    note=data.get("note"),
                    raw=raw_text,
                )
                self._push_mappings[(grp, app)] = pm
                self._push_by_group.setdefault(grp, pm)
            elif etype == "rule_status":
                bid = str(data.get("baseline_id") or "")
                grp = str(data.get("group") or "")
                st_val = str(data.get("status") or "active")
                self._rule_statuses[(bid, grp)] = st_val
                self._rule_by_baseline.setdefault(bid, st_val)
            elif etype == "observation":
                obs, usage = self._deserialize_observation(data)
                self._observations[row.external_id] = obs
                if usage is not None:
                    self._last_uses[row.external_id] = usage
                if row.app and row.app != "idp":
                    self._supported.add(row.app)
            elif etype == "exit_observation":
                obs, _ = self._deserialize_observation(data)
                self._exit_observations[row.external_id] = obs
            elif etype == "app_members":
                tkey = str(data.get("target_key") or row.external_id)
                self._app_members[tkey] = {str(m) for m in (data.get("members") or ())}
            elif etype == "account":
                plugin_id = str(data.get("plugin_id") or "inventory")
                attrs = tuple(
                    (str(pair[0]), str(pair[1]))
                    for pair in (data.get("attributes") or ())
                    if isinstance(pair, (list, tuple)) and len(pair) == 2
                )
                groups_raw = data.get("groups")
                groups_val = tuple(str(g) for g in groups_raw) if isinstance(groups_raw, list) else None
                self._accounts_by_plugin.setdefault(plugin_id, []).append(
                    Account(
                        app=str(data.get("app") or row.app),
                        external_id=str(data.get("external_id") or row.external_id),
                        email=str(data.get("email") or ""),
                        name=str(data.get("name") or ""),
                        status=str(data.get("status") or "active"),
                        raw=raw_text,
                        attributes=attrs,
                        groups=groups_val,
                        privilege=data.get("privilege"),
                    )
                )
            elif etype == "config_issue":
                plugin_id = str(data.get("plugin_id") or "inventory")
                self._issues_by_plugin.setdefault(plugin_id, []).append(
                    ConfigIssue(
                        code=str(data.get("code") or ""),
                        subject=str(data.get("subject") or ""),
                        step_kind=data.get("step_kind"),
                        app=str(data.get("app") or row.app),
                        item=str(data.get("item") or ""),
                        people=tuple(str(p) for p in (data.get("people") or ())),
                        raw=raw_text,
                        shown=data.get("shown"),
                    )
                )

    def _deserialize_observation(self, data: dict[str, Any]) -> tuple[Observation, Usage | None]:
        stages: list[Stage] = []
        for item in data.get("stages") or ():
            if not isinstance(item, dict):
                continue
            sha = item.get("raw_sha256")
            raw_text = self._blobs.get(str(sha)) if sha else None
            stages.append(
                Stage(
                    kind=str(item.get("kind") or ""),
                    name=str(item.get("name") or ""),
                    status=str(item.get("status") or "unk"),
                    detail=str(item.get("detail") or ""),
                    evidence=str(item.get("evidence") or ""),
                    note=item.get("note"),
                    caused_by=item.get("caused_by"),
                    gap=item.get("gap"),
                    raw=raw_text,
                    proof_limit=item.get("proof_limit"),
                )
            )
        obs = Observation(
            stages=tuple(stages),
            age_minutes=int(data.get("age_minutes") or 0),
            cause=data.get("cause"),
            expected=str(data.get("expected") or ""),
            actual=str(data.get("actual") or ""),
        )
        usage: Usage | None = None
        u_data = data.get("usage")
        if isinstance(u_data, dict):
            u_sha = u_data.get("raw_sha256")
            usage = Usage(
                at=_parse_dt(u_data.get("at")),
                since=_parse_dt(u_data.get("since")),
                source=str(u_data.get("source") or ""),
                note=u_data.get("note"),
                raw=self._blobs.get(str(u_sha)) if u_sha else None,
                lookback_days=u_data.get("lookback_days"),
            )
        return obs, usage

    # -- World protocol ------------------------------------------------------

    def supported_apps(self) -> set[str]:
        self._ensure_loaded()
        return set(self._supported)

    def people(self) -> list[Person]:
        self._ensure_loaded()
        return list(self._people)

    def idp_group(self, group: str) -> set[str]:
        self._ensure_loaded()
        return set(self._idp_groups.get(group, set()))

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
        self._ensure_loaded()
        if app is not None and (group, app) in self._push_mappings:
            return self._push_mappings[(group, app)]
        if group in self._push_by_group:
            return self._push_by_group[group]
        return PushMapping("ok", "no push mapping recorded in inventory", "inventory")

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        self._ensure_loaded()
        if group is not None and (baseline_id, group) in self._rule_statuses:
            return self._rule_statuses[(baseline_id, group)]
        return self._rule_by_baseline.get(baseline_id, "active")

    def observe(self, target: GrantTarget, person_id: str) -> Observation:
        self._ensure_loaded()
        key = _cap_external_id(f"{_target_key(target)}|{person_id}")
        return self._observations.get(key, Observation())

    # -- Extended World capabilities -----------------------------------------

    def observe_exit(self, target: GrantTarget, person_id: str) -> Observation:
        self._ensure_loaded()
        key = _cap_external_id(f"{_target_key(target)}|{person_id}")
        return self._exit_observations.get(key, Observation())

    def app_members(self, target: GrantTarget) -> set[str] | None:
        self._ensure_loaded()
        key = _cap_external_id(_target_key(target))
        if key not in self._app_members:
            return None
        return set(self._app_members[key])

    def last_use(self, target: GrantTarget, person_id: str) -> Usage | None:
        self._ensure_loaded()
        key = _cap_external_id(f"{_target_key(target)}|{person_id}")
        return self._last_uses.get(key)

    def directory_source(self) -> str:
        self._ensure_loaded()
        return self._directory_source

    def person_groups(self) -> dict[str, list[str]] | None:
        self._ensure_loaded()
        if self._person_groups is not None:
            return {k: list(v) for k, v in self._person_groups.items()}
        if not self._idp_groups:
            return None
        out: dict[str, list[str]] = {}
        for grp, members in self._idp_groups.items():
            for pid in members:
                out.setdefault(pid, []).append(grp)
        return out

    def account_sources(self) -> list[tuple[str, _InventoryAccountSource]]:
        self._ensure_loaded()
        return [
            (plugin_id, _InventoryAccountSource(accts))
            for plugin_id, accts in sorted(self._accounts_by_plugin.items())
        ]

    def config_audits(self) -> list[tuple[str, _InventoryConfigAudit]]:
        self._ensure_loaded()
        return [
            (plugin_id, _InventoryConfigAudit(issues))
            for plugin_id, issues in sorted(self._issues_by_plugin.items())
        ]

    def config_issues(self, context: ConfigAuditContext | None = None) -> list[ConfigIssue]:
        del context
        self._ensure_loaded()
        out: list[ConfigIssue] = []
        for issues in self._issues_by_plugin.values():
            out.extend(issues)
        return out

    def observed_at_by_app(self) -> dict[str, datetime]:
        """Most recent ``observed_at`` timestamp per app in ``inventory_entities``."""
        rows: Iterable[tuple[str, datetime | None]] = self._db.execute(
            select(InventoryEntity.app, func.max(InventoryEntity.observed_at))
            .where(InventoryEntity.tenant == self._tenant)
            .group_by(InventoryEntity.app)
        ).all()
        return {app: ts for app, ts in rows if app and ts is not None}


def evaluate_from_inventory(
    db: Session,
    spec: Spec,
    *,
    scope: str = "full",
) -> ReconcileSummary:
    """Run ``reconcile`` strictly against ``InventoryDbWorld`` (0 vendor HTTP calls)."""
    from .service import reconcile

    return reconcile(db, spec, InventoryDbWorld(db, spec.tenant), scope=scope)
