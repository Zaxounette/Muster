from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from ...textkeys import domain_key, email_key
from ...timeutil import parse_instant
from ..base import ConnectorError, Usage, raw_http, raw_json
from ..google_auth import TokenProvider
from ..http import json_object, vendor_client
from ..plugin import (
    ChangeEvent,
    ConfigAuditContext,
    ConfigIssue,
    ConfigUnread,
    TestReadContext,
    TestReadResult,
)
from ..probe import CoverageGap, run_check, skipped
from .events import _workspace_events, log_activity

log = logging.getLogger("muster.connectors.workspace")

WORKSPACE_SCOPES = [
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
]
ROLE_SCOPE = "https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly"
REPORTS_SCOPE = "https://www.googleapis.com/auth/admin.reports.audit.readonly"
# Workspace admin events shared to Cloud Logging at the Google Cloud organization
# (Admin console: Google Cloud sharing on). Read with roles/logging.viewer: no user,
# no delegation (user decision, 2026-11-17).
LOGGING_SCOPE = "https://www.googleapis.com/auth/logging.read"
# tokens.list and asps.list. Google has no read-only variant: this scope can
# also revoke tokens and sign users out. The connector only reads with it.
SECURITY_SCOPE = "https://www.googleapis.com/auth/admin.directory.user.security"
RESIDUAL_NAME = "OAuth tokens and app passwords"
# C3: how deep the walk through nested groups goes.
NEST_DEPTH = 10
# groups.get of the Groups Settings API. Google has no read-only variant: this
# scope can also change group settings. Opt-in; the connector only reads with it.
GROUP_SETTINGS_SCOPE = "https://www.googleapis.com/auth/apps.groups.settings"
GROUP_SETTINGS_URL = "https://www.googleapis.com/groups/v1/groups"
CLOUD_IDENTITY_GROUPS_URL = "https://cloudidentity.googleapis.com/v1"
DYNAMIC_GROUP_LABEL = "cloudidentity.googleapis.com/groups.dynamic"
# users.settings.delegates.list: strictly read-only Gmail scope (requires DWD).
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_DELEGATES_URL = "https://gmail.googleapis.com/gmail/v1/users"
# Google Calendar ACLs (opt-in; strictly read-only DWD scope).
CALENDAR_READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
CALENDAR_ACL_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/acl"
# Google Shared Drive audit (opt-in; strictly read-only metadata scope).
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"
DRIVE_DRIVES_URL = "https://www.googleapis.com/drive/v3/drives"
DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
# Enterprise License Manager (opt-in; read-only GETs only).
LICENSING_SCOPE = "https://www.googleapis.com/auth/apps.licensing"
LICENSING_URL = "https://licensing.googleapis.com/apps/licensing/v1/product/Google-Apps/licenseAssignments"
OPEN_JOIN = {"ANYONE_CAN_JOIN", "ALL_IN_DOMAIN_CAN_JOIN"}
OPEN_MODERATE = {"ALL_MEMBERS", "OWNERS_AND_MANAGERS", "OWNERS_ONLY"}
OPEN_ADD = {"ALL_MEMBERS_CAN_ADD", "ALL_OWNERS_CAN_ADD"}


# Finding types (v0.57.0): all four are core types (any vendor's groups can
# have them); this plugin gives ids and items.
GOOGLE_FINDING_TYPES = (
    "group_external_members", "group_self_join", "group_allows_external", "group_who_can_add",
    "group_unexpected_owner", "group_is_dynamic", "group_contains_org_wide",
    "gmail_delegate_risk", "gmail_forwarding_leaver", "calendar_delegate_risk",
    "shared_drive_direct_leaver", "workspace_sheet_iam_risk",
    "oauth_token_leaver", "oauth_high_privilege_grant", "unapproved_wide_oauth_grant",
    "inactive_admin_role", "break_glass_no_2sv", "cloud_identity_fallback", "suspended_in_privileged_group",
    "workspace_ou_mismatch", "workspace_license_missing", "suspended_holds_license", "hidden_gal_unmanaged",
    "provisioning_admin_broken",
)

_HIGH_PRIV_EXACT = frozenset({
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/admin.datatransfer",
})
_HIGH_PRIV_PREFIXES = (
    "https://www.googleapis.com/auth/admin.directory.",
    "https://www.googleapis.com/auth/apps.",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.insert",
)


def _high_privilege_scopes(scopes: list[str]) -> list[str]:
    """Return scopes that grant broad admin, mail, drive, or cloud write/full access."""
    out: list[str] = []
    for scope in scopes:
        s = str(scope).strip()
        if not s:
            continue
        if s in _HIGH_PRIV_EXACT:
            out.append(s)
        elif any(s.startswith(p) for p in _HIGH_PRIV_PREFIXES) and not s.endswith(".readonly"):
            out.append(s)
    return out


_WIDE_OAUTH_EXTRA = frozenset({
    "https://mail.google.com",
    "https://www.googleapis.com/auth/gmail.readonly",
})


def _wide_oauth_scopes(scopes: list[str]) -> list[str]:
    """Return wide-scope OAuth permissions including gmail.readonly for active-user checks."""
    high = set(_high_privilege_scopes(scopes))
    out: list[str] = []
    for scope in scopes:
        s = str(scope).strip()
        if not s:
            continue
        if s in high or s in _WIDE_OAUTH_EXTRA:
            out.append(s)
    return out
# A fact about each Google group with external members, so it goes on the row.
CLASSIFIED = "Google classifies the group as external (since Q2 2026); adding more external members fails"


def google_issue(code: str, subject: str, item: str, severity: str | None = None,
                 raw: str | None = None) -> ConfigIssue:
    return ConfigIssue(code=code, subject=subject, severity=severity, app="workspace", raw=raw, item=item)


