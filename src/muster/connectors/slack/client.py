from __future__ import annotations

import time
from typing import Any
from urllib.parse import quote

import httpx

from ...textkeys import email_key, name_key
from ..base import ConnectorError, raw_http
from ..http import object_list, vendor_client
from ..plugin import TestReadContext, TestReadResult
from ..probe import CoverageGap, run_check, skipped

CACHE_SECONDS = 60.0

# What would unlock a plan-gated step. Reported as coverage gaps, never findings.
PLAN_SCIM = "Slack Business+ or Enterprise Grid, with an opt-in SCIM token"
PLAN_USERGROUPS = "Slack paid plan (Pro or above) for user groups"

MAX_PAGES = 500


def _people(user: dict[str, Any]) -> bool:
    return not user.get("is_bot") and not user.get("is_app_user") and user.get("id") != "USLACKBOT"


class SlackCoverageGap(ConnectorError):
    """A Slack surface is unavailable for this plan or token.

    This is a coverage fact, not a failed pass: the caller turns it into an
    ``unverifiable`` stage instead of aborting the reconcile.
    """


class SlackConnector:
    """Slack reads in three tiers, cheapest first.

    Seat (any plan): Web API ``users.list`` with ``users:read`` and
    ``users:read.email``. Answers "does this person have an active Slack seat?"

    User group (paid plans, bot token): ``usergroups.list`` with
    ``usergroups:read``. Answers "is this person in workspace user group X?"
    This is a Slack object; it does not prove IdP provisioning.

    IdP group (Business+/Grid, optional): SCIM ``Groups`` membership. IdP groups
    are a different object from user groups and are only visible through SCIM.
    SCIM tokens are exclusive on many tenants, so this is never required and
    never taken implicitly.
    """

    API = "https://slack.com/api"
    SCIM = "https://api.slack.com/scim/v2"

    def __init__(
        self,
        token: str,
        scim_token: str = "",
        client: httpx.Client | None = None,
        admin_token: str = "",
    ) -> None:
        self._token = token
        self._scim_token = scim_token
        # S8: optional user token of a workspace admin (scope `admin`), only for
        # team.integrationLogs. Never required; never taken implicitly.
        self._admin_token = admin_token
        self._client = client or vendor_client("slack", timeout=20)
        self._users: list[dict[str, Any]] | None = None
        self._users_at = 0.0
        self._usergroups: list[dict[str, Any]] | None = None
        self._usergroups_at = 0.0
        self._scim_ok: bool | None = None
        self._scim_at = 0.0
        # Exact SCIM response behind the last group read, per group.
        self._scim_raw: dict[str, str] = {}
        # Cache for SCIM user id -> email lookups (with CACHE_SECONDS TTL).
        self._scim_user_emails: dict[str, tuple[float, str]] = {}

    # -- S8: apps that a person who left added (team.integrationLogs) -----------

    LOG_PAGES = 10

    def integration_logs(self) -> list[dict[str, Any]] | None:
        """The app and integration log, oldest first; None without an admin token."""
        if not self._admin_token:
            return None
        logs: list[dict[str, Any]] = []
        for page in range(1, self.LOG_PAGES + 1):
            response = self._client.get(f"{self.API}/team.integrationLogs",
                                        headers={"Authorization": f"Bearer {self._admin_token}"},
                                        params={"count": 100, "page": page})
            body = response.json()
            if not body.get("ok"):
                raise ConnectorError(f"Slack API error on team.integrationLogs: {body.get('error', 'unknown_error')}")
            logs.extend(body.get("logs") or [])
            paging = body.get("paging") or {}
            if page >= int(paging.get("pages") or 1):
                break
        return sorted(logs, key=lambda e: float(e.get("date") or 0))

    # -- Web API ---------------------------------------------------------

    def _web(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self._client.get(
            f"{self.API}/{method}",
            headers={"Authorization": f"Bearer {self._token}"},
            params=params,
        )
        try:
            body = response.json()
        except ValueError:
            response.raise_for_status()
            raise ConnectorError(f"Slack returned a non-JSON body for {method}") from None

        if not isinstance(body, dict):
            raise ConnectorError(f"Slack returned a JSON body that is not an object for {method}")
        if body.get("ok"):
            return body

        error = body.get("error", "unknown_error")
        if error in {"invalid_auth", "not_authed", "token_revoked", "account_inactive"}:
            raise ConnectorError(f"Slack rejected the bot token: {error}")
        if error == "missing_scope":
            raise ConnectorError(
                "Slack token is missing scope "
                f"'{body.get('needed', 'unknown')}'; add it to the app and reinstall"
            )
        if error == "ratelimited":
            raise ConnectorError("Slack rate limit hit; the next pass will retry")
        raise ConnectorError(f"Slack API error on {method}: {error}")

    MAX_PAGES = MAX_PAGES

    def users(self) -> list[dict[str, Any]]:
        """Workspace members, refreshed at most once a minute.

        The scheduler keeps one world for the process lifetime, so an
        indefinite cache would freeze the member list.
        """
        if self._users is not None and time.monotonic() - self._users_at < CACHE_SECONDS:
            return self._users

        from . import MAX_PAGES as pkg_max_pages

        max_pages = pkg_max_pages if self.MAX_PAGES == MAX_PAGES else self.MAX_PAGES
        members: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(max_pages):
            params: dict[str, str | int] = {"limit": 200}
            if cursor:
                params["cursor"] = cursor
            body = self._web("users.list", params)
            members.extend(body.get("members", []))
            cursor = (body.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        else:
            raise ConnectorError(f"Slack users.list exceeded {max_pages} pages")

        self._users = members
        self._users_at = time.monotonic()
        return members

    def find_users(self, email: str) -> list[dict[str, Any]]:
        """All matching human Slack accounts for an email (bots and app users excluded)."""
        target = email_key(email)
        if not target:
            return []
        return [
            user for user in self.users()
            if _people(user) and email_key((user.get("profile") or {}).get("email")) == target
        ]

    def find_user(self, email: str) -> dict[str, Any] | None:
        matches = self.find_users(email)
        return next((u for u in matches if not u.get("deleted")), matches[0] if matches else None)

    # -- User groups (paid plans, bot token) -----------------------------

    def user_groups(self) -> list[dict[str, Any]]:
        """Workspace user groups, refreshed at most once a minute.

        User groups exist on paid plans (Pro and above), not on Free. They are
        not IdP groups: on Enterprise Grid, groups synced from the IdP are only
        visible through SCIM.
        """
        if self._usergroups is not None and time.monotonic() - self._usergroups_at < CACHE_SECONDS:
            return self._usergroups

        try:
            body = self._web(
                "usergroups.list",
                {"include_users": True, "include_disabled": True},
            )
        except ConnectorError as exc:
            text = str(exc)
            # A missing scope or an unsupported plan is a coverage fact, not a
            # failed pass. Auth failures and rate limits still surface.
            if "rejected the bot token" in text or "rate limit" in text:
                raise
            raise SlackCoverageGap(text) from exc

        groups = object_list(body.get("usergroups", []), "Slack usergroups")
        for group in groups:
            if "users" not in group:
                group["users"] = self._usergroup_user_ids(group["id"])
        self._usergroups = groups
        self._usergroups_at = time.monotonic()
        return groups

    def _usergroup_user_ids(self, group_id: str) -> list[str]:
        body = self._web("usergroups.users.list", {"usergroup": group_id})
        return list(body.get("users", []))

    def find_user_group(self, name: str) -> dict[str, Any] | None:
        wanted = name_key(name.lstrip("@"))
        if not wanted:
            return None
        for group in self.user_groups():
            if group.get("auto_type"):
                # Built-in @admin / @owner groups are not customer groups.
                continue
            handle = name_key((group.get("handle") or "").lstrip("@"))
            label = name_key(group.get("name") or "")
            if wanted in {handle, label}:
                return group
        return None

    def user_group_members(self, name: str) -> set[str] | None:
        """Member emails, or None when no such user group exists."""
        group = self.find_user_group(name)
        if group is None:
            return None
        emails_by_id = {
            user.get("id"): email_key((user.get("profile") or {}).get("email"))
            for user in self.users()
        }
        members: set[str] = set()
        for user_id in group.get("users") or []:
            email = emails_by_id.get(user_id)
            if email:
                members.add(email)
        return members

    # -- SCIM (optional) -------------------------------------------------

    def scim_available(self) -> bool:
        if not self._scim_token:
            return False
        if self._scim_ok is not None and time.monotonic() - self._scim_at < CACHE_SECONDS:
            return self._scim_ok

        response = self._client.get(
            f"{self.SCIM}/Users",
            headers={"Authorization": f"Bearer {self._scim_token}", "Accept": "application/json"},
            params={"count": 1},
        )
        # 402/403 means the plan or the token cannot use SCIM; that is a
        # coverage fact, not a crash.
        self._scim_ok = response.status_code < 400
        self._scim_at = time.monotonic()
        return self._scim_ok

    # -- self test -------------------------------------------------------

    REQUIRED_SCOPES = ("users:read", "users:read.email")
    OPTIONAL_SCOPES = ("usergroups:read",)

    def test_read(self, context: TestReadContext) -> TestReadResult:
        granted: dict[str, tuple[str, ...]] = {}

        def auth() -> str:
            response = self._client.get(
                f"{self.API}/auth.test",
                headers={"Authorization": f"Bearer {self._token}"},
            )
            response.raise_for_status()
            header = response.headers.get("x-oauth-scopes")
            if header is not None:
                granted["scopes"] = tuple(s.strip() for s in header.split(",") if s.strip())
            body = response.json()
            if not body.get("ok"):
                raise ConnectorError(f"Slack rejected the bot token: {body.get('error', 'unknown')}")
            return f"bot token valid for workspace '{body.get('team', 'unknown')}'"

        def seat() -> str:
            self._web("users.list", {"limit": 1})
            return "users.list readable (1 row requested)"

        def usergroups() -> str:
            try:
                body = self._web("usergroups.list", {"include_users": False})
            except ConnectorError as exc:
                text = str(exc)
                if "rejected the bot token" in text or "rate limit" in text:
                    raise
                raise CoverageGap(
                    "user groups unavailable: paid plan and usergroups:read needed "
                    f"({text})"
                ) from exc
            return f"{len(body.get('usergroups', []))} user groups visible"

        def scim() -> str:
            response = self._client.get(
                f"{self.SCIM}/Users",
                headers={"Authorization": f"Bearer {self._scim_token}", "Accept": "application/json"},
                params={"count": 1},
            )
            if response.status_code in (402, 403):
                raise CoverageGap("SCIM not available for this plan or token (Business+/Grid only)")
            response.raise_for_status()
            return "SCIM readable"

        checks = [run_check("Verify bot token", "credential", auth)]
        if checks[0].state == "ok":
            checks.append(run_check("Read members", "seat", seat))
            checks.append(run_check("Read user groups", "usergroup", usergroups))
        checks.append(
            run_check("Read SCIM", "scim", scim)
            if self._scim_token
            else skipped("Read SCIM", "scim", "optional; MUSTER_SLACK_SCIM_TOKEN not set")
        )

        def app_log() -> str:
            response = self._client.get(f"{self.API}/team.integrationLogs",
                                        headers={"Authorization": f"Bearer {self._admin_token}"},
                                        params={"count": 1})
            body = response.json()
            if not body.get("ok"):
                raise ConnectorError(f"team.integrationLogs: {body.get('error', 'unknown_error')}")
            return "app install log readable (1 entry requested)"

        checks.append(
            run_check("Read the app install log", "app_log", app_log)
            if self._admin_token
            else skipped("Read the app install log", "app_log", "optional; admin user token not set")
        )
        scopes = granted.get("scopes")
        missing = tuple(s for s in self.REQUIRED_SCOPES + self.OPTIONAL_SCOPES
                        if scopes is not None and s not in scopes)
        return TestReadResult(checks=tuple(checks), granted_scopes=scopes, missing_scopes=missing)

    def scim_raw(self, group: str) -> str | None:
        return self._scim_raw.get(group)

    def _resolve_scim_user_email(self, user_id: str, headers: dict[str, str],
                                 web_emails: dict[str, str] | None) -> str:
        """Resolve a Slack SCIM user ID (e.g. U01234567) to a normalized email."""
        if web_emails and user_id in web_emails:
            return web_emails[user_id]
        now = time.monotonic()
        cached = self._scim_user_emails.get(user_id)
        if cached is not None and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        email = ""
        try:
            resp = self._client.get(f"{self.SCIM}/Users/{quote(user_id, safe='')}", headers=headers)
            if resp.status_code < 400:
                body = resp.json()
                if isinstance(body, dict):
                    raw_emails = body.get("emails") or []
                    if isinstance(raw_emails, list):
                        primary = next(
                            (e.get("value") for e in raw_emails if isinstance(e, dict) and e.get("primary") and e.get("value")),
                            None,
                        )
                        first = next(
                            (e.get("value") for e in raw_emails if isinstance(e, dict) and e.get("value")),
                            None,
                        )
                        email = email_key(primary or first or "")
                    if not email and isinstance(body.get("userName"), str) and "@" in body["userName"]:
                        email = email_key(body["userName"])
        except (httpx.HTTPError, ValueError):
            pass
        self._scim_user_emails[user_id] = (now, email)
        return email

    def group_members(self, group: str) -> set[str]:
        headers = {"Authorization": f"Bearer {self._scim_token}", "Accept": "application/json"}
        escaped = group.replace("\\", "\\\\").replace('"', '\\"')
        response = self._client.get(
            f"{self.SCIM}/Groups",
            headers=headers,
            params={"filter": f'displayName eq "{escaped}"', "count": 20},
        )
        if response.status_code >= 400:
            self._scim_raw[group] = raw_http(response)
        response.raise_for_status()
        resources = response.json().get("Resources", [])
        wanted = name_key(group)
        match = next((r for r in resources if r.get("displayName") == group), None) or next(
            (r for r in resources if name_key(r.get("displayName") or "") == wanted),
            None,
        )
        if match is None and len(resources) == 1 and not resources[0].get("displayName"):
            match = resources[0]
        if match is None:
            self._scim_raw[group] = raw_http(response)
            return set()

        detail = self._client.get(f"{self.SCIM}/Groups/{quote(str(match['id']), safe='')}", headers=headers)
        self._scim_raw[group] = raw_http(detail)
        detail.raise_for_status()
        members = detail.json().get("members", [])
        web_emails: dict[str, str] | None = None
        emails: set[str] = set()
        for member in members:
            if not isinstance(member, dict):
                continue
            value = str(member.get("value") or "").strip()
            display = str(member.get("display") or "").strip()
            if "@" in value:
                emails.add(email_key(value))
            elif "@" in display:
                emails.add(email_key(display))
            elif value:
                if web_emails is None:
                    web_emails = {}
                    if self._token:
                        try:
                            web_emails = {
                                str(u.get("id")): email_key((u.get("profile") or {}).get("email"))
                                for u in self.users()
                                if u.get("id") and (u.get("profile") or {}).get("email")
                            }
                        except (ConnectorError, httpx.HTTPError):
                            web_emails = {}
                resolved = self._resolve_scim_user_email(value, headers, web_emails)
                if resolved:
                    emails.add(resolved)
        return emails
