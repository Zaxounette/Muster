"""Identity join health (S6, 2026-11-16; v0.63.0).

The people directory joins every app account to an IdP person by email. A
join that breaks makes every other check wrong for that person, so on each
full pass the core checks the joins it made. Vendor-neutral: only the
directory rows, never a vendor name. The findings are configuration rows
(plugin id ``directory``) with types from the core catalog.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .connectors.plugin import ConfigIssue, app_label, idp_label
from .models import DirectoryAccount, utcnow
from .spec import Spec, SpecError, evaluate_when
from .textkeys import canonical_base_email, email_key
from .timeutil import iso_z, parse_instant
from .wording import idp_title

IDP = "idp"
ACTIVE = "active"
PLUGIN_ID = "directory"

_PLACEHOLDER_LOCAL = re.compile(
    r"^(no-?e?mail|no-?reply|none|null|n/?a|tbd|tba|unknown|placeholder|changeme|dummy|temp|todo)[0-9._+-]*$")
_RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
_RESERVED_SUFFIXES = (".invalid", ".example", ".localhost")


def normal_name(name: str | None) -> str:
    """A name with case, accents and extra spaces ignored."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.casefold().split())


def is_placeholder(email: str | None) -> bool:
    if not email or "@" not in email:
        return bool(email is not None and email.strip() == "")
    local, _, domain = email.strip().lower().rpartition("@")
    return bool(_PLACEHOLDER_LOCAL.match(local)) or domain in _RESERVED_DOMAINS or \
        domain.endswith(_RESERVED_SUFFIXES) or domain in ("invalid", "localhost")


def _rows(session: Session, tenant: str) -> list[DirectoryAccount]:
    return list(session.scalars(select(DirectoryAccount).where(DirectoryAccount.tenant == tenant)))


def idp_names(rows: list[DirectoryAccount]) -> dict[str, list[DirectoryAccount]]:
    """Active IdP people by normalized name."""
    out: dict[str, list[DirectoryAccount]] = defaultdict(list)
    for row in rows:
        if row.app == IDP and row.status == ACTIVE and normal_name(row.name):
            out[normal_name(row.name)].append(row)
    return out


def _account_emails(row: DirectoryAccount) -> set[str]:
    """Primary email plus any lower-cased aliases stored in attributes."""
    emails = {row.email.strip().lower()} if row.email else set()
    if row.attributes:
        try:
            attrs = json.loads(row.attributes)
        except ValueError:
            attrs = []
        raw_aliases: object = None
        if isinstance(attrs, dict):
            raw_aliases = attrs.get("Aliases")
        elif isinstance(attrs, list):
            for pair in attrs:
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0] == "Aliases":
                    raw_aliases = pair[1]
                    break
        if isinstance(raw_aliases, str):
            emails.update(a.strip().lower() for a in raw_aliases.split(",") if a.strip())
        elif isinstance(raw_aliases, list):
            emails.update(str(a).strip().lower() for a in raw_aliases if str(a).strip())
    return emails


def likely_person(row: DirectoryAccount, idp_emails: set[str],
                  names: dict[str, list[DirectoryAccount]]) -> DirectoryAccount | None:
    """The one IdP person an unjoined active app account most likely is (same name)."""
    if row.app == IDP or row.status != ACTIVE or (_account_emails(row) & idp_emails):
        return None
    matches = names.get(normal_name(row.name), [])
    return matches[0] if len(matches) == 1 else None


def _issue(code: str, subject: str, item: str, *, app: str = IDP, people: tuple[str, ...] = (),
           raw: dict[str, Any] | None = None, shown: str | None = None) -> ConfigIssue:
    return ConfigIssue(code=code, subject=subject[:120], item=item[:180], app=app, people=people,
                       raw=json.dumps(raw, default=str) if raw is not None else None, shown=shown)


@lru_cache(maxsize=1)
def _core_rego_engine() -> Any:
    from .rego.engine import BUILTIN_CHECKS_DIR, RegoEngine

    return RegoEngine((BUILTIN_CHECKS_DIR / "core",))


