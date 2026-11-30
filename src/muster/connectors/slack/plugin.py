from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ...config import Settings
from ...spec import GrantTarget
from ...status import StatusSource
from ...textkeys import email_key
from ..base import ConnectorError, Observation, Person, Stage, raw_json
from ..plugin import (
    Account,
    CapabilityInfo,
    ConfigAuditContext,
    ConfigIssue,
    PluginSpec,
    Remedy,
    RemedyContext,
    ResponseContract,
    TestReadContext,
    TestReadResult,
    attribute_pairs,
    plugin_setting,
)
from .client import PLAN_SCIM, PLAN_USERGROUPS, SlackConnector, SlackCoverageGap, _people


def _presence_stage(user: dict[str, Any] | None, person: Person, role: str | None) -> Stage:
    raw = raw_json(user) if user is not None else raw_json({
        "method": "users.list",
        "result": f"no member with the email {person.email}",
    })
    if user is None:
        return Stage(
            "app_presence", "Workspace presence", "drift",
            f"no Slack account found for {person.email}",
            "users.list read",
            "The person may never have been provisioned, or was fully deleted.",
            raw=raw,
        )
    if user.get("deleted"):
        return Stage(
            "app_presence", "Workspace presence", "drift",
            f"Slack account for {person.email} is deactivated",
            "users.list read",
            raw=raw,
        )
    if role == "member" and (user.get("is_restricted") or user.get("is_ultra_restricted")):
        return Stage(
            "app_presence", "Workspace presence", "warn",
            f"Slack account for {person.email} is a guest, baseline expects a member",
            "users.list read",
            raw=raw,
        )
    return Stage(
        "app_presence", "Workspace presence", "ok",
        f"Slack account for {person.email} is active",
        "users.list read",
        raw=raw,
    )


