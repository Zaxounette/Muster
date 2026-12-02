"""Plugin registry and the composed runtime world.

Everything vendor-specific lives behind a plugin. The core only knows the narrow
contracts in this module, so adding Microsoft Graph, Jamf, GitHub or an in-house
tool means adding a plugin, not editing the evaluator or the scheduler.

Built-in plugins are compiled in. Third-party plugins are discovered through the
``muster.plugins`` entry-point group, which keeps installation to a
normal ``pip install`` and leaves the core package free of vendor imports.

Plugins run in-process and are trusted code. Only install plugins you would run
as part of the service itself; an out-of-process sandbox is future work.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, TypeVar, runtime_checkable

from sqlalchemy.orm import Session

from ...config import Settings
from ...spec import GrantTarget, Spec
from ...status import StatusSource

T = TypeVar("T")

ENTRY_POINT_GROUP = "muster.plugins"

# Capabilities a plugin can provide or consume. "app:<name>" is the probe for
# one downstream tool; "directory" is the identity source; "group_directory" is
# the group membership reader that IAM-style plugins need.
DIRECTORY = "directory"
GROUP_DIRECTORY = "group_directory"
# Optional depth on top of GROUP_DIRECTORY: expands nested membership. IAM-style
# probes use it to prove effective access, not just the direct member list.
GROUP_EXPANSION = "group_expansion"


@dataclass(frozen=True)
class CapabilityInfo:
    """One thing a connector can prove, declared by the plugin.

    The inventory shows these as the capability matrix: what a successful read
    proves, and what it needs (plan, scope, optional token) when it cannot.
    """

    key: str
    label: str
    proves: str
    requirement: str = ""
    optional: bool = False


@dataclass(frozen=True)
class TestCheck:
    """Outcome of one bounded read during a connector test.

    state: ok | unavailable (plan/permission/coverage gap) | error | skipped
    """

    name: str
    state: str
    detail: str = ""
    capability: str | None = None


@dataclass(frozen=True)
class TestReadResult:
    checks: tuple[TestCheck, ...]
    # None means the vendor does not report scopes; () means it reported none.
    granted_scopes: tuple[str, ...] | None = None
    missing_scopes: tuple[str, ...] = ()
    rate_limit: str | None = None
    credential_expires_at: datetime | None = None


@dataclass(frozen=True)
class TestReadContext:
    """What the spec asks of this plugin, so a test read probes real objects."""

    groups: tuple[str, ...] = ()
    resource_scopes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChangeEvent:
    """One administrative change read from a vendor audit log.

    groups and people are what the event touched (group names or emails, and
    person emails), so the core can match it to grants without vendor logic.
    raw is the exact event as the vendor returned it.
    """

    external_id: str
    occurred_at: datetime  # naive UTC
    actor: str
    action: str  # vendor event type, e.g. group.user_membership.add
    summary: str  # vendor's own human text when it has one
    groups: tuple[str, ...] = ()
    people: tuple[str, ...] = ()
    outcome: str | None = None  # SUCCESS | FAILURE | ...
    raw: str = ""
    # Vendor-neutral meaning, set by the plugin: push_failed | push_succeeded.
    signal: str | None = None


@dataclass(frozen=True)
class RemedyContext:
    """What a plugin gets to suggest a fix for a root cause (no secrets).

    hop_kind is the root cause step (push, rule, idp_group, app_state, ...);
    app is the downstream app of the grants; group is the group or resource
    name. settings is the effective configuration: read only the non-secret
    fields (an org URL, a project id). Never put a credential in a URL.
    """

    hop_kind: str
    app: str
    group: str
    baseline_id: str
    detail: str | None = None
    note: str | None = None
    # The finding's type or kind (v0.60.0), for example retained_access: the
    # same step can need different actions for a joiner and for a leaver.
    kind: str = ""
    evidence: str | None = None
    settings: object | None = None


@dataclass(frozen=True)
class Remedy:
    """Numbered fix steps, and an optional link to the vendor's admin page.

    The link is a link only: Muster never writes to the vendor. Use a
    stable admin page (a list or settings page) and say in the steps where to
    go from there, rather than guess a deep link.
    """

    steps: tuple[str, ...]
    console_url: str | None = None
    console_label: str | None = None


@dataclass(frozen=True)
class Account:
    """One account an app knows about, for the people directory.

    status: active | suspended | archived | deactivated | deleted
    """

    app: str
    external_id: str
    email: str
    name: str
    status: str
    raw: str | None = None
    # What the app knows about the person, for the person pane: (name, value).
    attributes: tuple[tuple[str, str], ...] = ()
    # Groups or teams in the app; None when the connector cannot read them.
    groups: tuple[str, ...] | None = None
    # S7: an admin role in the app, in the plugin's own words (None: no admin role).
    privilege: str | None = None


def attribute_pairs(values: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    """Scalar values only, as text; empty values are left out."""
    out = []
    for key, value in values.items():
        if value is None or value == "" or isinstance(value, (dict, list, tuple, set)):
            continue
        out.append((str(key), "yes" if value is True else "no" if value is False else str(value)))
    return tuple(out)


@runtime_checkable
class AccountSource(Protocol):
    """Optional: a plugin that can list the accounts of an app, read-only.

    The people directory merges these with the IdP people by email. Raise to
    keep the last stored list (the directory shows the read time).
    """

    def accounts(self) -> list[Account]: ...


@dataclass(frozen=True)
class AppAssignment:
    """#53: one IdP app-user assignment for a downstream app."""

    user_id: str
    email: str
    status: str  # PROVISIONED | STAGED | DEPROVISIONED | ...
    raw: str | None = None


