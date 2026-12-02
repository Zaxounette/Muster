from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from ..spec import GrantTarget

# The exact vendor response behind a step is kept for operators and auditors.
# It is capped so one large page cannot bloat every pass.
RAW_LIMIT = 16_000


def raw_json(value: Any) -> str:
    """Pretty JSON of a vendor object or response, capped at RAW_LIMIT."""
    try:
        text = json.dumps(value, indent=2, sort_keys=False, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return cap_raw(text)


def raw_http(response: Any) -> str:
    """Status line plus body of an HTTP response, exactly as the vendor sent it."""
    try:
        status = f"HTTP {response.status_code} {getattr(response, 'reason_phrase', '')}".strip()
        body = response.text
    except Exception:
        return ""
    return cap_raw(f"{status}\n{body}")


def cap_raw(text: str) -> str:
    if len(text) <= RAW_LIMIT:
        return text
    return text[:RAW_LIMIT] + f"\n… truncated: {len(text) - RAW_LIMIT} more characters"


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    email: str
    status: str
    attributes: dict[str, object]
    # Exact directory record (e.g. the Okta user object), when the source gives one.
    raw: str | None = field(default=None, compare=False)
    # When the status last changed (naive UTC), when the directory says so. For a
    # leaver this is the leave time that the exit SLA counts from.
    status_changed: datetime | None = field(default=None, compare=False)
    # S7: an admin role in the IdP, in the plugin's own words (None: no admin role).
    privilege: str | None = field(default=None, compare=False)
    # #46: IdP plugin id that produced this person (e.g. "okta", "entra") for multi-IdP setups.
    source_idp: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Stage:
    """One downstream observation: the part of the chain an app can prove or disprove."""

    kind: str
    name: str
    status: str  # ok | warn | drift | unk
    detail: str
    evidence: str
    note: str | None = None
    # Kind of an earlier hop this failure stems from, when the connector knows:
    # e.g. a group push that did not replay is the root cause of the app-state
    # drift downstream. Display only; the verdict logic does not use it.
    caused_by: str | None = None
    # Set when this step cannot be read because of the customer's plan (SKU) or
    # an opt-in premium credential that is not configured. The value names what
    # would unlock it, e.g. "Slack Business+ or Enterprise Grid (SCIM)". A gap is
    # a coverage fact: it never becomes a finding. Use status "unk" with it.
    gap: str | None = None
    # The exact response the downstream tool gave for this step (JSON or
    # "HTTP <status>" plus body). Shown on request; never compared for history.
    raw: str | None = None
    # Why this step proves less than it could, from a fixed vocabulary the core
    # understands (see PROOF_LIMITS). Vendor-neutral: the plugin picks the code.
    proof_limit: str | None = None


# Stage kinds shown with a grant but never part of its verdict: "evidence"
# (context) and "residual" (other ways in after an exit, e.g. OAuth tokens).
# D4: "federation_session" is shown as not read (nothing observes the token
# exchange); it never decides a verdict.
# C4: "usage" (the last use of the access) never decides a verdict either.
NON_VERDICT_KINDS = frozenset({"evidence", "residual", "federation_session", "usage"})


@dataclass(frozen=True)
class Usage:
    """C4: when a person last used an app, as the app tells it.

    ``at`` is None when the person never used it; ``since`` is when the
    account was made (a new account that has not signed in yet is not
    unused). ``source`` says what was read; ``note`` what it does not prove.
    """

    at: datetime | None
    since: datetime | None
    source: str
    note: str | None = None
    raw: str | None = None
    lookback_days: int | None = None

# Codes a connector may set on Stage.proof_limit.
PROOF_LIMITS = (
    "usage_not_observed",  # the grant is configured, but its use is not seen
    "no_group_expansion",  # nested membership is not resolved
    "conditional_binding",  # access depends on each request's attributes
    "seat_only",  # only the account is proven, not the group
    "missing_scope",  # the credential lacks a scope an operator can grant
    "read_failed",  # the read did not succeed this pass
    "removal_not_read",  # the connector cannot prove that a leaver's access is gone
    "app_user_not_provisioned",  # assigned in the IdP, but not PROVISIONED yet
)


@dataclass(frozen=True)
class PushMapping:
    status: str  # ok | warn | drift
    detail: str
    evidence: str
    note: str | None = None
    raw: str | None = None


@dataclass(frozen=True)
class Observation:
    stages: tuple[Stage, ...] = ()
    age_minutes: int = 0
    cause: str | None = None  # systemic | config | out-of-band
    expected: str = ""
    actual: str = ""


class ConnectorError(RuntimeError):
    """A source could not be read. Never converted into 'conformant'."""


class World(Protocol):
    """Read-only view of the tenant. One implementation per environment.

    Plugin connectors implement narrower contracts (directory, app probe) and are
    composed into this surface; the evaluator never knows which vendors exist.
    """

    def supported_apps(self) -> set[str]: ...
    def people(self) -> list[Person]: ...

    def idp_group(self, group: str) -> set[str]: ...

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping: ...

    def rule_status(self, baseline_id: str, group: str | None = None) -> str: ...

    def observe(self, target: GrantTarget, person_id: str) -> Observation: ...