class SlackPlugin:
    """Seat, user-group, or IdP-group verification depending on the spec.

    ``path`` in the spec controls the claim:
      - ``seat``      → presence only, explicit lower assurance;
      - ``usergroup`` → workspace user group membership via bot token, paid
                        plans; explicitly not proof of IdP sync;
      - ``group``     → IdP group membership, unverifiable without SCIM;
      - ``auto``      → IdP group if a SCIM token is configured, seat otherwise.
    """

    apps = frozenset({"slack"})

    def __init__(self, connector: SlackConnector) -> None:
        self._connector = connector

    def test_read(self, context: TestReadContext) -> TestReadResult:
        return self._connector.test_read(context)

    def app_members(self, target: GrantTarget) -> set[str] | None:
        """D2: members of the Slack user group (the usergroup path; a seat is not a group)."""
        if target.app != "slack" or target.path != "usergroup":
            return None
        return self._connector.user_group_members(target.group)

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """S8: apps from leavers; #239: guest lifecycle; #257: inactive admins, primary owner, guest usergroups."""
        users = {str(u.get("id")): u for u in self._connector.users()}
        issues = guest_lifecycle_issues(users, context.active_emails)
        issues.extend(admin_and_owner_issues(users, context.active_emails))
        usergroups = sorted({g for app, path, g in context.grants if app == "slack" and path == "usergroup" and g})
        for ug_name in usergroups:
            try:
                ug = self._connector.find_user_group(ug_name)
            except ConnectorError:
                break
            if ug is not None and not ug.get("date_delete"):
                issues.extend(guest_in_usergroup_issues(ug_name, ug, users))
        logs = self._connector.integration_logs()
        if logs is not None:
            issues.extend(app_owner_issues(logs, users))
        return issues

    def accounts(self) -> list[Account]:
        """Members of the workspace. Bots and Slackbot are not people."""
        try:
            found: dict[str, list[str]] = {}
            for group in self._connector.user_groups():
                if group.get("date_delete"):
                    continue
                label = "@" + (group.get("handle") or group.get("name") or group.get("id") or "")
                for user_id in group.get("users") or []:
                    found.setdefault(user_id, []).append(label)
            by_user: dict[str, list[str]] | None = found
        except ConnectorError:
            by_user = None  # Free plan or a missing scope: groups not readable
        out = []
        for user in self._connector.users():
            if user.get("is_bot") or user.get("is_app_user") or user.get("id") == "USLACKBOT":
                continue
            profile = user.get("profile") or {}
            out.append(Account(
                app="slack", external_id=str(user.get("id")),
                email=email_key(profile.get("email")),
                name=profile.get("real_name") or user.get("real_name") or user.get("name") or "",
                status="deactivated" if user.get("deleted") else "active",
                raw=raw_json(user),
                attributes=attribute_pairs({
                    "Title": profile.get("title"),
                    "Display name": profile.get("display_name"),
                    "Time zone": user.get("tz"),
                    "Admin": user.get("is_admin"),
                    "Owner": user.get("is_owner"),
                    "Guest": bool(user.get("is_restricted") or user.get("is_ultra_restricted")),
                    "Two-factor authentication": user.get("has_2fa"),
                    "Deactivated": user.get("deleted"),
                }),
                groups=None if by_user is None else tuple(sorted(by_user.get(str(user.get("id")), []))),
                # S7: users.list gives these on every plan.
                privilege="primary owner" if user.get("is_primary_owner") else "owner" if user.get("is_owner")
                else "admin" if user.get("is_admin") else None,
            ))
        return out

    def _scim_stage(self, group: str, person: Person) -> Stage:
        members = self._connector.group_members(group)
        present = email_key(person.email) in members
        return Stage(
            "scim", "SCIM group", "ok" if present else "drift",
            f"Slack group {group} · "
            + ("member present" if present else "member missing"),
            "SCIM read",
            raw=self._connector.scim_raw(group),
        )

    def _usergroup_stage(self, group: str, person: Person) -> Stage:
        try:
            members = self._connector.user_group_members(group)
        except SlackCoverageGap as exc:
            text = str(exc)
            # A missing scope is a configuration fix the operator can make: it
            # stays a finding. A plan that has no user groups is a coverage gap.
            plan_gated = "missing scope" not in text
            return Stage(
                "usergroup", "Slack user group", "unk",
                f"user groups are unavailable: {text}",
                "usergroups.list",
                "User groups need a paid plan." if plan_gated
                else "Add the usergroups:read bot scope and reinstall the app.",
                gap=PLAN_USERGROUPS if plan_gated else None,
                proof_limit=None if plan_gated else "missing_scope",
                raw=raw_json({"method": "usergroups.list", "error": text}),
            )
        if members is None:
            return Stage(
                "usergroup", "Slack user group", "unk",
                f"no Slack user group named {group}",
                "usergroups.list",
                "If this is an Enterprise Grid identity provider group, use path: group with SCIM.",
            )
        present = email_key(person.email) in members
        return Stage(
            "usergroup", "Slack user group", "ok" if present else "drift",
            f"Slack user group @{group.lstrip('@')} · "
            + ("member present" if present else "member missing"),
            "usergroups.list read",
            "Workspace user group via bot token; this does not prove identity provider sync.",
            raw=raw_json(self._connector.find_user_group(group)),
        )

    def observe(self, target: GrantTarget, person: Person) -> Observation:
        if not email_key(person.email):
            return Observation(
                stages=(Stage(
                    "app_presence", "Workspace presence", "unk",
                    "cannot verify Slack account: person has no email",
                    "directory read", proof_limit="read_failed",
                ),),
                expected="active seat", actual="unknown",
            )
        user = self._connector.find_user(person.email)
        stages: list[Stage] = [_presence_stage(user, person, target.role)]

        if target.path == "seat":
            stages.append(Stage(
                "evidence", "Group membership", "unk",
                "spec asks for seat verification only",
                "path: seat",
                proof_limit="seat_only",
            ))
        elif target.path == "usergroup":
            stages.append(self._usergroup_stage(target.group, person))
        elif target.path == "group":
            if self._connector.scim_available():
                stages.append(self._scim_stage(target.group, person))
            else:
                stages.append(Stage(
                    "scim", "SCIM group", "unk",
                    "path: group requires SCIM; no usable SCIM token is configured",
                    "not configured",
                    "Remove path: group, use path: usergroup, or enable SCIM.",
                    gap=PLAN_SCIM,
                ))
        elif self._connector.scim_available():
            stages.append(self._scim_stage(target.group, person))
        else:
            stages.append(Stage(
                "evidence", "Group membership", "unk",
                "not observable without SCIM; seat presence is verified",
                "coverage gap",
                "Use path: usergroup on paid plans, or enable SCIM for identity provider groups.",
                gap=PLAN_SCIM,
            ))

        seat_present = user is not None and not user.get("deleted")
        group_stage = next(
            (stage for stage in stages if stage.kind in {"scim", "usergroup"}),
            None,
        )

        if target.path == "seat":
            expected = "active seat"
            actual = "present" if seat_present else "missing"
        elif target.path == "usergroup":
            expected = f"member of @{target.group.lstrip('@')}"
            if group_stage is None or group_stage.status == "unk":
                actual = "unknown"
            else:
                actual = "present" if group_stage.status == "ok" else "missing"
        elif group_stage is not None:
            expected = f"member of {target.group}"
            if group_stage.status == "unk":
                actual = "unknown"
            else:
                actual = "present" if group_stage.status == "ok" else "missing"
        else:
            # `auto` without SCIM falls back to the seat claim.
            expected = "active seat"
            actual = "present" if seat_present else "missing"

        return Observation(
            stages=tuple(stages),
            expected=expected,
            actual=actual,
        )

    def observe_exit(self, target: GrantTarget, person: Person) -> Observation:
        """A leaver's Slack access is gone when the account is deactivated or absent.

        Group membership does not matter once the account is deactivated, so
        the seat read is enough on every plan.
        """
        if not email_key(person.email):
            return Observation(
                stages=(Stage(
                    "app_presence", "Slack account", "unk",
                    "cannot verify Slack account: person has no email",
                    "directory read", proof_limit="read_failed",
                ),),
                expected="removed", actual="unknown",
            )
        matches = self._connector.find_users(person.email)
        active = [u for u in matches if not u.get("deleted")]
        if active:
            raw = raw_json(active[0] if len(active) == 1 else active)
            stage = Stage(
                "app_presence", "Slack account", "drift",
                f"Slack account for {person.email} is still active",
                "users.list read",
                "Deactivate the account in Slack. Without SCIM, Okta cannot remove it.",
                raw=raw,
            )
            actual = "access remains"
        else:
            user = matches[0] if matches else None
            raw = raw_json(user) if user is not None else raw_json({
                "method": "users.list", "result": f"no member with the email {person.email}",
            })
            stage = Stage(
                "app_presence", "Slack account", "ok",
                f"Slack account for {person.email} is "
                + ("deactivated" if user is not None else "not present"),
                "users.list read", raw=raw,
            )
            actual = "removed"
        return Observation(stages=(stage,), expected="removed", actual=actual)