@dataclass(frozen=True)
class AppAssignments:
    """#53: per-app user assignments from the IdP, or a proof limit when unreadable."""

    app: str
    users: tuple[AppAssignment, ...] = ()
    proof_limit: str | None = None
    reason: str | None = None


@runtime_checkable
class AppAssignmentSource(Protocol):
    """Optional (#53): an IdP plugin that can list per-app user assignments."""

    def app_assignments(self, app: str) -> AppAssignments | None: ...


@runtime_checkable
class ChangeLog(Protocol):
    """Optional: a plugin that can read administrative changes, read-only.

    Called with a window; the core keeps the watermark. Return events in the
    window only. Raise ConnectorError to retry the same window next pass.
    """

    def changes(self, since: datetime, until: datetime) -> list[ChangeEvent]: ...


@dataclass(frozen=True)
class ResponseContract:
    """Fields a plugin's code reads from one vendor response (python -m
    muster.validate checks them on a real tenant)."""

    endpoint: str
    # The plugin instance -> rows. Any: the core cannot name a plugin's own class.
    sample: Callable[[Any], Iterable[dict[str, Any]]]
    fields: tuple[tuple[str, bool], ...]  # (dotted path, required)
    keep: Callable[[dict[str, Any]], bool] = lambda _row: True


@dataclass(frozen=True)
class ConfigAuditContext:
    """What the baselines use, so a plugin can judge its own configuration."""

    attributes: frozenset[str]  # profile attributes that a baseline `when` reads
    groups: frozenset[str]  # IdP groups that a baseline grants
    # Each baseline grant as (app, path, group): which groups carry which access (S2).
    grants: frozenset[tuple[str, str, str]] = frozenset()
    # S9: resource scopes that baselines use (for example projects/<id>).
    scopes: frozenset[str] = frozenset()
    # S9: emails of the active IdP people (lower case); empty when not known.
    active_emails: frozenset[str] = frozenset()
    # #57: baseline grant targets as (app, path, scope, binding) to avoid duplicating D2.
    target_bindings: frozenset[tuple[str, str, str, str]] = frozenset()
    # #214: active downstream app account emails keyed by app (lower case), for split-brain checks.
    app_active_emails: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # #218: (group, expected_ou) pairs for Workspace OU verification.
    expected_ous: frozenset[tuple[str, str]] = frozenset()
    # #219: emails of active movers (lower case), for direct app assignment checks.
    mover_emails: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ConfigIssue:
    """A configuration problem in a vendor that makes access fail silently.

    ``code`` is a finding-type id from a catalog (v0.57.0): the type's
    title, description, fix steps, default severity and step come from the
    catalog, never from the plugin. ``subject`` is the affected item (an
    account, a group, a rule, a mapping) and ``item`` says what is specific
    to it. ``people`` are person ids it affects (each becomes its own row;
    empty when no one in particular). ``severity`` only when this item
    differs from the type's default. Never a secret in any field.
    """

    code: str
    subject: str
    severity: str | None = None  # None: the type's default
    step_kind: str | None = None  # None: the type's step
    app: str = "idp"  # where the problem is: the IdP, or an app such as workspace
    item: str = ""  # what is specific to this subject, for its row
    people: tuple[str, ...] = ()
    raw: str | None = None
    # M5: how the subject shows when it differs from the stable subject (the id part).
    shown: str | None = None