def _dormant_reason_and_raw(row: DirectoryAccount, now: datetime) -> tuple[str, dict[str, Any]]:
    if row.status != ACTIVE or row.app not in (IDP, "workspace"):
        return "", {}
    cutoff = now - timedelta(days=90)
    attrs = _attr_map(row)
    raw_obj = _raw_map(row)
    last_login = parse_instant(
        attrs.get("Last sign-in") or raw_obj.get("lastLogin") or raw_obj.get("lastLoginTime")
    )
    if last_login is not None and last_login.year <= 1970:
        last_login = None
    created = parse_instant(
        attrs.get("Created") or raw_obj.get("created") or raw_obj.get("creationTime")
    )
    if last_login is not None:
        if last_login >= cutoff:
            return "", {}
        item = f"last sign-in {iso_z(last_login)[:10]} (>90 days ago)"
    elif created is not None:
        if created >= cutoff:
            return "", {}
        item = f"never signed in; created {iso_z(created)[:10]} (>90 days ago)"
    else:
        return "", {}
    raw = raw_obj or {"app": row.app, "id": row.external_id, "email": row.email, "status": row.status}
    return item, raw


def _build_directory_inventory(rows: list[DirectoryAccount], now: datetime) -> dict[str, Any]:
    idp_lbl = idp_label()
    accounts: list[dict[str, Any]] = []
    for row in rows:
        attrs = _attr_map(row)
        dormant_reason, dormant_raw = _dormant_reason_and_raw(row, now)
        accounts.append({
            "app": row.app,
            "app_label": idp_lbl if row.app == IDP else app_label(row.app),
            "external_id": row.external_id,
            "email": row.email or "",
            "raw_email": row.email,
            "email_key": email_key(row.email) if row.email else "",
            "account_emails": sorted(_account_emails(row)),
            "name": row.name or "",
            "normal_name": normal_name(row.name),
            "status": row.status,
            "is_placeholder": is_placeholder(row.email),
            "privilege": row.privilege or "",
            "admin_assignment": str(attrs.get("Admin assignment") or ""),
            "admin_assigned_by": str(attrs.get("Admin assigned by") or ""),
            "admin_direct": attrs.get("Admin direct") == "yes",
            "admin_group_unsupported": attrs.get("Admin group assignment unsupported") == "yes",
            "dormant_reason": dormant_reason,
            "dormant_raw": dormant_raw,
        })
    return {
        "idp_title": idp_title(),
        "accounts": accounts,
    }


def join_issues(session: Session, tenant: str) -> list[tuple[str, ConfigIssue]]:
    rows = _rows(session, tenant)
    idp_rows = [r for r in rows if r.app == IDP]
    if not idp_rows:
        return []  # no IdP read yet: nothing to join against

    inventory = _build_directory_inventory(rows, utcnow())
    issues: list[ConfigIssue] = _core_rego_engine().evaluate(
        inventory,
        only={
            "email_mismatch",
            "duplicate_app_accounts",
            "duplicate_people",
            "placeholder_email",
            "dormant_active_account",
        },
    )

    # #237: +tag sub-addressed shadow accounts in downstream apps.
    idp_by_base: dict[str, DirectoryAccount] = {}
    for r in idp_rows:
        if r.email:
            idp_by_base.setdefault(canonical_base_email(r.email), r)
    active_app_emails = {
        (r.app, email_key(r.email))
        for r in rows if r.app != IDP and r.status == ACTIVE and r.email
    }
    for row in rows:
        if row.app == IDP or row.status != ACTIVE or not row.email:
            continue
        norm = email_key(row.email)
        base = canonical_base_email(row.email)
        if base == norm:
            continue
        base_person = idp_by_base.get(base)
        if base_person is None:
            continue
        raw_payload = {
            "account": {"app": row.app, "id": row.external_id, "email": row.email, "name": row.name, "status": row.status},
            "base_email": base,
            "idp_person": {
                "id": base_person.external_id, "email": base_person.email,
                "name": base_person.name, "status": base_person.status,
            },
        }
        if base_person.status != ACTIVE:
            issues.append(_issue(
                "subaddress_leaver_shadow",
                f"{row.app} account {row.email}",
                f"+tag sub-address of {base_person.status} {idp_title()} user {base_person.email}",
                app=row.app,
                people=(base_person.external_id,),
                raw=raw_payload,
            ))
        elif (row.app, base) in active_app_emails:
            issues.append(_issue(
                "subaddress_leaver_shadow",
                f"{row.app} account {row.email}",
                f"shadow +tag seat alongside primary account {base} in {row.app}",
                app=row.app,
                people=(base_person.external_id,),
                raw=raw_payload,
            ))
    return [(PLUGIN_ID, issue) for issue in issues]