def _build(settings: Settings, _capabilities: Mapping[str, object]) -> SlackPlugin:
    return SlackPlugin(
        SlackConnector(plugin_setting(settings, "slack_token"), plugin_setting(settings, "slack_scim_token"),
                       admin_token=plugin_setting(settings, "slack_admin_token"))
    )


SLACK_FINDING_TYPES = (
    "app_owner_left",
    "slack_guest_no_expiration",
    "slack_guest_past_expiration",
    "slack_guest_orphaned_sponsor",
    "slack_inactive_admin_role",
    "slack_primary_owner_unmanaged",
    "slack_guest_in_usergroup",
)


def guest_lifecycle_issues(
    users_by_id: dict[str, dict[str, Any]],
    active_emails: frozenset[str] = frozenset(),
    *,
    now_ts: float | None = None,
) -> list[ConfigIssue]:
    """#239: detect Slack guest expiration and orphaned sponsor gaps from users.list."""
    now = time.time() if now_ts is None else now_ts
    issues: list[ConfigIssue] = []
    for uid, user in sorted(users_by_id.items()):
        if user.get("deleted") or user.get("is_bot") or user.get("is_app_user") or uid == "USLACKBOT":
            continue
        if not (user.get("is_restricted") or user.get("is_ultra_restricted")):
            continue
        profile = user.get("profile") or {}
        guest_email = email_key(profile.get("email")) or str(user.get("name") or uid)
        kind = "single-channel guest" if user.get("is_ultra_restricted") else "multi-channel guest"

        exp_raw = profile.get("guest_expiration_ts")
        exp_ts: float | None = None
        if exp_raw not in (None, "", 0, "0"):
            try:
                exp_ts = float(exp_raw)
            except (TypeError, ValueError):
                exp_ts = None
        if exp_ts is None or exp_ts <= 0:
            issues.append(ConfigIssue(
                code="slack_guest_no_expiration",
                subject=guest_email,
                app="slack",
                item=f"active {kind} has no guest_expiration_ts",
                raw=raw_json(user),
            ))
        elif exp_ts < now:
            issues.append(ConfigIssue(
                code="slack_guest_past_expiration",
                subject=guest_email,
                app="slack",
                item=f"active {kind} expired at {int(exp_ts)}",
                raw=raw_json(user),
            ))

        sponsor_id = str(profile.get("guest_invited_by") or "").strip()
        if sponsor_id:
            sponsor = users_by_id.get(sponsor_id)
            sponsor_profile = (sponsor or {}).get("profile") or {}
            sponsor_email = email_key(sponsor_profile.get("email"))
            reason: str | None = None
            if sponsor is None:
                reason = "sponsor missing or deleted in Slack"
            elif sponsor.get("deleted"):
                reason = "sponsor deactivated in Slack"
            elif active_emails and sponsor_email and sponsor_email not in active_emails:
                reason = "sponsor inactive in identity provider"
            if reason is not None:
                issues.append(ConfigIssue(
                    code="slack_guest_orphaned_sponsor",
                    subject=guest_email,
                    app="slack",
                    item=f"active {kind} invited by {sponsor_email or sponsor_id}: {reason}",
                    raw=raw_json({"guest": user, "sponsor": sponsor, "sponsor_id": sponsor_id}),
                ))
    return issues