@runtime_checkable
class AttributeSchema(Protocol):
    """Optional (#61): the identity provider's profile schema, as attribute names.

    The baseline editor offers only these names, and a spec that names
    another attribute is not published. Built-in and custom attributes of
    every user type. Raise (with the vendor's status and error) when the
    schema cannot be read; never fall back to names seen on people.
    """

    def attribute_names(self) -> list[str]: ...


@runtime_checkable
class PrivilegeRead(Protocol):
    """Optional (#46): a plugin that reads admin roles says when it could not.

    ``privilege_unread()`` is None after the last read of admin roles worked,
    else what failed (the vendor's status and error, never a secret). The core
    shows it as an ``admin_role_not_read`` risk, so a refused read never looks
    like "no admins". ``privilege_app`` (optional attribute) is the app the
    roles belong to; the identity provider when absent.
    """

    def privilege_unread(self) -> str | None: ...


@runtime_checkable
class ConfigAudit(Protocol):
    """Optional: a plugin that can check its own configuration, read-only.

    Called on full passes. Raise to keep the last findings for this plugin.
    Better (#60): read each part on its own, return what the parts that read
    found, and say which parts failed with ``config_unread()``.
    """

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]: ...


@dataclass(frozen=True)
class ConfigUnread:
    """#60: a part of a configuration check whose read failed (after retries).

    ``what`` names the part in plain words ("user types"); ``reason`` is the
    request and the vendor's status and own error words, never a secret;
    ``codes`` are the finding types this part reports. The core keeps the last
    risks of those types only (not judged this pass) and shows a
    ``config_not_read`` risk, so a failed read is never silent.
    """

    what: str
    reason: str
    codes: tuple[str, ...]


@runtime_checkable
class TestReadable(Protocol):
    """Optional: a plugin instance that can run a cheap, read-only self test.

    Each check must be a single bounded call (one page, no full sync) and must
    never write to the vendor. Secrets never appear in details.
    """

    def test_read(self, context: TestReadContext) -> TestReadResult: ...


@dataclass(frozen=True)
class MappingSpec:
    """M14: a setting of `tool=id` pairs that says which vendor object serves each tool.

    `choices(connector, tools)` reads the vendor (read-only) and returns
    {"options": [{"id", "label", "hint"}], "proposed": {tool: id}}. The core
    shows one line per tool and saves the pairs in `setting`.
    """

    setting: str
    title: str
    help: str
    # (the plugin's connector, tools) -> choices. Any: the core cannot name a plugin's own class.
    choices: Callable[[Any, Sequence[str]], dict[str, Any]]


