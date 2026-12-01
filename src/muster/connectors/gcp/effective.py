from __future__ import annotations

import re
from collections.abc import Callable
from functools import partial
from typing import Any, Protocol, runtime_checkable

import httpx

from ..base import Person, Stage, raw_http, raw_json
from .client import GcpConnector, _short, _status_text, _TimedCache, full_resource_name, pick_permission


class CallBudget:
    """At most `limit` calls in any `window` seconds (the quota is not published)."""

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] | None = None) -> None:
        import time

        self.limit, self.window = limit, window
        self._clock = clock or time.monotonic
        self._calls: list[float] = []

    def take(self) -> bool:
        now = self._clock()
        self._calls = [t for t in self._calls if now - t < self.window]
        if len(self._calls) >= self.limit:
            return False
        self._calls.append(now)
        return True


EFFECTIVE_CALLS_PER_MINUTE = 100
ROLE_CACHE_SECONDS = 600


def role_holding(body: dict[str, Any], role: str) -> tuple[str, list[tuple[str, list[str]]]]:
    """Does Troubleshooter's allow explanation show the person in a binding of this role?

    held | not_held | conditional | unknown, and for held: (resource, members
    that matched) per binding. Role level only (the user's decision): the
    permission that the call needed does not decide, and deny policies are
    not read.
    """
    allow = body.get("allowPolicyExplanation") or {}
    held: list[tuple[str, list[str]]] = []
    conditional = unknown = False
    for policy in allow.get("explainedPolicies") or []:
        if not policy.get("bindingExplanations") and not policy.get("fullResourceName"):
            unknown = True  # a policy the caller cannot read
        for binding in policy.get("bindingExplanations") or []:
            if binding.get("role") != role:
                continue
            state = (binding.get("combinedMembership") or {}).get("membership")
            if state == "MEMBERSHIP_MATCHED":
                if binding.get("condition"):
                    conditional = True
                    continue
                via = sorted(k for k, v in (binding.get("memberships") or {}).items()
                             if (v or {}).get("membership") == "MEMBERSHIP_MATCHED")
                held.append((str(policy.get("fullResourceName") or ""), via))
            elif state in ("MEMBERSHIP_UNKNOWN_INFO", "MEMBERSHIP_UNKNOWN_UNSUPPORTED"):
                unknown = True
    if held:
        return "held", held
    if conditional:
        return "conditional", []
    if unknown or allow.get("allowAccessState") == "ALLOW_ACCESS_STATE_UNKNOWN_INFO":
        return "unknown", []
    return "not_held", []