def admin_and_owner_issues(
    users_by_id: dict[str, dict[str, Any]],
    active_emails: frozenset[str] = frozenset(),
) -> list[ConfigIssue]:
    """#257: flag deactivated Slack admins/owners and unmanaged primary owners."""
    issues: list[ConfigIssue] = []
    for uid, user in sorted(users_by_id.items()):
        if user.get("is_bot") or user.get("is_app_user") or uid == "USLACKBOT":
            continue
        profile = user.get("profile") or {}
        email = email_key(profile.get("email"))
        subject = email or str(user.get("name") or uid)
        is_deleted = bool(user.get("deleted"))
        flags = [
            label for field, label in (
                ("is_primary_owner", "primary owner"),
                ("is_owner", "owner"),
                ("is_admin", "admin"),
            ) if user.get(field)
        ]
        if is_deleted and flags:
            issues.append(ConfigIssue(
                code="slack_inactive_admin_role",
                subject=subject,
                app="slack",
                severity="high",
                item=f"deactivated Slack account still holds {', '.join(flags)} flag(s)",
                raw=raw_json(user),
            ))
        if user.get("is_primary_owner"):
            reason: str | None = None
            if is_deleted:
                reason = "is deactivated in Slack"
            elif active_emails and (not email or email not in active_emails):
                reason = "is missing or inactive in the identity provider"
            if reason is not None:
                issues.append(ConfigIssue(
                    code="slack_primary_owner_unmanaged",
                    subject=subject,
                    app="slack",
                    severity="high",
                    item=f"Slack primary owner {reason}",
                    raw=raw_json(user),
                ))
    return issues


def guest_in_usergroup_issues(
    group_name: str,
    usergroup: dict[str, Any],
    users_by_id: dict[str, dict[str, Any]],
) -> list[ConfigIssue]:
    """#257: flag active Slack guests listed inside an internal baseline User Group."""
    issues: list[ConfigIssue] = []
    handle = usergroup.get("handle") or usergroup.get("name") or group_name
    for uid in sorted(str(u) for u in (usergroup.get("users") or []) if u):
        user = users_by_id.get(uid)
        if user is None or user.get("deleted") or user.get("is_bot") or user.get("is_app_user"):
            continue
        if not (user.get("is_restricted") or user.get("is_ultra_restricted")):
            continue
        profile = user.get("profile") or {}
        guest_email = email_key(profile.get("email")) or str(user.get("name") or uid)
        kind = "single-channel guest" if user.get("is_ultra_restricted") else "multi-channel guest"
        issues.append(ConfigIssue(
            code="slack_guest_in_usergroup",
            subject=f"{guest_email} in @{handle}",
            app="slack",
            severity="high",
            item=f"active {kind} is a member of baseline Slack user group @{handle}",
            raw=raw_json({"usergroup": usergroup, "guest": user}),
        ))
    return issues
_ON = {"added", "enabled", "expanded", "updated"}
_OFF = {"removed", "disabled"}


def app_owner_issues(logs: list[dict[str, Any]], users: dict[str, dict[str, Any]]) -> list[ConfigIssue]:
    """Apps whose last state is on and whose last adder's Slack account is deactivated."""
    state: dict[str, tuple[bool, dict[str, Any]]] = {}
    for entry in logs:  # oldest first
        key = str(entry.get("app_id") or entry.get("service_id") or "")
        change = str(entry.get("change_type") or "")
        if not key or change not in _ON | _OFF:
            continue
        if change in _OFF:
            state[key] = (False, entry)
        elif change in ("added", "enabled") or key not in state or not state[key][0]:
            state[key] = (True, entry)
    issues = []
    for key, (on, entry) in sorted(state.items()):
        user = users.get(str(entry.get("user_id") or ""))
        if not on or user is None or not user.get("deleted"):
            continue
        name = entry.get("app_type") or entry.get("service_type") or key
        who = ((user.get("profile") or {}).get("email") or entry.get("user_name") or user.get("id"))
        issues.append(ConfigIssue(
            code="app_owner_left", subject=f"app {name}", app="slack",
            item=f"added by {who}, whose Slack account is deactivated",
            raw=raw_json({"log": entry, "user": {"id": user.get("id"), "deleted": True}})))
    return issues