class WorkspaceConnector:
    """Google Workspace Directory reads. Group membership is the app-side truth."""

    BASE = "https://admin.googleapis.com/admin/directory/v1"

    REPORTS = "https://admin.googleapis.com/admin/reports/v1/activity/users/all/applications/admin"
    REPORTS_GROUPS = "https://admin.googleapis.com/admin/reports/v1/activity/users/all/applications/groups_enterprise"
    REPORTS_OAUTH_EVENTS_URL = "https://admin.googleapis.com/admin/reports/v1/activity/users/all/applications/token"

    def __init__(
        self,
        token: TokenProvider,
        domain: str = "",
        client: httpx.Client | None = None,
        reports_token: TokenProvider | None = None,
        security_token: TokenProvider | None = None,
        settings_token: TokenProvider | None = None,
        logging_token: TokenProvider | None = None,
        audit_organization: str = "",
        logging_client: httpx.Client | None = None,
        okta_api_admin: str = "",
        role_token: TokenProvider | None = None,
        group_admin_roles_supported: bool = True,
        gmail_token_factory: Callable[[str], TokenProvider] | None = None,
        calendar_token_factory: Callable[[str], TokenProvider] | None = None,
        licensing_token: TokenProvider | None = None,
        drive_token: TokenProvider | None = None,
        oauth_allowlist: str | Iterable[str] = (),
    ) -> None:
        self._token = token
        # Changes from Cloud Logging when an organization is set; else the Reports API.
        self._logging_token = logging_token
        self._organization = audit_organization.removeprefix("organizations/").strip()
        # entries:list is a POST that only reads: retried like a GET.
        self._logging_client = logging_client or vendor_client(
            "workspace", timeout=60, methods=frozenset({"GET", "HEAD", "POST"}))
        # Separate token: the audit scope is optional, and asking for it in
        # the main token would break every read when it is not delegated.
        self._reports_token = reports_token
        # Separate for the same reason; optional (residual reads after an exit).
        self._security_token = security_token
        # Opt-in group settings (S2); None means not read.
        self._settings_token = settings_token
        # Separate token for rolemanagement.readonly (#56).
        self._role_token = role_token
        self._group_admin_roles_supported = group_admin_roles_supported
        self._gmail_token_factory = gmail_token_factory
        self._calendar_token_factory = calendar_token_factory
        self._licensing_token = licensing_token
        self._drive_token = drive_token
        if isinstance(oauth_allowlist, str):
            raw_items = [part.strip() for part in oauth_allowlist.replace(",", " ").split()]
        else:
            raw_items = [str(part).strip() for part in oauth_allowlist]
        self._oauth_allowlist: frozenset[str] = frozenset(item.lower() for item in raw_items if item)
        self._privilege_unread: str | None = None
        self._config_unread: list[ConfigUnread] = []
        self._domain = domain.lstrip("@")
        self._client = client or vendor_client("workspace", timeout=15)
        # Exact member records from the last read of each group, and the last
        # user lookup response, kept as evidence for the step they decided.
        self._records: dict[tuple[str, bool], dict[str, dict[str, Any]]] = {}
        self._customer_members: dict[tuple[str, bool], list[dict[str, Any]]] = {}
        self._last_404: dict[tuple[str, bool], str] = {}
        self._user_raw: dict[str, str] = {}
        self._user_records: dict[str, dict[str, Any]] = {}
        self._alias_map: dict[str, str] | None = None
        self._users_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._okta_api_admin = email_key(okta_api_admin)
        self._recent_changes: list[ChangeEvent] | None = None

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return self._client.get(
            f"{self.BASE}{path}",
            headers={"Authorization": f"Bearer {self._token()}"},
            params=params,
        )

    def _group_key(self, group: str) -> str:
        return group if "@" in group else f"{group}@{self._domain}" if self._domain else group

    def group_email(self, group: str) -> str:
        return self._group_key(group)

    MAX_PAGES = 500

    def _members(self, group: str, include_derived: bool) -> set[str]:
        key = self._group_key(group)
        members: set[str] = set()
        records: dict[str, dict[str, Any]] = {}
        customer_members: list[dict[str, Any]] = []
        self._records[(group, include_derived)] = records
        self._customer_members[(group, include_derived)] = customer_members
        page_token: str | None = None
        for _ in range(self.MAX_PAGES):
            params: dict[str, Any] = {"maxResults": 200}
            if include_derived:
                params["includeDerivedMembership"] = "true"
            if page_token:
                params["pageToken"] = page_token
            response = self._get(f"/groups/{quote(key, safe='@')}/members", params)
            if response.status_code == 404:
                self._last_404[(group, include_derived)] = raw_http(response)
                return set()
            response.raise_for_status()
            self._last_404.pop((group, include_derived), None)
            body = response.json()
            for member in body.get("members", []):
                if str(member.get("type") or "").upper() == "CUSTOMER":
                    customer_members.append(member)
                if member.get("email"):
                    resolved_email = self.resolve_email(member["email"])
                    members.add(resolved_email)
                    records[resolved_email] = member
            page_token = body.get("nextPageToken")
            if not page_token:
                return members
        raise ConnectorError(f"Workspace group members for {group} exceeded {self.MAX_PAGES} pages")

    def group_members(self, group: str) -> set[str]:
        return self._members(group, include_derived=False)

    def member_raw(self, group: str, email: str, include_derived: bool = False) -> str:
        """The member record Google returned for this person, or why there is none."""
        key = (group, include_derived)
        if key in self._last_404:
            return self._last_404[key]
        record = self._records.get(key, {}).get(email_key(email))
        if record is not None:
            return raw_json(record)
        listed = len(self._records.get(key, {}))
        return raw_json({
            "request": f"GET /admin/directory/v1/groups/{self._group_key(group)}/members",
            "result": f"{email} is not in the response ({listed} members listed)",
        })

    def user_raw(self, email: str) -> str | None:
        return self._user_raw.get(email_key(email))

    def expand_members(self, group: str) -> set[str]:
        """Flatten nested groups so effective access is not undercounted."""
        return self._members(group, include_derived=True)

    def member_paths(self, group: str) -> tuple[dict[str, tuple[str, ...]], bool]:
        """C3: the people in a group, direct or through nested groups.

        Each email maps to the groups between (empty for a direct member; the
        shortest path wins). A group already on the path is not read again,
        and the walk stops at NEST_DEPTH. The flag says the walk stopped there.
        """
        out: dict[str, tuple[str, ...]] = {}
        cut = False

        def walk(name: str, path: tuple[str, ...], seen: frozenset[str]) -> None:
            nonlocal cut
            self._members(name, include_derived=False)
            for email, record in sorted(self._records.get((name, False), {}).items()):
                if str(record.get("type") or "USER").upper() == "GROUP":
                    if email in seen:
                        continue
                    if len(path) >= NEST_DEPTH:
                        cut = True
                        continue
                    walk(email, path + (email,), seen | {email})
                elif email not in out or len(path) < len(out[email]):
                    out[email] = path

        walk(group, (), frozenset({email_key(self._group_key(group))}))
        return out, cut

    def path_text(self, path: tuple[str, ...]) -> str:
        """eng-platform → team-x: group names, without the customer's own domain."""
        suffix = f"@{self._domain.lower()}" if self._domain else ""
        return " → ".join(g[: -len(suffix)] if suffix and g.endswith(suffix) else g for g in path)

    def test_read(self, context: TestReadContext) -> TestReadResult:
        def credential() -> str:
            self._token()
            return "service-account token issued"

        def users() -> str:
            params: dict[str, str | int] = {"maxResults": 1}
            params.update({"domain": self._domain} if self._domain else {"customer": "my_customer"})
            response = self._get("/users", params)
            response.raise_for_status()
            return "users readable (1 row requested)"

        group = context.groups[0] if context.groups else None

        def members(derived: bool) -> Callable[[], str]:
            def run() -> str:
                params: dict[str, Any] = {"maxResults": 1}
                if derived:
                    params["includeDerivedMembership"] = "true"
                response = self._get(f"/groups/{quote(self._group_key(group or ''), safe='@')}/members", params)
                # A 404 is an error, not a pass: the spec names a group Google does not have.
                response.raise_for_status()
                return f"members of '{group}' readable"
            return run

        checks = [run_check("Issue service-account token", "credential", credential)]
        if checks[0].state != "ok":
            return TestReadResult(checks=tuple(checks))
        checks.append(run_check("Read users", "app_state", users))

        def audit_from_logging() -> str:
            since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=30)
            try:
                body = self._log_entries(since, None, 1)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 403:
                    raise CoverageGap(
                        f"grant roles/logging.viewer on organizations/{self._organization} to read "
                        "admin changes from Cloud Logging (HTTP 403)") from None
                raise
            if not body.get("entries"):
                return ("Cloud Logging readable, but no Workspace admin change in the last 30 days: check that "
                        "Google Cloud sharing is on in the Admin console (Account settings > Legal and compliance)")
            return "admin changes readable from Cloud Logging (1 event requested)"

        def audit() -> str:
            if self._reports_token is None:
                raise CoverageGap("the admin audit log is not configured")
            try:
                response = self._client.get(
                    self.REPORTS,
                    headers={"Authorization": f"Bearer {self._reports_token()}"},
                    params={"maxResults": 1},
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise CoverageGap(
                    "set the Google Cloud organization id to read changes from Cloud Logging "
                    f"(the Reports API needs delegation to a user; HTTP {exc.response.status_code})"
                ) from None
            return "admin audit log readable (1 activity requested)"

        if self._uses_logging():
            checks.append(run_check("Read admin changes (Cloud Logging)", "changes", audit_from_logging))
        else:
            checks.append(run_check("Read admin audit log", "changes", audit))

        def residual() -> str:
            # Any user proves the scope: read the tokens of the first one listed.
            params: dict[str, str | int] = {"maxResults": 1}
            params.update({"domain": self._domain} if self._domain else {"customer": "my_customer"})
            listed = self._get("/users", params)
            listed.raise_for_status()
            users = listed.json().get("users") or []
            if not users:
                return "no user to read tokens for"
            response = self._security_get(f"/users/{quote(users[0]['primaryEmail'], safe='@')}/tokens")
            response.raise_for_status()
            return "tokens readable (1 user read). The scope can also revoke tokens; the system only reads."

        checks.append(run_check("Read OAuth tokens and app passwords", "residual", residual))
        if group:
            checks.append(run_check("Read group members", "membership", members(False)))
            checks.append(run_check("Expand nested membership", "group_expansion", members(True)))
        else:
            checks.append(skipped("Read group members", "membership", "no Workspace group in the spec"))
        return TestReadResult(checks=tuple(checks))

    # -- change log (Admin Reports, read-only) ---------------------------

    LOGGING = "https://logging.googleapis.com/v2/entries:list"

    def _uses_logging(self) -> bool:
        return bool(self._organization and self._logging_token is not None)

    def _log_entries(self, since: datetime, until: datetime | None, page_size: int,
                     page_token: str | None = None) -> dict[str, Any]:
        window = f'timestamp>="{since.isoformat(timespec="seconds")}Z"'
        if until is not None:
            window += f' AND timestamp<"{until.isoformat(timespec="seconds")}Z"'
        body: dict[str, Any] = {
            "resourceNames": [f"organizations/{self._organization}"],
            "filter": f'protoPayload.serviceName="admin.googleapis.com" AND {window}',
            "orderBy": "timestamp asc",
            "pageSize": page_size,
        }
        if page_token:
            body["pageToken"] = page_token
        if self._logging_token is None:
            raise ConnectorError("Cloud Logging is not set up for this connector")
        response = self._logging_client.post(
            self.LOGGING, headers={"Authorization": f"Bearer {self._logging_token()}"}, json=body)
        response.raise_for_status()
        return json_object(response)

    def _changes_from_logging(self, since: datetime, until: datetime) -> list[ChangeEvent]:
        events: list[ChangeEvent] = []
        token: str | None = None
        for _ in range(20):
            body = self._log_entries(since, until, 1000, token)
            for entry in body.get("entries", []):
                events.extend(_workspace_events(log_activity(entry), raw=raw_json(entry)))
            token = body.get("nextPageToken")
            if not token:
                break
        else:
            raise ConnectorError("Workspace Cloud Logging entries exceeded 20 pages")
        return events

    def _reports_pages(self, url: str, params: dict[str, Any], optional: bool = False) -> list[ChangeEvent]:
        if self._reports_token is None:
            return []
        events: list[ChangeEvent] = []
        q = dict(params)
        for _ in range(20):
            response = self._client.get(
                url,
                headers={"Authorization": f"Bearer {self._reports_token()}"},
                params=q,
            )
            if optional and response.status_code in (400, 403, 404):
                return events
            response.raise_for_status()
            body = response.json()
            for activity in body.get("items", []):
                events.extend(_workspace_events(activity))
            token = body.get("nextPageToken")
            if not token:
                break
            q["pageToken"] = token
        else:
            raise ConnectorError("Workspace Admin Reports exceeded 20 pages")
        return events

    def changes(self, since: datetime, until: datetime) -> list[ChangeEvent]:
        if self._uses_logging():
            return self._changes_from_logging(since, until)
        if self._reports_token is None:
            return []
        params: dict[str, Any] = {
            "startTime": since.isoformat(timespec="seconds") + "Z",
            "endTime": until.isoformat(timespec="seconds") + "Z",
            "maxResults": 1000,
        }
        events = self._reports_pages(self.REPORTS, params)
        # #58: user/owner-made group membership changes live in Groups Enterprise activity report.
        events.extend(self._reports_pages(self.REPORTS_GROUPS, params, optional=True))
        return events

    def member_add_attribution(self, group: str, email: str,
                               events: list[ChangeEvent] | None = None) -> tuple[str, str, str | None]:
        """#58: classify who added `email` to `group` (or a nested group in `group`).

        Returns (kind, detail, raw) where kind is 'okta' | 'person' | 'missing'.
        """
        target_email = email_key(email)
        if not target_email:
            return ("missing", "Added by unknown (no email)", None)
        if events is None:
            if self._recent_changes is None:
                now = datetime.now(UTC).replace(tzinfo=None)
                try:
                    self._recent_changes = self.changes(now - timedelta(days=180), now)
                except (httpx.HTTPError, ConnectorError):
                    self._recent_changes = []
            events = self._recent_changes
        paths, _cut = self.member_paths(group)
        path = paths.get(target_email) or ()
        # Check the direct group, or the nested group(s) on the path (C3).
        candidate_groups = {self._group_key(group)} | {self._group_key(g) for g in path}
        add_actions = {"ADD_GROUP_MEMBER", "add_member"}
        matched = [
            ev for ev in events
            if ev.action in add_actions
            and target_email in {email_key(p) for p in ev.people}
            and bool(candidate_groups & {self._group_key(g) for g in ev.groups})
        ]
        if not matched:
            return ("missing", "Added by unknown (outside retention window)", None)
        latest = max(matched, key=lambda ev: ev.occurred_at)
        actor = email_key(latest.actor)
        if self._okta_api_admin and actor == self._okta_api_admin:
            return ("okta", "Added by Okta", latest.raw)
        return ("person", f"Added by {actor or 'unknown actor'}", latest.raw)

    USERS_TTL = 60.0

    def list_users(self) -> list[dict[str, Any]]:
        """Every user of the domain (or customer), cached per pass (USERS_TTL)."""
        now = time.monotonic()
        if self._users_cache is not None and now - self._users_cache[0] < self.USERS_TTL:
            return self._users_cache[1]
        users: list[dict[str, Any]] = []
        params: dict[str, Any] = {"maxResults": 500, "projection": "basic"}
        params.update({"domain": self._domain} if self._domain else {"customer": "my_customer"})
        for _ in range(200):
            response = self._get("/users", params)
            response.raise_for_status()
            body = response.json()
            users.extend(body.get("users") or [])
            token = body.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        else:
            raise ConnectorError("Workspace users.list exceeded 200 pages")
        aliases: dict[str, str] = {}
        for user in users:
            primary = email_key(user.get("primaryEmail"))
            if not primary:
                continue
            for alias in (*(user.get("aliases") or []), *(user.get("nonEditableAliases") or [])):
                key = email_key(alias)
                if key and key != primary:
                    aliases[key] = primary
        self._alias_map = aliases
        self._users_cache = (time.monotonic(), users)
        return users

    def alias_map(self) -> dict[str, str]:
        """Map lower-cased Workspace aliases / nonEditableAliases to primaryEmail."""
        if self._alias_map is None:
            try:
                self.list_users()
            except httpx.HTTPError:
                return {}
        return self._alias_map or {}

    def resolve_email(self, email: str | None) -> str:
        """Resolve a Workspace alias email to primaryEmail when alias_map is loaded."""
        key = email_key(email)
        if not key:
            return ""
        if self._alias_map is None:
            return key
        return self._alias_map.get(key, key)

    def member_records(self, group: str) -> dict[str, dict[str, Any]]:
        """Direct members of a group with their records (type, role), by email."""
        self._members(group, include_derived=False)
        return dict(self._records.get((group, False), {}))

    def internal_domains(self) -> set[str]:
        """The customer's own domains: from its users, plus the configured domain."""
        domains = {domain_key(self._domain)} if self._domain else set()
        for user in self.list_users():
            for email in [user.get("primaryEmail") or "", *(user.get("aliases") or [])]:
                if "@" in email:
                    domains.add(domain_key(email.rsplit("@", 1)[1]))
        return domains

    def group_settings(self, group: str) -> dict[str, Any] | None:
        """Groups Settings for a group (opt-in), or None when not enabled."""
        if self._settings_token is None:
            return None
        response = self._client.get(
            f"{GROUP_SETTINGS_URL}/{quote(self._group_key(group), safe='@')}",
            headers={"Authorization": f"Bearer {self._settings_token()}"}, params={"alt": "json"},
        )
        response.raise_for_status()
        return json_object(response)

    @staticmethod
    def _is_dynamic_group(body: dict[str, Any]) -> bool:
        labels = body.get("labels")
        has_label = isinstance(labels, dict) and DYNAMIC_GROUP_LABEL in labels
        return has_label or bool(body.get("dynamicGroupMetadata"))

    def _dynamic_group_metadata(self, group_key: str) -> dict[str, Any] | None:
        """Check Cloud Identity (then Directory group metadata) for a Dynamic Group."""
        lookup = self._client.get(
            f"{CLOUD_IDENTITY_GROUPS_URL}/groups:lookup",
            headers={"Authorization": f"Bearer {self._token()}"},
            params={"groupKey.id": group_key},
        )
        if lookup.status_code == 200:
            name = str(json_object(lookup).get("name") or "").strip()
            if name:
                detail = self._client.get(
                    f"{CLOUD_IDENTITY_GROUPS_URL}/{name.lstrip('/')}",
                    headers={"Authorization": f"Bearer {self._token()}"},
                )
                if detail.status_code == 200:
                    body = json_object(detail)
                    return body if self._is_dynamic_group(body) else None
                if detail.status_code in (401, 403):
                    self._config_unread.append(ConfigUnread(
                        "Dynamic groups",
                        f"Cloud Identity groups.get returned HTTP {detail.status_code} for {group_key}",
                        ("group_is_dynamic",),
                    ))
                    return None
                if detail.status_code != 404:
                    detail.raise_for_status()
        elif lookup.status_code in (401, 403):
            self._config_unread.append(ConfigUnread(
                "Dynamic groups",
                f"Cloud Identity groups:lookup returned HTTP {lookup.status_code} for {group_key}",
                ("group_is_dynamic",),
            ))
        elif lookup.status_code not in (400, 404):
            lookup.raise_for_status()

        directory = self._get(f"/groups/{quote(group_key, safe='@')}")
        if directory.status_code == 200:
            body = json_object(directory)
            return body if self._is_dynamic_group(body) else None
        if directory.status_code not in (400, 401, 403, 404):
            directory.raise_for_status()
        return None

    def _customer_member_paths(self, group: str) -> list[tuple[tuple[str, ...], dict[str, Any]]]:
        """Collect CUSTOMER (all-users-in-domain) members in ``group`` or nested groups."""
        found: list[tuple[tuple[str, ...], dict[str, Any]]] = []
        queue: list[tuple[str, tuple[str, ...], frozenset[str]]] = [
            (group, (), frozenset({email_key(self._group_key(group))})),
        ]
        while queue:
            name, path, seen = queue.pop(0)
            for member in self._customer_members.get((name, False), []):
                found.append((path, member))
            if len(path) >= NEST_DEPTH:
                continue
            for email, record in sorted(self._records.get((name, False), {}).items()):
                if str(record.get("type") or "USER").upper() == "GROUP" and email not in seen:
                    queue.append((email, path + (email,), seen | {email}))
        return found

    def config_unread(self) -> list[ConfigUnread]:
        """Parts of the last configuration check whose read failed or lacked scope/plan."""
        return list(self._config_unread)

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """External members, open joins, Gmail delegates, OAuth/DWD grants, and JML/admin resurrection risks."""
        self._config_unread = []
        issues: list[ConfigIssue] = []

        def _run_section(what: str, codes: tuple[str, ...], fn: Callable[[], list[ConfigIssue]]) -> list[ConfigIssue]:
            try:
                return fn()
            except (httpx.HTTPError, ConnectorError) as exc:
                log.warning("workspace configuration part not read: %s: %s", what, exc)
                self._config_unread.append(ConfigUnread(what, f"{what} read failed: {type(exc).__name__}", codes))
                return []

        try:
            users = self.list_users()
        except (httpx.HTTPError, ConnectorError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404:
                users = []
            else:
                log.warning("workspace configuration part not read: users: %s", exc)
                self._config_unread.append(ConfigUnread(
                    "Workspace users",
                    f"Workspace users read failed: {type(exc).__name__}",
                    ("inactive_admin_role", "break_glass_no_2sv", "workspace_ou_mismatch"),
                ))
                users = []
        users_by_email = {
            email_key(u.get("primaryEmail")): u
            for u in users if email_key(u.get("primaryEmail"))
        }
        google = sorted({(g, app) for app, path, g in context.grants
                         if app == "workspace" or (app == "gcp" and path != "federation")})
        if google:
            def _group_issues() -> list[ConfigIssue]:
                group_out: list[ConfigIssue] = []
                cloud = {g for g, app in google if app == "gcp"}
                internal = self.internal_domains()
                for group in sorted({g for g, _ in google}):
                    key = self._group_key(group)
                    bound = " · the group has a GCP binding" if group in cloud else ""
                    paths, _cut = self.member_paths(group)
                    records = dict(self._records.get((group, False), {}))
                    settings = self.group_settings(group)
                    allows = None if settings is None else str(settings.get("allowExternalMembers", "")).lower() == "true"
                    seen_external: set[str] = set()
                    for email, path in sorted(paths.items()):
                        u = users_by_email.get(email)
                        if u is not None and (u.get("suspended") or u.get("archived")):
                            state = "archived" if u.get("archived") else "suspended"
                            via = f" through {self.path_text(path)}" if path else ""
                            group_out.append(google_issue(
                                "suspended_in_privileged_group",
                                email,
                                f"{state} in Workspace; still in {key}{via}{bound}",
                                "high",
                                raw=raw_json({"group": key, "path": list(path), "user": u}),
                            ))
                        if email.rsplit("@", 1)[-1] in internal:
                            continue
                        seen_external.add(email)
                        via = f" through {self.path_text(path)}" if path else ""
                        member_rec = self._records.get((path[-1] if path else group, False), {}).get(email)
                        group_out.append(google_issue(
                            "group_external_members", email,
                            f"in {key}{via}{bound} · {CLASSIFIED}",
                            "high" if group in cloud else None,
                            raw=raw_json({"group": key, "path": list(path), "member": member_rec or {"email": email}})))
                    for email, record in sorted(records.items()):
                        if email in seen_external or email.rsplit("@", 1)[-1] in internal:
                            continue
                        if str(record.get("type") or "USER").upper() == "GROUP":
                            group_out.append(google_issue(
                                "group_external_members", email,
                                f"external group in {key}{bound} · {CLASSIFIED}",
                                "high" if group in cloud else None,
                                raw=raw_json({"group": key, "member": record})))
                    for email, record in sorted(records.items()):
                        member_type = str(record.get("type") or "USER").upper()
                        role = str(record.get("role") or "").upper()
                        if member_type == "USER" and role in {"OWNER", "MANAGER"} and email != self._okta_api_admin:
                            group_out.append(google_issue(
                                "group_unexpected_owner", email,
                                f"holds {role} role in {key}{bound}",
                                "high" if group in cloud else None,
                                raw=raw_json({"group": key, "member": record}),
                            ))
                    for path, member in self._customer_member_paths(group):
                        via = f" through {self.path_text(path)}" if path else ""
                        group_out.append(google_issue(
                            "group_contains_org_wide", key,
                            f"contains all-users CUSTOMER member{via}{bound}",
                            "high",
                            raw=raw_json({"group": key, "path": list(path), "member": member}),
                        ))
                    dynamic_meta = self._dynamic_group_metadata(key)
                    if dynamic_meta is not None:
                        group_out.append(google_issue(
                            "group_is_dynamic", key,
                            f"is a Google Dynamic Group; Okta Group Push cannot manage membership{bound}",
                            "high" if group in cloud else None,
                            raw=raw_json(dynamic_meta),
                        ))
                    if settings is None:
                        continue
                    join = str(settings.get("whoCanJoin") or "")
                    if join in OPEN_JOIN:
                        who = "anyone in the domain" if join == "ALL_IN_DOMAIN_CAN_JOIN" else "anyone"
                        group_out.append(google_issue("group_self_join", key, f"{who} can join without approval{bound}",
                                                      "high" if group in cloud else None, raw=raw_json(settings)))
                    if allows and group in cloud:
                        group_out.append(google_issue("group_allows_external", key,
                                                      "allows members outside the domain · has a Google Cloud binding",
                                                      raw=raw_json(settings)))
                    moderate = str(settings.get("whoCanModerateMembers") or "")
                    add = str(settings.get("whoCanAdd") or "")
                    if moderate in OPEN_MODERATE or add in OPEN_ADD:
                        who_add = (
                            "anyone in the group"
                            if moderate == "ALL_MEMBERS" or add == "ALL_MEMBERS_CAN_ADD"
                            else "owners and managers"
                            if moderate == "OWNERS_AND_MANAGERS"
                            else "owners"
                        )
                        group_out.append(google_issue(
                            "group_who_can_add", key,
                            f"{who_add} can add members outside the push{bound}",
                            "high" if group in cloud else None,
                            raw=raw_json(settings),
                        ))
                return group_out

            issues += _run_section(
                "Workspace groups",
                ("group_external_members", "group_self_join", "group_allows_external", "group_who_can_add",
                 "group_unexpected_owner", "group_is_dynamic", "group_contains_org_wide",
                 "suspended_in_privileged_group"),
                _group_issues,
            )
        issues += _run_section(
            "Workspace admins and 2SV",
            ("inactive_admin_role", "break_glass_no_2sv", "cloud_identity_fallback"),
            lambda: self._admin_and_fallback_issues(context, users),
        )
        issues += _run_section(
            "Workspace OUs and licenses",
            ("workspace_ou_mismatch", "workspace_license_missing", "suspended_holds_license", "hidden_gal_unmanaged"),
            lambda: self._ou_license_gal_issues(context, users, users_by_email),
        )
        issues += _run_section(
            "Gmail delegates",
            ("gmail_delegate_risk", "gmail_forwarding_leaver"),
            lambda: self._gmail_delegate_issues(context),
        )
        issues += _run_section(
            "Calendar delegates",
            ("calendar_delegate_risk",),
            lambda: self._calendar_delegate_issues(context),
        )
        issues += _run_section(
            "Shared Drives",
            ("shared_drive_direct_leaver",),
            lambda: self._shared_drive_issues(context),
        )
        issues += _run_section(
            "Workspace Sheets IAM",
            ("workspace_sheet_iam_risk",),
            lambda: self._sheet_iam_issues(context),
        )
        issues.extend(_run_section(
            "OAuth and DWD grants",
            ("oauth_token_leaver", "oauth_high_privilege_grant", "unapproved_wide_oauth_grant"),
            lambda: self._oauth_and_dwd_issues(context),
        ))
        issues.extend(_run_section(
            "Provisioning admin",
            ("provisioning_admin_broken",),
            lambda: self._provisioning_admin_issues(context),
        ))
        return issues

    def license_assignments(self, customer_id: str = "my_customer") -> dict[str, list[dict[str, Any]]] | None:
        """#218: read Workspace license assignments (opt-in apps.licensing scope)."""
        if self._licensing_token is None:
            return None
        try:
            token = self._licensing_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {LICENSING_SCOPE} to read Workspace licenses (HTTP {exc.response.status_code})"
            ) from None
        by_email: dict[str, list[dict[str, Any]]] = {}
        params: dict[str, Any] = {"customerId": customer_id, "maxResults": 1000}
        for _ in range(200):
            response = self._client.get(
                LICENSING_URL,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403):
                raise CoverageGap(
                    f"delegate {LICENSING_SCOPE} to read Workspace licenses (HTTP {response.status_code})"
                )
            response.raise_for_status()
            body = json_object(response)
            for item in body.get("items") or []:
                email = email_key(item.get("userId"))
                if email:
                    by_email.setdefault(email, []).append(item)
            next_token = body.get("nextPageToken")
            if not next_token:
                break
            params["pageToken"] = next_token
        else:
            raise ConnectorError("Workspace licenseAssignments exceeded 200 pages")
        return by_email

    def _ou_license_gal_issues(
        self,
        context: ConfigAuditContext,
        users: list[dict[str, Any]],
        users_by_email: dict[str, dict[str, Any]],
    ) -> list[ConfigIssue]:
        """#218: expected_ou mismatch, missing/suspended licenses, and hidden-from-GAL unmanaged accounts."""
        issues: list[ConfigIssue] = []

        # 1. Organizational Unit (OU) verification against baseline expected_ou.
        for group, expected_ou in sorted(context.expected_ous):
            expected_norm = expected_ou.strip()
            if not expected_norm:
                continue
            key = self._group_key(group)
            paths, _cut = self.member_paths(group)
            for email in sorted(paths):
                u = users_by_email.get(email)
                if u is None or u.get("suspended") or u.get("archived"):
                    continue
                actual_ou = str(u.get("orgUnitPath") or "/")
                if actual_ou != expected_norm:
                    issues.append(google_issue(
                        "workspace_ou_mismatch",
                        email,
                        f"orgUnitPath {actual_ou} != expected {expected_norm} (group {key})",
                        "medium",
                        raw=raw_json({"group": key, "expected_ou": expected_norm, "user": u}),
                    ))

        # 2 & 3. Opt-in license assignments (coverage gap when scope missing/denied).
        customer_id = next((str(u.get("customerId")) for u in users if u.get("customerId")), "my_customer")
        try:
            licenses = self.license_assignments(customer_id)
        except CoverageGap as gap:
            self._config_unread.append(ConfigUnread(
                "workspace licenses", str(gap), ("workspace_license_missing", "suspended_holds_license"),
            ))
            licenses = None
        if licenses is not None:
            ws_groups = sorted({g for app, _path, g in context.grants if app == "workspace"})
            baseline_members: set[str] = set()
            for g in ws_groups:
                paths, _cut = self.member_paths(g)
                baseline_members.update(paths)
            for user in users:
                email = email_key(user.get("primaryEmail"))
                if not email:
                    continue
                user_licenses = licenses.get(email, [])
                suspended = bool(user.get("suspended") or user.get("archived"))
                if not suspended and email in baseline_members and not user_licenses:
                    issues.append(google_issue(
                        "workspace_license_missing",
                        email,
                        "active baseline user has no Workspace license assigned",
                        "high",
                        raw=raw_json({"user": user, "licenses": user_licenses}),
                    ))
                elif suspended and user_licenses:
                    skus = ", ".join(sorted({str(item.get("skuName") or item.get("skuId") or "seat") for item in user_licenses}))
                    issues.append(google_issue(
                        "suspended_holds_license",
                        email,
                        f"suspended user still holds Workspace license ({skus})",
                        "low",
                        raw=raw_json({"user": user, "licenses": user_licenses}),
                    ))

        # 4. Hidden from Global Address List (unmanaged / leaver active accounts).
        if context.active_emails:
            for user in users:
                if user.get("suspended") or user.get("archived"):
                    continue
                if user.get("includeInGlobalAddressList") is False:
                    email = email_key(user.get("primaryEmail"))
                    if email and email not in context.active_emails:
                        issues.append(google_issue(
                            "hidden_gal_unmanaged",
                            email,
                            "active unmanaged or leaver account is hidden from the Global Address List",
                            "medium",
                            raw=raw_json(user),
                        ))
        return issues

    def _admin_and_fallback_issues(
        self, context: ConfigAuditContext, users: list[dict[str, Any]],
    ) -> list[ConfigIssue]:
        """#223: inactive admin roles, Super Admins without 2SV, and Cloud Identity Free fallback."""
        issues: list[ConfigIssue] = []
        admins = self.admin_assignments(users)
        if self._privilege_unread:
            self._config_unread.append(ConfigUnread(
                "admin role assignments", self._privilege_unread, ("inactive_admin_role",),
            ))
        for user in users:
            email = email_key(user.get("primaryEmail"))
            if not email:
                continue
            suspended = bool(user.get("suspended"))
            archived = bool(user.get("archived"))
            admin_info = admins.get(email, {})
            priv = admin_info.get("privilege") or (
                "Super Admin" if user.get("isAdmin") else "Delegated Admin" if user.get("isDelegatedAdmin") else ""
            )
            if (suspended or archived) and priv:
                state = "archived" if archived else "suspended"
                issues.append(google_issue(
                    "inactive_admin_role",
                    email,
                    f"{state} in Workspace; still holds {priv}",
                    "high",
                    raw=raw_json({"user": user, "admin": admin_info}),
                ))
            if user.get("isAdmin") and user.get("isEnrolledIn2Sv") is False:
                issues.append(google_issue(
                    "break_glass_no_2sv",
                    email,
                    "Workspace Super Admin has 2-step verification off",
                    "high",
                    raw=raw_json(user),
                ))
            if not suspended and not archived and context.active_emails and email not in context.active_emails:
                issues.append(google_issue(
                    "cloud_identity_fallback",
                    email,
                    "active in Workspace while not active in Okta (retains Cloud Identity / GCP / Group access)",
                    "high",
                    raw=raw_json(user),
                ))
        return issues

    def _provisioning_admin_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """#215: Verify the configured Okta->Workspace provisioning admin SPOF is active & admin."""
        if not self._okta_api_admin:
            return []
        try:
            users = self.list_users()
        except httpx.HTTPError as exc:
            self._config_unread.append(ConfigUnread(
                "provisioning admin account",
                f"GET /users failed ({type(exc).__name__})",
                ("provisioning_admin_broken",),
            ))
            return []
        admin_user = next(
            (u for u in users if email_key(u.get("primaryEmail")) == self._okta_api_admin),
            None,
        )
        if admin_user is None:
            return [google_issue(
                "provisioning_admin_broken",
                self._okta_api_admin,
                "provisioning admin account is missing or deleted in Workspace",
                "high",
                raw=raw_json({"okta_api_admin": self._okta_api_admin, "found": False}),
            )]
        if admin_user.get("archived") or admin_user.get("suspended"):
            state = "archived" if admin_user.get("archived") else "suspended"
            return [google_issue(
                "provisioning_admin_broken",
                self._okta_api_admin,
                f"provisioning admin account is {state} in Workspace",
                "high",
                raw=raw_json(admin_user),
            )]
        if context.active_emails and self._okta_api_admin not in context.active_emails:
            return [google_issue(
                "provisioning_admin_broken",
                self._okta_api_admin,
                "provisioning admin account is not active in the identity provider",
                "high",
                raw=raw_json(admin_user),
            )]
        admins = self.admin_assignments(users)
        has_admin = bool(admin_user.get("isAdmin")) or bool(admins.get(self._okta_api_admin))
        if not has_admin and self._privilege_unread:
            self._config_unread.append(ConfigUnread(
                "provisioning admin privileges",
                self._privilege_unread,
                ("provisioning_admin_broken",),
            ))
            return []
        if not has_admin:
            return [google_issue(
                "provisioning_admin_broken",
                self._okta_api_admin,
                "provisioning admin account has no admin privilege in Workspace",
                "high",
                raw=raw_json({"user": admin_user, "admin_assignments": admins.get(self._okta_api_admin)}),
            )]
        return []

    def list_mailbox_delegates(self, user_email: str) -> tuple[list[dict[str, Any]], str | None]:
        """Read active Gmail delegates for ``user_email`` via users.settings.delegates.list."""
        if self._gmail_token_factory is None:
            raise CoverageGap(f"delegate {GMAIL_READONLY_SCOPE} to read Gmail mailbox delegates")
        try:
            token = self._gmail_token_factory(user_email)()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {GMAIL_READONLY_SCOPE} to read Gmail mailbox delegates "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        response = self._client.get(
            f"{GMAIL_DELEGATES_URL}/{quote(user_email, safe='@')}/settings/delegates",
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code in (401, 403):
            raise CoverageGap(
                f"delegate {GMAIL_READONLY_SCOPE} to read Gmail mailbox delegates (HTTP {response.status_code})"
            )
        if response.status_code in (400, 404):
            return [], None
        response.raise_for_status()
        body = json_object(response)
        return list(body.get("delegates") or []), raw_json(body)

    @staticmethod
    def _delegate_iam_reason(
        email: str, users_by_email: dict[str, dict[str, Any]], active_emails: frozenset[str],
    ) -> str | None:
        user = users_by_email.get(email)
        if user is None:
            return "account missing or deleted in Workspace"
        if user.get("archived"):
            return "Workspace account is archived"
        if user.get("suspended"):
            return "Workspace account is suspended"
        if active_emails and email not in active_emails:
            return "deactivated or unmanaged in IdP"
        return None

    def _gmail_delegate_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        if self._gmail_token_factory is None:
            return []
        users = self.list_users()
        users_by_email = {
            email_key(u.get("primaryEmail")): u
            for u in users if email_key(u.get("primaryEmail"))
        }
        group_emails = {
            email_key(g.get("email"))
            for g in self.list_groups() if email_key(g.get("email"))
        }
        group_cache: dict[str, tuple[dict[str, tuple[str, ...]], bool]] = {}
        issues: list[ConfigIssue] = []
        for mailbox in sorted(users_by_email):
            try:
                delegates, raw_body = self.list_mailbox_delegates(mailbox)
            except CoverageGap as gap:
                self._config_unread.append(ConfigUnread(
                    "gmail mailbox delegates", str(gap), ("gmail_delegate_risk",),
                ))
                break
            for entry in delegates:
                delegate_email = self.resolve_email(entry.get("delegateEmail"))
                if not delegate_email:
                    continue
                if delegate_email in group_emails:
                    if delegate_email not in group_cache:
                        group_cache[delegate_email] = self.member_paths(delegate_email)
                    paths, _cut = group_cache[delegate_email]
                    resolved = sorted(paths)
                    for member_email, path in sorted(paths.items()):
                        reason = self._delegate_iam_reason(member_email, users_by_email, context.active_emails)
                        if reason is None:
                            continue
                        delegation_path = " -> ".join([mailbox, delegate_email, *path, member_email])
                        issues.append(google_issue(
                            "gmail_delegate_risk",
                            f"{member_email} -> {mailbox}",
                            f"{reason} · path {delegation_path}",
                            raw=raw_json({
                                "mailbox": mailbox,
                                "delegate": entry,
                                "group": delegate_email,
                                "path": delegation_path,
                                "resolved_members": resolved,
                                "delegates_response": raw_body,
                            }),
                        ))
                else:
                    reason = self._delegate_iam_reason(delegate_email, users_by_email, context.active_emails)
                    if reason is None:
                        continue
                    delegation_path = f"{mailbox} -> {delegate_email}"
                    issues.append(google_issue(
                        "gmail_delegate_risk",
                        f"{delegate_email} -> {mailbox}",
                        f"{reason} · path {delegation_path}",
                        raw=raw_json({
                            "mailbox": mailbox,
                            "delegate": entry,
                            "path": delegation_path,
                            "delegates_response": raw_body,
                        }),
                    ))
        for mailbox in sorted(users_by_email):
            reason = self._delegate_iam_reason(mailbox, users_by_email, context.active_emails)
            if reason is None:
                continue
            try:
                auto_forwarding, forwarding_addresses = self.get_gmail_forwarding(mailbox)
            except CoverageGap as gap:
                self._config_unread.append(ConfigUnread(
                    "gmail auto-forwarding", str(gap), ("gmail_forwarding_leaver",),
                ))
                break
            if bool(auto_forwarding.get("enabled")):
                destination = email_key(auto_forwarding.get("emailAddress")) or "unknown"
                disposition = str(auto_forwarding.get("disposition") or "leaveInInbox")
                issues.append(google_issue(
                    "gmail_forwarding_leaver",
                    f"{mailbox} -> {destination}",
                    f"{reason} · auto-forwarding enabled ({disposition})",
                    raw=raw_json({
                        "mailbox": mailbox,
                        "auto_forwarding": auto_forwarding,
                        "forwarding_addresses": forwarding_addresses,
                    }),
                ))
        return issues

    def _gmail_settings_get(self, user_email: str, suffix: str, label: str) -> dict[str, Any] | None:
        if self._gmail_token_factory is None:
            raise CoverageGap(f"delegate {GMAIL_READONLY_SCOPE} to read {label}")
        try:
            token = self._gmail_token_factory(user_email)()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {GMAIL_READONLY_SCOPE} to read {label} (token request HTTP {exc.response.status_code})"
            ) from None
        response = self._client.get(
            f"{GMAIL_DELEGATES_URL}/{quote(user_email, safe='@')}/settings/{suffix}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code in (401, 403):
            raise CoverageGap(
                f"delegate {GMAIL_READONLY_SCOPE} to read {label} (HTTP {response.status_code})"
            )
        if response.status_code in (400, 404):
            return None
        response.raise_for_status()
        return json_object(response)

    def get_gmail_forwarding(self, user_email: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Read Gmail auto-forwarding and verified forwarding addresses for ``user_email``."""
        auto = self._gmail_settings_get(user_email, "autoForwarding", "Gmail auto-forwarding") or {}
        addrs_body = self._gmail_settings_get(
            user_email, "forwardingAddresses", "Gmail forwarding addresses",
        ) or {}
        return auto, list(addrs_body.get("forwardingAddresses") or [])

    def list_calendar_acl(self, user_email: str) -> tuple[list[dict[str, Any]], str | None]:
        """Read Calendar ACLs for ``user_email`` primary calendar (opt-in calendar.readonly)."""
        if self._calendar_token_factory is None:
            raise CoverageGap(f"delegate {CALENDAR_READONLY_SCOPE} to read Calendar ACLs")
        try:
            token = self._calendar_token_factory(user_email)()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {CALENDAR_READONLY_SCOPE} to read Calendar ACLs "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        items: list[dict[str, Any]] = []
        params: dict[str, Any] = {"maxResults": 250}
        last_body: dict[str, Any] = {}
        for _ in range(self.MAX_PAGES):
            response = self._client.get(
                CALENDAR_ACL_URL,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403):
                raise CoverageGap(
                    f"delegate {CALENDAR_READONLY_SCOPE} to read Calendar ACLs (HTTP {response.status_code})"
                )
            if response.status_code in (400, 404):
                return [], None
            response.raise_for_status()
            last_body = json_object(response)
            items.extend(last_body.get("items") or [])
            token_next = last_body.get("nextPageToken")
            if not token_next:
                break
            params["pageToken"] = token_next
        else:
            raise ConnectorError(f"Workspace Calendar ACLs for {user_email} exceeded {self.MAX_PAGES} pages")
        return items, raw_json(last_body)

    def _calendar_delegate_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        if self._calendar_token_factory is None:
            return []
        users = self.list_users()
        users_by_email = {
            email_key(u.get("primaryEmail")): u
            for u in users if email_key(u.get("primaryEmail"))
        }
        group_emails = {
            email_key(g.get("email"))
            for g in self.list_groups() if email_key(g.get("email"))
        }
        group_cache: dict[str, tuple[dict[str, tuple[str, ...]], bool]] = {}
        issues: list[ConfigIssue] = []
        for mailbox in sorted(users_by_email):
            try:
                acls, raw_body = self.list_calendar_acl(mailbox)
            except CoverageGap as gap:
                self._config_unread.append(ConfigUnread(
                    "calendar delegates", str(gap), ("calendar_delegate_risk",),
                ))
                break
            for entry in acls:
                role = str(entry.get("role") or "").lower()
                if role not in {"owner", "writer"}:
                    continue
                scope = entry.get("scope") or {}
                scope_type = str(scope.get("type") or "").lower()
                delegate_email = email_key(scope.get("value"))
                if scope_type not in {"user", "group"} or not delegate_email or delegate_email == mailbox:
                    continue
                if scope_type == "group" or delegate_email in group_emails:
                    if delegate_email not in group_cache:
                        group_cache[delegate_email] = self.member_paths(delegate_email)
                    paths, _cut = group_cache[delegate_email]
                    resolved = sorted(paths)
                    for member_email, path in sorted(paths.items()):
                        reason = self._delegate_iam_reason(member_email, users_by_email, context.active_emails)
                        if reason is None:
                            continue
                        acl_path = " -> ".join([mailbox, delegate_email, *path, member_email])
                        issues.append(google_issue(
                            "calendar_delegate_risk",
                            f"{member_email} -> {mailbox}",
                            f"{reason} · {role} ACL · path {acl_path}",
                            raw=raw_json({
                                "calendar": mailbox,
                                "acl": entry,
                                "group": delegate_email,
                                "path": acl_path,
                                "resolved_members": resolved,
                                "acl_response": raw_body,
                            }),
                        ))
                else:
                    reason = self._delegate_iam_reason(delegate_email, users_by_email, context.active_emails)
                    if reason is None:
                        continue
                    acl_path = f"{mailbox} -> {delegate_email}"
                    issues.append(google_issue(
                        "calendar_delegate_risk",
                        f"{delegate_email} -> {mailbox}",
                        f"{reason} · {role} ACL · path {acl_path}",
                        raw=raw_json({
                            "calendar": mailbox,
                            "acl": entry,
                            "path": acl_path,
                            "acl_response": raw_body,
                        }),
                    ))
        return issues

    def list_shared_drives(self) -> list[dict[str, Any]]:
        """Read all Google Shared Drives (opt-in drive.metadata.readonly)."""
        if self._drive_token is None:
            raise CoverageGap(f"delegate {DRIVE_READONLY_SCOPE} to read Shared Drives")
        try:
            token = self._drive_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {DRIVE_READONLY_SCOPE} to read Shared Drives "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        drives: list[dict[str, Any]] = []
        params: dict[str, Any] = {"pageSize": 100, "useDomainAdminAccess": "true"}
        for _ in range(self.MAX_PAGES):
            response = self._client.get(
                DRIVE_DRIVES_URL,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403):
                raise CoverageGap(
                    f"delegate {DRIVE_READONLY_SCOPE} to read Shared Drives (HTTP {response.status_code})"
                )
            response.raise_for_status()
            body = json_object(response)
            drives.extend(body.get("drives") or [])
            next_token = body.get("nextPageToken")
            if not next_token:
                break
            params["pageToken"] = next_token
        else:
            raise ConnectorError(f"Workspace Shared Drives exceeded {self.MAX_PAGES} pages")
        return drives

    def list_drive_permissions(self, drive_id: str) -> tuple[list[dict[str, Any]], str | None]:
        """Read permissions on a Shared Drive (opt-in drive.metadata.readonly)."""
        return self._list_file_permissions(drive_id, "Shared Drive permissions")

    def list_spreadsheets(self) -> list[dict[str, Any]]:
        """Read Google Sheets files (opt-in drive.metadata.readonly)."""
        if self._drive_token is None:
            raise CoverageGap(f"delegate {DRIVE_READONLY_SCOPE} to read Google Sheets")
        try:
            token = self._drive_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {DRIVE_READONLY_SCOPE} to read Google Sheets "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        files: list[dict[str, Any]] = []
        params: dict[str, Any] = {
            "q": "mimeType='application/vnd.google-apps.spreadsheet' and trashed=false",
            "includeItemsFromAllDrives": "true",
            "supportsAllDrives": "true",
            "corpora": "allDrives",
            "fields": "nextPageToken,files(id,name,mimeType,driveId)",
            "pageSize": 100,
        }
        for _ in range(self.MAX_PAGES):
            response = self._client.get(
                DRIVE_FILES_URL,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403):
                raise CoverageGap(
                    f"delegate {DRIVE_READONLY_SCOPE} to read Google Sheets (HTTP {response.status_code})"
                )
            if response.status_code in (400, 404):
                return []
            response.raise_for_status()
            body = json_object(response)
            files.extend(body.get("files") or [])
            next_token = body.get("nextPageToken")
            if not next_token:
                break
            params["pageToken"] = next_token
        else:
            raise ConnectorError(f"Workspace Google Sheets exceeded {self.MAX_PAGES} pages")
        return files

    def _list_file_permissions(self, file_id: str, label: str) -> tuple[list[dict[str, Any]], str | None]:
        """Read permissions on a Drive file or Shared Drive (opt-in drive.metadata.readonly)."""
        if self._drive_token is None:
            raise CoverageGap(f"delegate {DRIVE_READONLY_SCOPE} to read {label}")
        try:
            token = self._drive_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {DRIVE_READONLY_SCOPE} to read {label} "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        perms: list[dict[str, Any]] = []
        params: dict[str, Any] = {
            "supportsAllDrives": "true",
            "useDomainAdminAccess": "true",
            "fields": "nextPageToken,permissions(id,type,role,emailAddress,displayName,deleted)",
            "pageSize": 100,
        }
        last_body: dict[str, Any] = {}
        for _ in range(self.MAX_PAGES):
            response = self._client.get(
                f"{DRIVE_FILES_URL}/{quote(file_id, safe='')}/permissions",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403):
                raise CoverageGap(
                    f"delegate {DRIVE_READONLY_SCOPE} to read {label} (HTTP {response.status_code})"
                )
            if response.status_code in (400, 404):
                return [], None
            response.raise_for_status()
            last_body = json_object(response)
            perms.extend(last_body.get("permissions") or [])
            next_token = last_body.get("nextPageToken")
            if not next_token:
                break
            params["pageToken"] = next_token
        else:
            raise ConnectorError(f"Workspace {label} for {file_id} exceeded {self.MAX_PAGES} pages")
        return perms, raw_json(last_body)

    def _shared_drive_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        if self._drive_token is None:
            return []
        users = self.list_users()
        users_by_email = {
            email_key(u.get("primaryEmail")): u
            for u in users if email_key(u.get("primaryEmail"))
        }
        try:
            drives = self.list_shared_drives()
        except CoverageGap as gap:
            self._config_unread.append(ConfigUnread(
                "shared drives", str(gap), ("shared_drive_direct_leaver",),
            ))
            return []
        issues: list[ConfigIssue] = []
        for drive in drives:
            drive_id = str(drive.get("id") or "").strip()
            if not drive_id:
                continue
            drive_name = str(drive.get("name") or drive_id)
            try:
                perms, raw_body = self.list_drive_permissions(drive_id)
            except CoverageGap as gap:
                self._config_unread.append(ConfigUnread(
                    "shared drives", str(gap), ("shared_drive_direct_leaver",),
                ))
                break
            for perm in perms:
                if str(perm.get("type") or "").lower() != "user":
                    continue
                role = str(perm.get("role") or "")
                if role.lower() not in {"organizer", "fileorganizer", "writer", "commenter", "reader"}:
                    continue
                email = email_key(perm.get("emailAddress"))
                if not email:
                    continue
                reason = self._delegate_iam_reason(email, users_by_email, context.active_emails)
                if reason is None:
                    continue
                issues.append(google_issue(
                    "shared_drive_direct_leaver",
                    f"{email} -> {drive_name}",
                    f"{reason} · direct {role} on Shared Drive {drive_name}",
                    raw=raw_json({
                        "drive": drive,
                        "permission": perm,
                        "permissions_response": raw_body,
                    }),
                ))
        return issues

    def _sheet_iam_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        if self._drive_token is None:
            return []
        try:
            sheets = self.list_spreadsheets()
        except CoverageGap as gap:
            self._config_unread.append(ConfigUnread(
                "google sheets", str(gap), ("workspace_sheet_iam_risk",),
            ))
            return []
        if not sheets:
            return []
        users = self.list_users()
        users_by_email = {
            email_key(u.get("primaryEmail")): u
            for u in users if email_key(u.get("primaryEmail"))
        }
        group_emails = {
            email_key(g.get("email"))
            for g in self.list_groups() if email_key(g.get("email"))
        }
        group_cache: dict[str, tuple[dict[str, tuple[str, ...]], bool]] = {}
        issues: list[ConfigIssue] = []
        seen: set[tuple[str, str, str]] = set()
        for sheet in sheets:
            sheet_id = str(sheet.get("id") or "").strip()
            if not sheet_id:
                continue
            sheet_name = str(sheet.get("name") or sheet_id)
            try:
                perms, raw_body = self._list_file_permissions(sheet_id, "Google Sheet permissions")
            except CoverageGap as gap:
                self._config_unread.append(ConfigUnread(
                    "google sheets", str(gap), ("workspace_sheet_iam_risk",),
                ))
                break
            for perm in perms:
                if perm.get("deleted"):
                    continue
                ptype = str(perm.get("type") or "").lower()
                role = str(perm.get("role") or "")
                if role.lower() not in {"owner", "organizer", "fileorganizer", "writer", "commenter", "reader"}:
                    continue
                email = email_key(perm.get("emailAddress"))
                if not email:
                    continue
                if ptype == "group" or (ptype == "user" and email in group_emails):
                    if email not in group_cache:
                        group_cache[email] = self.member_paths(email)
                    paths, _cut = group_cache[email]
                    resolved = sorted(paths)
                    for member_email, path in sorted(paths.items()):
                        reason = self._delegate_iam_reason(member_email, users_by_email, context.active_emails)
                        if reason is None:
                            continue
                        sheet_path = " -> ".join([sheet_name, email, *path, member_email])
                        key = (sheet_id, member_email, sheet_path)
                        if key in seen:
                            continue
                        seen.add(key)
                        issues.append(google_issue(
                            "workspace_sheet_iam_risk",
                            f"{member_email} -> {sheet_name}",
                            f"{reason} · {role} via group {email} · path {sheet_path}",
                            raw=raw_json({
                                "sheet": sheet,
                                "permission": perm,
                                "group": email,
                                "path": sheet_path,
                                "resolved_members": resolved,
                                "permissions_response": raw_body,
                            }),
                        ))
                elif ptype == "user":
                    reason = self._delegate_iam_reason(email, users_by_email, context.active_emails)
                    if reason is None:
                        continue
                    sheet_path = f"{sheet_name} -> {email}"
                    key = (sheet_id, email, sheet_path)
                    if key in seen:
                        continue
                    seen.add(key)
                    issues.append(google_issue(
                        "workspace_sheet_iam_risk",
                        f"{email} -> {sheet_name}",
                        f"{reason} · direct {role} on Sheet {sheet_name}",
                        raw=raw_json({
                            "sheet": sheet,
                            "permission": perm,
                            "path": sheet_path,
                            "permissions_response": raw_body,
                        }),
                    ))
        return issues

    def list_groups(self) -> list[dict[str, Any]]:
        """Every group of the domain (or customer)."""
        groups: list[dict[str, Any]] = []
        params: dict[str, Any] = {"maxResults": 200}
        params.update({"domain": self._domain} if self._domain else {"customer": "my_customer"})
        for _ in range(200):
            response = self._get("/groups", params)
            response.raise_for_status()
            body = response.json()
            groups.extend(body.get("groups") or [])
            token = body.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        else:
            raise ConnectorError("Workspace groups.list exceeded 200 pages")
        return groups

    def groups_by_member(self) -> dict[str, list[str]]:
        """Direct group memberships by member email."""
        out: dict[str, list[str]] = {}
        for group in self.list_groups():
            email = group.get("email") or ""
            for member in self._members(email, include_derived=False):
                out.setdefault(email_key(member), []).append(email)
        return out

    def user_state(self, email: str) -> str:
        """active, suspended, archived or deleted.

        Archived (the Archived User license) and suspended accounts cannot
        sign in, but keep their tokens and app passwords: a restore or an
        unarchive makes them work again.
        """
        if not email_key(email):
            raise ConnectorError("cannot look up a Workspace user without an email")
        response = self._get(f"/users/{quote(email, safe='@')}")
        if response.status_code == 404:
            self._user_raw[email_key(email)] = raw_http(response)
            return "deleted"
        response.raise_for_status()
        body = response.json()
        self._user_raw[email_key(email)] = raw_json(body)
        self._user_records[email_key(email)] = body
        if body.get("archived"):
            return "archived"
        if body.get("suspended"):
            return "suspended"
        return "active"

    def last_sign_in(self, email: str) -> Usage | None:
        """C4: the Google account's last sign-in (lastLoginTime; 1970 means never)."""
        key = email_key(email)
        if key not in self._user_records:
            if self.user_state(email) == "deleted":
                return None
        body = self._user_records.get(key)
        if body is None:
            return None
        at = parse_instant(body.get("lastLoginTime"))
        return Usage(
            at=at if at is not None and at.year > 1970 else None,
            since=parse_instant(body.get("creationTime")),
            source="Google account last sign-in (Directory API lastLoginTime)",
            raw=raw_json({k: body.get(k) for k in ("primaryEmail", "lastLoginTime", "creationTime")}),
        )

    def _security_get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        if self._security_token is None:
            raise CoverageGap(f"delegate {SECURITY_SCOPE} to read tokens and app passwords")
        try:
            token = self._security_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {SECURITY_SCOPE} to read tokens and app passwords "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        response = self._client.get(f"{self.BASE}{path}", headers={"Authorization": f"Bearer {token}"},
                                    params=params)
        if response.status_code in (401, 403):
            raise CoverageGap(
                f"delegate {SECURITY_SCOPE} to read tokens and app passwords (HTTP {response.status_code})"
            )
        if response.status_code in (402, 412):
            raise CoverageGap(
                f"Workspace plan does not support reading OAuth tokens (HTTP {response.status_code})"
            )
        return response

    def list_user_tokens(self, email: str) -> tuple[list[dict[str, Any]], str]:
        """Active third-party OAuth token grants of a user (tokens.list, read-only)."""
        response = self._security_get(f"/users/{quote(email, safe='@')}/tokens")
        response.raise_for_status()
        body = response.json()
        return body.get("items") or [], raw_json(body)

    def list_dwd_grants(self) -> tuple[list[dict[str, Any]], str]:
        """Active Domain-Wide Delegation / token-audit grants from Admin Reports (read-only)."""
        if self._reports_token is None:
            raise CoverageGap(f"delegate {REPORTS_SCOPE} to read Domain-Wide Delegation grants")
        try:
            token = self._reports_token()
        except httpx.HTTPStatusError as exc:
            raise CoverageGap(
                f"delegate {REPORTS_SCOPE} to read Domain-Wide Delegation grants "
                f"(token request HTTP {exc.response.status_code})"
            ) from None
        response = self._client.get(
            self.REPORTS_OAUTH_EVENTS_URL,
            headers={"Authorization": f"Bearer {token}"},
            params={"maxResults": 200},
        )
        if response.status_code in (401, 403):
            raise CoverageGap(
                f"delegate {REPORTS_SCOPE} to read Domain-Wide Delegation grants (HTTP {response.status_code})"
            )
        if response.status_code in (402, 412):
            raise CoverageGap(
                f"Workspace plan does not support reading Domain-Wide Delegation grants (HTTP {response.status_code})"
            )
        response.raise_for_status()
        body = response.json()
        active: dict[tuple[str, str], dict[str, Any]] = {}
        for item in body.get("items") or []:
            actor = email_key((item.get("actor") or {}).get("email") or "")
            for event in item.get("events") or []:
                name = str(event.get("name") or "").lower()
                params = {
                    p.get("name"): p.get("value") or p.get("multiValue") or p.get("boolValue")
                    for p in (event.get("parameters") or [])
                    if p.get("name")
                }
                client_id = str(params.get("client_id") or "")
                if not client_id:
                    continue
                key = (client_id, actor)
                if name == "revoke":
                    active.pop(key, None)
                elif name == "authorize":
                    scopes_raw = params.get("scope") or []
                    scopes = list(scopes_raw) if isinstance(scopes_raw, list) else [str(scopes_raw)]
                    active[key] = {
                        "clientId": client_id,
                        "displayText": str(params.get("app_name") or client_id),
                        "owner": actor,
                        "scopes": scopes,
                        "isDomainWide": bool(params.get("is_domain_wide", True)),
                    }
        return list(active.values()), raw_json(body)

    def _oauth_and_dwd_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """Verify IAM state on active OAuth token grants and DWD grants (never Marketplace policy)."""
        issues: list[ConfigIssue] = []
        active_idp = context.active_emails
        users_by_email: dict[str, dict[str, Any]] = {}
        if self._security_token is not None:
            try:
                users = self.list_users()
            except httpx.HTTPError as exc:
                self._config_unread.append(ConfigUnread(
                    "OAuth token grants",
                    f"GET /users failed ({type(exc).__name__})",
                    ("oauth_token_leaver", "oauth_high_privilege_grant", "unapproved_wide_oauth_grant"),
                ))
                users = []
            for user in users:
                email = email_key(user.get("primaryEmail"))
                if not email:
                    continue
                users_by_email[email] = user
                is_suspended = bool(user.get("suspended") or user.get("archived"))
                is_departed = bool(active_idp) and email not in active_idp
                try:
                    tokens, raw = self.list_user_tokens(email)
                except CoverageGap as exc:
                    self._config_unread.append(ConfigUnread(
                        "OAuth token grants", str(exc),
                        ("oauth_token_leaver", "oauth_high_privilege_grant", "unapproved_wide_oauth_grant"),
                    ))
                    break
                except httpx.HTTPError as exc:
                    self._config_unread.append(ConfigUnread(
                        "OAuth token grants",
                        f"GET /users/{email}/tokens failed ({type(exc).__name__})",
                        ("oauth_token_leaver", "oauth_high_privilege_grant", "unapproved_wide_oauth_grant"),
                    ))
                    continue
                if not tokens:
                    continue
                if is_suspended or is_departed:
                    names = ", ".join(t.get("displayText") or t.get("clientId") or "unknown" for t in tokens)
                    state_label = "archived" if user.get("archived") else "suspended" if user.get("suspended") else "departed"
                    issues.append(google_issue(
                        "oauth_token_leaver", email,
                        f"{len(tokens)} active OAuth {'grant' if len(tokens) == 1 else 'grants'} ({names}) on {state_label} account",
                        "high",
                        raw=raw,
                    ))
                for tok in tokens:
                    priv_scopes = _high_privilege_scopes(list(tok.get("scopes") or []))
                    if priv_scopes and (is_suspended or is_departed):
                        label = tok.get("displayText") or tok.get("clientId") or "unknown"
                        short_scopes = ", ".join(s.rsplit("/", 1)[-1] or s for s in priv_scopes[:3])
                        issues.append(google_issue(
                            "oauth_high_privilege_grant", f"{label} ({email})",
                            f"account is {state_label if (is_suspended or is_departed) else 'unmanaged'} · scopes: {short_scopes}",
                            "high",
                            raw=raw,
                        ))
                    elif not is_suspended and not is_departed:
                        client_id = str(tok.get("clientId") or "").strip()
                        if client_id.lower() in self._oauth_allowlist:
                            continue
                        wide = _wide_oauth_scopes(list(tok.get("scopes") or []))
                        if wide:
                            label = tok.get("displayText") or client_id or "unknown"
                            short_scopes = ", ".join(s.rsplit("/", 1)[-1] or s for s in wide[:3])
                            issues.append(google_issue(
                                "unapproved_wide_oauth_grant", f"{label} ({email})",
                                f"active user holds unapproved wide OAuth grant · client {client_id or 'unknown'} · scopes: {short_scopes}",
                                "high",
                                raw=raw_json({"user": email, "token": tok, "tokens_response": raw}),
                            ))
        if self._reports_token is not None:
            try:
                dwd_grants, dwd_raw = self.list_dwd_grants()
            except CoverageGap as exc:
                self._config_unread.append(ConfigUnread(
                    "Domain-Wide Delegation grants", str(exc),
                    ("oauth_high_privilege_grant",),
                ))
            except httpx.HTTPError as exc:
                self._config_unread.append(ConfigUnread(
                    "Domain-Wide Delegation grants",
                    f"GET {self.REPORTS_OAUTH_EVENTS_URL} failed ({type(exc).__name__})",
                    ("oauth_high_privilege_grant",),
                ))
            else:
                for grant in dwd_grants:
                    priv_scopes = _high_privilege_scopes(list(grant.get("scopes") or []))
                    if not priv_scopes:
                        continue
                    owner = email_key(grant.get("owner") or "")
                    owner_rec = users_by_email.get(owner, {})
                    owner_inactive = (
                        not owner
                        or bool(owner_rec.get("suspended") or owner_rec.get("archived"))
                        or (bool(active_idp) and owner not in active_idp)
                    )
                    if owner_inactive:
                        label = f"{grant.get('displayText') or grant.get('clientId')} ({grant.get('clientId')})"
                        short_scopes = ", ".join(s.rsplit("/", 1)[-1] or s for s in priv_scopes[:3])
                        owner_note = f"authorizing owner {owner} is not active" if owner else "authorizing owner is unknown"
                        issues.append(google_issue(
                            "oauth_high_privilege_grant", label,
                            f"{owner_note} · scopes: {short_scopes}",
                            "high",
                            raw=dwd_raw,
                        ))
        return issues

    def user_residual(self, email: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
        """Third-party OAuth tokens and app passwords of a user, read-only.

        Proof, not inference: both lists come from the user's current state,
        never from the audit log. Raises CoverageGap when the scope is not
        delegated.
        """
        bodies: dict[str, dict[str, Any]] = {}
        for kind in ("tokens", "asps"):
            response = self._security_get(f"/users/{quote(email, safe='@')}/{kind}")
            response.raise_for_status()
            bodies[kind] = response.json()
        return bodies["tokens"].get("items") or [], bodies["asps"].get("items") or [], raw_json(bodies)

    def privilege_unread(self) -> str | None:
        """#56: why the last read of Workspace admin role assignments failed; None when it worked."""
        return self._privilege_unread

    def _role_pages(self, token: str, path: str, label: str) -> list[dict[str, Any]] | None:
        items: list[dict[str, Any]] = []
        params: dict[str, Any] = {"maxResults": 200}
        for _ in range(100):
            response = self._client.get(
                f"{self.BASE}{path}",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code in (401, 403, 404):
                detail = response.text.strip()[:200]
                self._privilege_unread = (
                    f"GET {path} returned HTTP {response.status_code}"
                    + (f": {detail}" if detail else f" (grant {ROLE_SCOPE})")
                )
                return None
            response.raise_for_status()
            body = response.json()
            items.extend(body.get("items") or [])
            next_token = body.get("nextPageToken")
            if not next_token:
                break
            params["pageToken"] = next_token
        else:
            raise ConnectorError(f"Workspace {label} exceeded 100 pages")
        return items

    def role_assign_attribution(
        self, email: str, group: str | None = None, events: list[ChangeEvent] | None = None,
    ) -> str | None:
        """#56: who assigned an admin role to `email` (or `group`), from ASSIGN_ROLE events."""
        target_email = email_key(email)
        if not target_email:
            return None
        if events is None:
            if self._reports_token is None and not self._uses_logging():
                return None
            if self._recent_changes is None:
                now = datetime.now(UTC).replace(tzinfo=None)
                try:
                    self._recent_changes = self.changes(now - timedelta(days=180), now)
                except (httpx.HTTPError, ConnectorError):
                    self._recent_changes = []
            events = self._recent_changes
        group_key = self._group_key(group) if group else ""
        matched = [
            ev for ev in events
            if ev.action == "ASSIGN_ROLE"
            and (
                target_email in {email_key(p) for p in ev.people}
                or (group_key and group_key in {self._group_key(g) for g in ev.groups})
            )
        ]
        if not matched:
            return None
        latest = max(matched, key=lambda ev: ev.occurred_at)
        actor = email_key(latest.actor)
        return f"{actor} on {latest.occurred_at:%Y-%m-%d}" if actor else None

    def user_create_attribution(
        self, email: str, events: list[ChangeEvent] | None = None,
    ) -> tuple[str, str, datetime | None, str | None]:
        """#54: classify who created `email` from CREATE_USER admin events.

        Returns (kind, detail, occurred_at, raw) where kind is 'okta' | 'person' | 'missing' | 'unreadable'.
        Retention: 180 days (Reports API) or 400 days (Cloud Logging).
        """
        target_email = email_key(email)
        if not target_email:
            return ("missing", "Created by unknown (no email)", None, None)
        if events is None:
            if self._reports_token is None and not self._uses_logging():
                return ("unreadable", "audit log not configured", None, None)
            if self._recent_changes is None:
                now = datetime.now(UTC).replace(tzinfo=None)
                days = 400 if self._uses_logging() else 180
                try:
                    self._recent_changes = self.changes(now - timedelta(days=days), now)
                except (httpx.HTTPError, ConnectorError):
                    return ("unreadable", "audit log not readable", None, None)
            events = self._recent_changes
        matched = [
            ev for ev in events
            if ev.action == "CREATE_USER" and target_email in {email_key(p) for p in ev.people}
        ]
        if not matched:
            return ("missing", "Created by unknown (outside retention window)", None, None)
        latest = max(matched, key=lambda ev: ev.occurred_at)
        actor = email_key(latest.actor)
        when = latest.occurred_at
        if self._okta_api_admin and actor == self._okta_api_admin:
            return ("okta", f"Created by Okta · {when:%Y-%m-%d %H:%M}Z", when, latest.raw)
        return ("person", f"Created by {actor or 'unknown actor'} · {when:%Y-%m-%d %H:%M}Z", when, latest.raw)

    def admin_assignments(self, users: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
        """#56: read built-in and custom admin role assignments with direct vs group path."""
        self._privilege_unread = None
        roles_by_id: dict[str, str] = {}
        assignments: list[dict[str, Any]] | None = None
        if self._role_token is not None:
            try:
                token = self._role_token()
            except httpx.HTTPStatusError as exc:
                self._privilege_unread = (
                    f"rolemanagement token failed (HTTP {exc.response.status_code}); grant {ROLE_SCOPE}"
                )
            else:
                customer = next((str(u.get("customerId")) for u in users if u.get("customerId")), "my_customer")
                roles = self._role_pages(token, f"/customer/{quote(customer, safe='')}/roles", "roles.list")
                if roles is not None:
                    for role in roles:
                        rid = str(role.get("roleId") or "")
                        if not rid:
                            continue
                        name = (
                            "Super Admin"
                            if role.get("isSuperAdminRole") or role.get("roleName") == "_SEED_ADMIN_ROLE"
                            else str(role.get("roleName") or rid)
                        )
                        roles_by_id[rid] = name
                    assignments = self._role_pages(
                        token, f"/customer/{quote(customer, safe='')}/roleassignments", "roleAssignments.list",
                    )

        user_id_to_email = {
            str(u.get("id")): email_key(u.get("primaryEmail"))
            for u in users if u.get("id") and u.get("primaryEmail")
        }
        # Map email -> list of (role_name, group_email_or_none)
        by_user: dict[str, list[tuple[str, str | None]]] = {}
        saw_group_assignment = False
        if assignments is not None:
            groups_by_id: dict[str, str] | None = None
            expanded_groups: dict[str, set[str]] = {}
            for item in assignments:
                rid = str(item.get("roleId") or "")
                role_name = roles_by_id.get(rid, rid or "Admin")
                assignee_type = str(item.get("assigneeType") or "user").lower()
                assigned_to = str(item.get("assignedTo") or "")
                if not assigned_to:
                    continue
                if assignee_type == "group":
                    saw_group_assignment = True
                    if groups_by_id is None:
                        try:
                            groups_by_id = {
                                str(g.get("id")): str(g.get("email") or "")
                                for g in self.list_groups() if g.get("id") and g.get("email")
                            }
                        except (httpx.HTTPError, ConnectorError):
                            groups_by_id = {}
                    group_email = groups_by_id.get(assigned_to, assigned_to)
                    if group_email not in expanded_groups:
                        try:
                            expanded_groups[group_email] = self.expand_members(group_email) if "@" in group_email else set()
                        except (httpx.HTTPError, ConnectorError):
                            expanded_groups[group_email] = set()
                    for member_email in expanded_groups[group_email]:
                        by_user.setdefault(member_email, []).append((role_name, group_email))
                else:
                    email = user_id_to_email.get(assigned_to, "")
                    if email:
                        by_user.setdefault(email, []).append((role_name, None))

        # Preserve Directory user flags as fallback when rolemanagement was not read or omitted a user.
        for user in users:
            email = email_key(user.get("primaryEmail"))
            if not email or email in by_user:
                continue
            if user.get("isAdmin"):
                by_user[email] = [("super admin" if assignments is None else "Super Admin", None)]
            elif user.get("isDelegatedAdmin"):
                by_user[email] = [("delegated admin" if assignments is None else "Delegated Admin", None)]

        out: dict[str, dict[str, str]] = {}
        group_supported = self._group_admin_roles_supported or saw_group_assignment
        for email, entries in by_user.items():
            role_names = sorted({r for r, _g in entries})
            privilege = ", ".join(role_names)[:80]
            if assignments is None:
                out[email] = {"privilege": privilege}
                continue
            direct_roles = [r for r, g in entries if g is None]
            groups = sorted({g for _r, g in entries if g is not None})
            if direct_roles:
                path = (
                    "Given directly"
                    if group_supported
                    else "Given directly (group-based assignment not supported on this edition)"
                )
                first_group = None
            else:
                path = f"Given through group {', '.join(groups)}"
                first_group = groups[0] if groups else None
            assigned_by = self.role_assign_attribution(email, group=first_group) or ""
            out[email] = {
                "privilege": privilege,
                "path": path,
                "assigned_by": assigned_by,
                "direct": "yes" if (direct_roles and group_supported) else "no",
                "edition_unsupported": "yes" if (direct_roles and not group_supported) else "no",
            }
        return out