def _attr_map(row: DirectoryAccount) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if row.attributes:
        try:
            attrs = json.loads(row.attributes)
        except ValueError:
            attrs = []
        if isinstance(attrs, dict):
            out.update(attrs)
        elif isinstance(attrs, list):
            for pair in attrs:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    out[str(pair[0])] = pair[1]
    return out


def _raw_map(row: DirectoryAccount) -> dict[str, Any]:
    if not row.raw:
        return {}
    try:
        data = json.loads(row.raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _dormant_active_account_issues(rows: list[DirectoryAccount], now: datetime) -> list[ConfigIssue]:
    """#236: Active Okta/Workspace accounts with >90d no sign-in or >90d created & never signed in."""
    cutoff = now - timedelta(days=90)
    issues: list[ConfigIssue] = []
    for row in rows:
        if row.status != ACTIVE or row.app not in (IDP, "workspace"):
            continue
        attrs = _attr_map(row)
        raw_obj = _raw_map(row)
        last_login = parse_instant(
            attrs.get("Last sign-in") or raw_obj.get("lastLogin") or raw_obj.get("lastLoginTime")
        )
        if last_login is not None and last_login.year <= 1970:
            last_login = None
        created = parse_instant(
            attrs.get("Created") or raw_obj.get("created") or raw_obj.get("creationTime")
        )
        if last_login is not None:
            if last_login >= cutoff:
                continue
            item = f"last sign-in {iso_z(last_login)[:10]} (>90 days ago)"
        elif created is not None:
            if created >= cutoff:
                continue
            item = f"never signed in; created {iso_z(created)[:10]} (>90 days ago)"
        else:
            continue
        issues.append(_issue(
            "dormant_active_account",
            f"{row.app} account {row.email or row.external_id}",
            item,
            app=row.app,
            people=(row.external_id,) if row.app == IDP else (),
            raw=raw_obj or {"app": row.app, "id": row.external_id, "email": row.email, "status": row.status},
        ))
    return issues


# -- S7: admin roles need an approved exception (v0.64.0) -----------------------------


def privilege_unread_issues(world: object) -> list[tuple[str, ConfigIssue]]:
    """#46: a plugin that could not read admin roles; without this row its admins look like none."""
    reads = getattr(world, "privilege_reads", None)
    if not callable(reads):
        return []
    out: list[tuple[str, ConfigIssue]] = []
    for plugin_id, plugin in reads():
        reason = plugin.privilege_unread()
        if not reason:
            continue
        app = str(getattr(plugin, "privilege_app", IDP) or IDP)
        tool = idp_label() if app == IDP else app_label(app)
        out.append((plugin_id, _issue(
            "admin_role_not_read", f"{tool} admin roles", reason, app=app,
            raw={"plugin": plugin_id, "reason": reason}, shown=tool)))
    return out


def config_unread_issues(unread: dict[str, list[Any]]) -> list[tuple[str, ConfigIssue]]:
    """#60: one row per part of a plugin's configuration check whose read failed.

    The part's last risks are kept (not judged this pass); this row says why, so
    a failed read is never only a log line.
    """
    from .connectors.plugin import discover_plugins

    specs = discover_plugins()
    out: list[tuple[str, ConfigIssue]] = []
    for plugin_id, parts in sorted(unread.items()):
        spec = specs.get(plugin_id)
        tool = idp_label() if spec is None or getattr(spec, "idp_label", None) else str(
            getattr(spec, "label", "") or plugin_id)
        for part in parts:
            out.append((plugin_id, _issue(
                "config_not_read", f"{tool} configuration: {part.what}", part.reason,
                raw={"plugin": plugin_id, "part": part.what, "reason": part.reason, "kept": list(part.codes)},
                shown=f"{tool}: {part.what}")))
    return out


def admin_issues(session: Session, tenant: str) -> list[tuple[str, ConfigIssue]]:
    """One row per active account with an admin role; a waiver on it is the exception."""
    rows = _rows(session, tenant)
    inventory = _build_directory_inventory(rows, utcnow())
    issues = _core_rego_engine().evaluate(inventory, only={"admin_role"})
    return [(PLUGIN_ID, issue) for issue in issues]


def unprovisioned_issues(
    session: Session, tenant: str, world: object,
) -> tuple[list[tuple[str, ConfigIssue]], dict[tuple[str, str], str], dict[str, str]]:
    """#53: active app accounts whose email matches an active IdP user with no app assignment.

    Returns (issues, account_proof_limits, app_proof_limits).
    - Assigned and PROVISIONED -> no row.
    - Assigned but not PROVISIONED (e.g. STAGED) -> proof_limit='app_user_not_provisioned', no finding.
    - Not assigned -> unprovisioned_account ConfigIssue.
    - Unknown to IdP -> skipped here (unmanaged_account owns it).
    - App users unreadable (missing_scope) -> app_proof_limits[app] = proof_limit, no finding.
    """
    lister = getattr(world, "app_assignments", None)
    if not callable(lister):
        return [], {}, {}
    rows = _rows(session, tenant)
    idp_active = {email_key(r.email): r for r in rows if r.app == IDP and r.status == ACTIVE and r.email}
    if not idp_active:
        return [], {}, {}

    issues: list[tuple[str, ConfigIssue]] = []
    account_limits: dict[tuple[str, str], str] = {}
    app_limits: dict[str, str] = {}

    creator_fn = getattr(world, "account_creator", None)
    for app in sorted({r.app for r in rows if r.app != IDP}):
        assignments = lister(app)
        if assignments is None:
            continue
        if assignments.proof_limit:
            app_limits[app] = assignments.proof_limit
            continue
        by_uid = {a.user_id: a for a in assignments.users if a.user_id}
        by_email = {email_key(a.email): a for a in assignments.users if a.email}
        for row in sorted((r for r in rows if r.app == app and r.status == ACTIVE),
                          key=lambda r: (r.email or "", r.external_id)):
            row_email = email_key(row.email) if row.email else ""
            idp_person = idp_active.get(row_email) if row_email else None
            if idp_person is None:
                continue  # unknown to IdP -> unmanaged_account owns it
            assignment = by_uid.get(idp_person.external_id) or (by_email.get(row_email) if row_email else None)
            if assignment is None:
                item = f"active in {app_label(app)} and {idp_label()}, but not assigned to the {app_label(app)} app in {idp_label()}"
                raw: dict[str, Any] = {
                    "account": {"app": app, "id": row.external_id, "email": row.email, "name": row.name},
                    "idp_person": {"id": idp_person.external_id, "email": idp_person.email},
                }
                if callable(creator_fn) and row.email:
                    creator = creator_fn(app, row.email)
                    if creator is not None:
                        kind, detail, _when, ev_raw = creator
                        if kind in ("okta", "person"):
                            item = f"{item} · {detail}"
                            raw["create_event"] = ev_raw
                        elif kind == "missing":
                            account_limits[(app, row.email)] = "usage_not_observed"
                        elif kind == "unreadable":
                            account_limits[(app, row.email)] = "missing_scope"
                issues.append((PLUGIN_ID, _issue(
                    "unprovisioned_account",
                    f"{app} account {row.email or row.external_id}",
                    item,
                    app=app,
                    people=(idp_person.external_id,),
                    raw=raw,
                )))
            elif assignment.status != "PROVISIONED":
                if row.email:
                    account_limits[(app, row.email)] = "app_user_not_provisioned"

    return issues, account_limits, app_limits


def _created_at_from_row(row: DirectoryAccount) -> datetime | None:
    if row.raw:
        try:
            body = json.loads(row.raw)
            if isinstance(body, dict):
                for key in ("created", "creationTime", "createdAt"):
                    dt = parse_instant(body.get(key))
                    if dt is not None:
                        return dt
        except ValueError:
            pass
    if row.attributes:
        try:
            pairs = json.loads(row.attributes)
            if isinstance(pairs, list):
                for pair in pairs:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2 and str(pair[0]).lower() == "created":
                        dt = parse_instant(pair[1])
                        if dt is not None:
                            return dt
        except ValueError:
            pass
    return None


_NON_PROFILE_ATTR_KEYS = frozenset({
    "created", "last sign-in", "status", "aliases", "admin assignment", "admin assigned by",
    "admin direct", "admin group assignment unsupported",
})


def _person_profile_attrs(idp_row: DirectoryAccount) -> dict[str, Any]:
    """Extract profile attributes from an IdP DirectoryAccount for baseline matching."""
    attrs: dict[str, Any] = {}
    raw_obj = _raw_map(idp_row)
    profile = raw_obj.get("profile")
    if isinstance(profile, dict):
        for k, v in profile.items():
            if isinstance(v, (str, int, float, bool)) and k not in ("login", "email"):
                attrs[str(k)] = v
    for k, v in _attr_map(idp_row).items():
        if k.strip().lower() not in _NON_PROFILE_ATTR_KEYS and isinstance(v, (str, int, float, bool)):
            attrs.setdefault(k, v)
    return attrs


def rehire_inherited_access_issues(
    session: Session,
    tenant: str,
    spec: Spec,
) -> list[tuple[str, ConfigIssue]]:
    """Detect rehired IdP accounts linked to older app accounts with non-baseline groups.

    Checks inherited groups against the person's *matched* baselines when profile
    attributes are available (falling back to all spec baselines only when no
    profile attributes are stored), and skips bulk IdP migration cohorts where
    >=50% (and >=5) of active IdP accounts were created on the same day.
    """
    rows = _rows(session, tenant)
    idp_active = {email_key(r.email): r for r in rows if r.app == IDP and r.status == ACTIVE and r.email}
    if not idp_active:
        return []

    # Detect bulk IdP migration days (>=5 active IdP users and >=50% created on the same UTC date).
    idp_created_by_email: dict[str, datetime] = {}
    day_counts: dict[str, int] = defaultdict(int)
    for email, idp_row in idp_active.items():
        dt = _created_at_from_row(idp_row)
        if dt is not None:
            idp_created_by_email[email] = dt
            day_counts[dt.strftime("%Y-%m-%d")] += 1
    total_idp_ts = len(idp_created_by_email)
    bulk_migration_days = {
        day for day, count in day_counts.items()
        if total_idp_ts >= 5 and count >= 5 and count / total_idp_ts >= 0.5
    }

    all_baseline_groups: dict[str, set[str]] = defaultdict(set)
    for baseline in spec.baselines:
        for target in baseline.grants:
            all_baseline_groups[target.app].add(target.group.lower())

    person_expected_cache: dict[str, dict[str, set[str]]] = {}

    def _expected_groups_for(email: str, idp_row: DirectoryAccount, app: str) -> set[str]:
        if email not in person_expected_cache:
            profile_attrs = _person_profile_attrs(idp_row)
            if profile_attrs:
                matched_groups: dict[str, set[str]] = defaultdict(set)
                for baseline in spec.baselines:
                    try:
                        if evaluate_when(baseline.when, profile_attrs):
                            for target in baseline.grants:
                                matched_groups[target.app].add(target.group.lower())
                    except SpecError:
                        continue
                person_expected_cache[email] = matched_groups
            else:
                person_expected_cache[email] = all_baseline_groups
        return person_expected_cache[email].get(app, set())

    issues: list[tuple[str, ConfigIssue]] = []
    for row in sorted((r for r in rows if r.app != IDP and r.status == ACTIVE and r.email),
                      key=lambda r: (r.app, email_key(r.email), r.external_id)):
        email = email_key(row.email)
        matched_idp = idp_active.get(email)
        if matched_idp is None:
            continue
        idp_created = idp_created_by_email.get(email)
        app_created = _created_at_from_row(row)
        if idp_created is None or app_created is None:
            continue
        if idp_created.strftime("%Y-%m-%d") in bulk_migration_days:
            continue
        if (idp_created - app_created) <= timedelta(days=7):
            continue
        try:
            app_groups = json.loads(row.groups) if row.groups else []
        except ValueError:
            app_groups = []
        if not isinstance(app_groups, list):
            app_groups = []
        expected = _expected_groups_for(email, matched_idp, row.app)
        non_baseline = sorted({
            str(g) for g in app_groups
            if str(g).lower() not in expected and str(g).lower().split("@", 1)[0] not in expected
        })
        if not non_baseline:
            continue
        gap_days = (idp_created - app_created).days
        issues.append((PLUGIN_ID, _issue(
            "rehire_inherited_access",
            f"{row.app} account {email}",
            f"{idp_label()} account created {gap_days}d after {app_label(row.app)} account; "
            f"retains non-baseline groups: {', '.join(non_baseline[:5])}",
            app=row.app,
            people=(matched_idp.external_id,),
            raw={
                "email": email,
                "app": row.app,
                "idp_created": idp_created.isoformat(),
                "app_created": app_created.isoformat(),
                "non_baseline_groups": non_baseline,
            },
        )))
    return issues


def _norm_group_key(name: str) -> str:
    cleaned = name.strip().lower().lstrip("@")
    if "@" in cleaned:
        cleaned = cleaned.split("@", 1)[0]
    return cleaned


def ungoverned_group_membership_issues(
    session: Session,
    tenant: str,
    spec: Spec,
) -> list[tuple[str, ConfigIssue]]:
    """Flag active users belonging to any group not declared in any baseline (1 test per tool)."""
    rows = _rows(session, tenant)
    if not rows:
        return []

    idp_by_email: dict[str, str] = {
        email_key(r.email): r.external_id
        for r in rows
        if r.app == IDP and r.email
    }
    idp_status_by_email: dict[str, str] = {
        email_key(r.email): r.status
        for r in rows
        if r.app == IDP and r.email
    }

    all_declared: set[str] = set()
    declared_by_app: dict[str, set[str]] = defaultdict(set)
    for baseline in spec.baselines:
        for target in baseline.grants:
            norm = _norm_group_key(target.group)
            if not norm:
                continue
            all_declared.add(norm)
            declared_by_app[target.app].add(norm)

    issues: list[tuple[str, ConfigIssue]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        if row.status != ACTIVE or not row.groups:
            continue
        em = email_key(row.email)
        if row.app != IDP and em and em in idp_status_by_email and idp_status_by_email[em] != ACTIVE:
            # Departed/suspended IdP users are already tracked by leaver exit checks.
            continue
        try:
            raw_groups = json.loads(row.groups)
        except ValueError:
            continue
        if not isinstance(raw_groups, list) or not raw_groups:
            continue

        allowed = all_declared if row.app == IDP else declared_by_app.get(row.app, set())
        who = row.email or row.external_id
        people: tuple[str, ...]
        if row.app == IDP:
            people = (row.external_id,)
        elif em and em in idp_by_email:
            people = (idp_by_email[em],)
        else:
            people = ()

        for g in raw_groups:
            group_str = str(g).strip()
            if not group_str:
                continue
            norm = _norm_group_key(group_str)
            if norm in allowed:
                continue
            dedup_key = (row.app, who.lower(), group_str.lower())
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            issues.append((PLUGIN_ID, _issue(
                "ungoverned_group_membership",
                f"{who} · {group_str}",
                f"group {group_str} is not declared in any baseline",
                app=row.app,
                people=people,
                raw={
                    "app": row.app,
                    "account_id": row.external_id,
                    "email": row.email,
                    "group": group_str,
                },
            )))
    return issues