def remedy(context: RemedyContext) -> Remedy | None:
    """Fix steps for Slack seats and user groups (design critique, Next 10)."""
    if context.app != "slack" or context.hop_kind not in {"app_state", "app_presence", "scim"}:
        return None
    if context.hop_kind == "scim":
        return Remedy(steps=(
            "In the identity provider, open the Slack app and check provisioning for each affected user.",
            "Correct the error that provisioning shows, then push again.",
        ))
    if context.kind in ("retained_access", "stale_access", "unmanaged_account"):
        return Remedy(steps=(
            "In Slack, open People and find each affected account.",
            "Deactivate the account, or remove it from the user group if the user still works here. "
            "Without SCIM, the identity provider cannot do this for you.",
        ))
    return Remedy(steps=(
        "In Slack, open People, then User groups, and find the affected group.",
        "If the identity provider manages the user group, fix the push first. Otherwise add the users "
        "with your normal change process.",
    ))


def _groups(instance: SlackPlugin) -> list[dict[str, Any]]:
    try:
        return instance._connector.user_groups()
    except ConnectorError:
        return []  # Free plan or a missing scope: reported as no rows (a warning)


CONTRACTS = (
    ResponseContract("users.list members", lambda i: i._connector.users(), (
        ("id", True), ("deleted", True), ("profile.email", True), ("is_bot", True),
        ("profile.real_name", False), ("real_name", False), ("name", False), ("tz", False),
        ("is_admin", False), ("is_owner", False), ("is_restricted", False),
        ("is_ultra_restricted", False), ("has_2fa", False), ("is_app_user", False),
        ("profile.title", False), ("profile.display_name", False),
    ), keep=_people),
    ResponseContract("usergroups.list", _groups, (
        ("id", True), ("handle", True), ("users", True), ("name", False),
        ("auto_type", False), ("date_delete", False),
    )),
)


PLUGIN = PluginSpec(
    id="slack",
    app_labels={"slack": "Slack"},
    settings_defaults={"slack_token": "", "slack_scim_token": "", "slack_admin_token": ""},
    finding_types=SLACK_FINDING_TYPES,
    finding_catalog=str(Path(__file__).resolve().parent.parent / "slack_types.yaml"),
    contracts=CONTRACTS,
    group_path="usergroup",
    live_preset=True,
    tiers={"slack": "fast"},
    chain_label=lambda target: "Slack",
    # A seat check reads the Web API on every plan; a user-group read needs no SCIM.
    gap_free_paths={"slack": frozenset({"seat", "usergroup"})},
    setting_labels={"slack_token": "Bot token", "slack_scim_token": "SCIM token",
                    "slack_admin_token": "Admin user token (app install log)"},
    remedy=remedy,
    provides=frozenset({"app:slack"}),
    requires_settings=("slack_token",),
    secret_settings=("slack_token", "slack_scim_token", "slack_admin_token"),
    description=(
        "Slack: seat presence on any plan; workspace user groups on paid plans "
        "via bot token; optional SCIM identity provider groups on Business+/Grid."
    ),
    label="Slack",
    optional_settings=("slack_scim_token", "slack_admin_token"),
    capabilities=(
        CapabilityInfo("credential", "Bot token", "the token is valid for the workspace"),
        CapabilityInfo("seat", "Seat presence", "the person has an active Slack account (any plan)",
                       "users:read, users:read.email"),
        CapabilityInfo("usergroup", "User group membership", "the person is in the workspace user group",
                       "paid plan + usergroups:read", optional=True),
        CapabilityInfo("scim", "Identity provider group via SCIM", "the identity provider group synced into Slack",
                       "Business+/Grid SCIM token (MUSTER_SLACK_SCIM_TOKEN)", optional=True),
        CapabilityInfo("app_log", "App install log", "apps that a person who left added are still on",
                       "user token of a workspace admin with the admin scope", optional=True),
    ),
    factory=_build,
    status_sources=(
        StatusSource(app="slack", format="rss", url="https://status.slack.com/feed/rss"),
    ),
)