@dataclass(frozen=True)
class PluginSpec:
    """Everything the core needs to know about a connector."""

    id: str
    provides: frozenset[str]
    requires: frozenset[str] = frozenset()
    requires_settings: tuple[str, ...] = ()
    description: str = ""
    factory: Callable[[Settings, Mapping[str, object]], object] | None = None
    # Optional public status endpoints for this plugin's apps. Incidents are
    # context for findings, never a verdict override.
    status_sources: tuple[StatusSource, ...] = ()
    # Settings that widen coverage when present (e.g. an optional SCIM token).
    optional_settings: tuple[str, ...] = ()
    # Human-readable capability matrix; see CapabilityInfo.
    capabilities: tuple[CapabilityInfo, ...] = field(default_factory=tuple)
    label: str = ""
    # Development tenants only: fill synthetic history (session, spec, now) ->
    # rows touched. Real plugins leave this unset. The core runs it at startup
    # when MUSTER_SYNTHETIC_HISTORY is true, and every row it writes is labelled.
    dev_seed: Callable[[Session, Spec, datetime], int] | None = None
    # Settings that are credentials: write-only in the dashboard.
    secret_settings: tuple[str, ...] = ()
    # (required setting, alternative): either one satisfies the requirement.
    setting_alternatives: tuple[tuple[str, str], ...] = ()
    # Optional: fix steps and an admin-console link for a root cause step this
    # plugin owns. A pure function (no vendor calls); None when it does not
    # know the step. See RemedyContext and Remedy.
    remedy: Callable[[RemedyContext], Remedy | None] | None = None
    # M14: an optional per-tool mapping (see MappingSpec).
    mapping: MappingSpec | None = None
    # Human labels for the settings form, {setting: label}, e.g.
    # {"okta_org_url": "Org URL"}. The variable name stays as secondary text.
    setting_labels: Mapping[str, str] = field(default_factory=dict)
    # -- What the core used to know about vendors (v0.56.0) -------------------
    # A directory plugin: the IdP's name in chain labels and step words ("Okta").
    idp_label: str = ""
    # Display names for this plugin's apps, {app: name}, for alerts and texts.
    app_labels: Mapping[str, str] = field(default_factory=dict)
    # Which cadence tier reads each app, {app: "fast" | "medium"}; the full
    # pass reads everything.
    tiers: Mapping[str, str] = field(default_factory=dict)
    # The app part of a chain label for a grant target ("group → GCP IAM").
    chain_label: Callable[[GrantTarget], str | None] | None = None
    # Whether the IdP pushes groups to the app for this target (a push step).
    pushed: Callable[[GrantTarget], bool] | None = None
    # {app: paths} whose grants need none of the app's coverage-gap
    # requirements (for example a seat check needs no SCIM).
    gap_free_paths: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # The settings this plugin reads, {name: default}; the default's type is
    # the setting's type. Set with MUSTER_<NAME> (or MUSTER_<NAME>_FILE), or in the
    # dashboard. The core declares none of them.
    settings_defaults: Mapping[str, Any] = field(default_factory=dict)
    # Part of MUSTER_CONNECTORS=live (the pre-plugin switch).
    live_preset: bool = False
    # Response fields to check on a real tenant (validate).
    contracts: tuple[ResponseContract, ...] = ()
    # The grant path whose observe reads app-side group membership (validate
    # checks a member and a non-member on real data), if the app has one.
    group_path: str | None = None
    # Finding types (v0.57.0): the ids this plugin reports, and its own
    # catalog file for the types that only its vendor has.
    finding_types: tuple[str, ...] = ()
    finding_catalog: str | None = None
    # Per-tool and per-step minimum SLA floors (minutes), bounded by vendor API
    # propagation latency and poll cadence.
    min_sla_minutes: int = 0
    step_min_sla_minutes: Mapping[str, int] = field(default_factory=dict)

    @property
    def apps(self) -> frozenset[str]:
        return frozenset(cap.removeprefix("app:") for cap in self.provides if cap.startswith("app:"))


ACRONYMS = {"url": "URL", "id": "ID", "api": "API", "scim": "SCIM", "json": "JSON", "oauth": "OAuth", "gcp": "GCP"}


def setting_label(spec: PluginSpec, name: str) -> str:
    """The plugin's label for a setting, or a plain one made from its name."""
    if name in spec.setting_labels:
        return spec.setting_labels[name]
    words = name.split("_")
    if words and words[0] == spec.id and len(words) > 1:
        words = words[1:]  # "okta_org_url" in the Okta form: "Org URL"
    text = " ".join(ACRONYMS.get(w, w) for w in words)
    return text[:1].upper() + text[1:]


@dataclass
class PluginHealth:
    """Counts for one plugin over one pass. Times are epoch seconds."""

    ok: int = 0
    errors: int = 0
    last_ok: float | None = None
    last_error: float | None = None
    error: str = ""