class EffectiveAccess:
    """C1: asks Google whether the person holds the role on the scope (role level only)."""

    def __init__(self, connector: GcpConnector, budget: CallBudget | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        import time

        self._gcp = connector
        self._budget = budget or CallBudget(EFFECTIVE_CALLS_PER_MINUTE)
        self._clock = clock or time.monotonic
        self._roles: dict[str, tuple[float, list[str]]] = {}

    def _permission(self, scope: str, role: str) -> str | None:
        hit = self._roles.get(role)
        if hit is None or self._clock() - hit[0] >= ROLE_CACHE_SECONDS:
            hit = (self._clock(), self._gcp.role_permissions(role))
            self._roles[role] = hit
        return pick_permission(scope, hit[1])

    def stage(self, email: str, scope: str, role: str) -> Stage:
        def limited(detail: str, limit: str, raw: str | None = None, note: str | None = None) -> Stage:
            # Never decides the result: an option that is on must not make a grant unverifiable.
            return Stage("evidence", "Effective access", "unk", detail, "Policy Troubleshooter",
                         note, raw=raw, proof_limit=limit)

        resource = full_resource_name(scope)
        if resource is None:
            return limited(f"not checked: {scope or 'no scope'} is not a project, folder or organization",
                           "read_failed")
        try:
            permission = self._permission(scope, role)
        except httpx.HTTPError as exc:
            return limited(f"not checked: could not read the role {role} ({_status_text(exc)})", "read_failed")
        if permission is None:
            return limited(f"not checked: the role {role} has no permissions", "read_failed")
        if not self._budget.take():
            return limited("not checked in this pass: the limit of "
                           f"{self._budget.limit} calls a minute is reached", "read_failed")
        try:
            # v3 takes the bare email; "user:<email>" gets HTTP 404 (found against a live tenant).
            body = self._gcp.troubleshoot(email, resource, permission)
        except httpx.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            note = ("Turn on the Policy Troubleshooter API in the service account's project."
                    if status == 403 else None)
            return limited(f"not checked: Policy Troubleshooter did not answer ({_status_text(exc)})",
                           "read_failed", note=note)
        raw = raw_json({"role": role, "asked_with": permission, "resource": resource, "response": body})
        state, held = role_holding(body, role)
        evidence = "Policy Troubleshooter · role bindings on the scope and its parents"
        if state == "held":
            where, via = held[0]
            return Stage("effective_access", "Effective access", "ok",
                         f"Google says the person holds {role} on {scope}"
                         + (f" · from {_short(where)}" if where and _short(where) != scope else "")
                         + (f" · through {', '.join(via)}" if via else ""), evidence, raw=raw)
        if state == "not_held":
            return Stage("effective_access", "Effective access", "drift",
                         f"Google says the person does not hold {role} on {scope}", evidence,
                         "No binding of this role on the scope or its parents includes the person.", raw=raw)
        if state == "conditional":
            return limited(f"Google cannot tell for {role}: the binding has a condition",
                           "conditional_binding", raw)
        return limited(f"Google cannot tell for {role}: the service account cannot see all of it",
                       "missing_scope", raw,
                       "Give the service account roles/iam.securityReviewer and the groups read admin privilege.")



@runtime_checkable
class _GroupsOf(Protocol):
    """Optional on the people directory (C2): a person's IdP groups."""

    def groups_of(self, person: Person) -> list[str]: ...


# Google refuses a workforce sign-in when the user is in more than 400 groups (docs).
GROUP_LIMIT = 400
_PLAIN_GROUPS = re.compile(r"""^assertion\.(\w+|attributes\[['"][^'"]+['"]\])$""")


def _short_name(name: str) -> str:
    return (name or "").rstrip("/").rsplit("/", 1)[-1]


def pool_verdict(pool: str, providers: list[dict[str, Any]], record: dict[str, Any] | None,
                 group_value: str) -> tuple[str, str, str | None]:
    """C2: (status, detail, note) for a pool from its providers and, when read, the pool record."""
    if record:
        if record.get("state") == "DELETED":
            return "drift", f"Pool {pool} is deleted: no one can sign in", None
        if record.get("disabled"):
            return "drift", f"Pool {pool} is disabled: no one can sign in", None
    active = [p for p in providers if p.get("state", "ACTIVE") == "ACTIVE" and not p.get("disabled")]
    if not active:
        return "drift", f"Pool {pool} has no active provider: no one can sign in", None
    mapping = [p for p in active if "google.groups" in (p.get("attributeMapping") or {})]
    if not mapping:
        return ("drift", f"No active provider of pool {pool} maps google.groups: tokens carry no groups, "
                "so a group binding never matches", None)
    first = mapping[0]
    expression = (first.get("attributeMapping") or {})["google.groups"]
    detail = f"Pool {pool} · provider {_short_name(first.get('name', ''))} maps google.groups from {expression}"
    notes = []
    for provider in active:
        if provider not in mapping:
            notes.append(f"Provider {_short_name(provider.get('name', ''))} does not map google.groups: "
                         "people who sign in through it get no groups.")
    for provider in mapping:
        expr = (provider.get("attributeMapping") or {})["google.groups"]
        if not _PLAIN_GROUPS.match(str(expr).strip()):
            notes.append(f"Provider {_short_name(provider.get('name', ''))} makes google.groups with an "
                         f"expression ({expr}): check that it keeps the group name {group_value} exactly.")
    for provider in active:
        if provider.get("attributeCondition"):
            notes.append(f"Provider {_short_name(provider.get('name', ''))} has the condition "
                         f"{provider['attributeCondition']}: a person it excludes cannot sign in.")
    return "ok", detail, " ".join(notes) or None


def _duration_text(value: str | None) -> str | None:
    try:
        seconds = int(str(value or "").rstrip("s"))
    except ValueError:
        return None
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return f"{hours} hour" + ("s" if hours != 1 else "")
    return f"{seconds // 60} minutes"


class FederationSetup:
    """C2: what Google holds behind a federation binding: the pool and its providers.

    Reads are kept 10 minutes; the organization id adds the pool state and its
    session length (listing pools needs the organization)."""

    def __init__(self, connector: GcpConnector, organization: str = "", directory: object | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        import time

        self._gcp = connector
        self._org = (organization or "").removeprefix("organizations/").strip()
        self._directory = directory
        self._clock = clock or time.monotonic
        self._records = _TimedCache[list[dict[str, Any]]](self._clock)  # pools and providers
        self._groups = _TimedCache[list[str]](self._clock)  # a person's IdP groups

    def pool_record(self, pool: str) -> dict[str, Any] | None:
        """The pool from the organization's list; None when it is not read."""
        if not self._org:
            return None
        try:
            pools = self._records.get(("pools",), lambda: self._gcp.workforce_pools(self._org))
        except httpx.HTTPError:
            return None
        return next((p for p in pools if _short_name(p.get("name", "")) == pool), None)

    def session_text(self, pools: list[str]) -> str | None:
        for pool in pools:
            text = _duration_text((self.pool_record(pool) or {}).get("sessionDuration"))
            if text:
                return text
        return None

    def stage(self, pools: list[str], group_value: str) -> Stage:
        if not pools:
            return Stage("evidence", "Federation setup", "unk",
                         "not checked: no pool is known for this grant", "no pool",
                         "Add the pool to the grant (pool), or bind the pool's group to the role.")
        results: list[tuple[str, str, str | None, str]] = []
        for pool in pools:
            try:
                providers = self._records.get(("providers", pool), partial(self._gcp.pool_providers, pool))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    results.append(("drift", f"Pool {pool} does not exist", None, raw_http(exc.response)))
                    continue
                note = ("Give the service account roles/iam.securityReviewer on the organization."
                        if exc.response.status_code == 403 else None)
                return Stage("evidence", "Federation setup", "unk",
                             f"not checked: could not read the providers of pool {pool} "
                             f"(HTTP {exc.response.status_code})", "workforcePools.providers.list", note,
                             proof_limit="read_failed", raw=raw_http(exc.response))
            except httpx.HTTPError as exc:
                return Stage("evidence", "Federation setup", "unk",
                             f"not checked: could not read the providers of pool {pool} ({type(exc).__name__})",
                             "workforcePools.providers.list", proof_limit="read_failed")
            record = self.pool_record(pool)
            status, detail, note = pool_verdict(pool, providers, record, group_value)
            raw = raw_json({"pool": record, "providers": providers} if record else {"providers": providers})
            results.append((status, detail, note, raw))
        status, detail, note, raw = next((r for r in results if r[0] == "ok"), results[0])
        evidence = "workforcePools.providers.list" + (" · workforcePools.list" if self._org else "")
        return Stage("federation_config", "Federation setup", status, detail, evidence, note, raw=raw)

    def group_limit(self, person: Person) -> Stage | None:
        """More than 400 IdP groups: the sign-in fails unless the IdP sends fewer."""
        directory = self._directory
        if not isinstance(directory, _GroupsOf):
            return None
        try:
            groups = self._groups.get(("groups", person.id), lambda: directory.groups_of(person))
        except Exception:
            return None
        if groups is None or len(groups) <= GROUP_LIMIT:
            return None
        return Stage("evidence", "Group limit", "warn",
                     f"the person is in {len(groups)} groups in the identity provider; Google refuses a sign-in "
                     f"with more than {GROUP_LIMIT} groups in the token", "directory read",
                     "If the identity provider sends every group, send only the groups that Google needs.")


