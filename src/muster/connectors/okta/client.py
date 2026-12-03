from __future__ import annotations

import re
import time
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from ...spec import GrantTarget
from ...textkeys import email_key, name_key
from ...timeutil import parse_instant
from ..base import ConnectorError, Person, PushMapping, Usage, raw_http, raw_json
from ..http import vendor_client
from ..okta_hr import (
    DEFAULT_TERMINATION_ATTRIBUTE,
    IMPORT_LOG_FILTER,
    IMPORT_WINDOW,
    import_issues,
    lifecycle_timing_issues,
    termination_issues,
)
from ..plugin import (
    AppAssignment,
    AppAssignments,
    ChangeEvent,
    ConfigAuditContext,
    ConfigIssue,
    ConfigUnread,
    TestReadContext,
    TestReadResult,
)
from ..probe import run_check, skipped
from .config_checks import (
    APP_CODES,
    GROUP_TRAP_CODES,
    IMPORT_CODES,
    MAPPING_CODES,
    OKTA_SCOPES,
    READ_ERRORS,
    RULE_CODES,
    TYPE_CODES,
    _evaluate_okta_rego,
    _okta_refusal,
    _read_failure,
    app_group_priority_conflict_issues,
    baseline_group_app_mastered_issues,
    exclusion_issues,
    log,
    okta_issue,
    push_and_assign_conflict_issues,
    rule_exclusions,
)
from .events import _okta_event, _person, _push_state


def _pem(text: str) -> str:
    """A PEM key pasted into a one-line field loses its line breaks: put them back (A5)."""
    import re as _re

    text = (text or "").strip().replace("\\n", "\n")
    if "\n" in text:
        return text
    match = _re.fullmatch(r"(-----BEGIN [A-Z ]+-----)\s*(.*?)\s*(-----END [A-Z ]+-----)", text)
    if not match:
        return text
    body = _re.sub(r"\s+", "", match.group(2))
    return "\n".join([match.group(1), *(body[i:i + 64] for i in range(0, len(body), 64)), match.group(3)]) + "\n"


class OktaServiceApp:
    """A5: OAuth 2.0 client credentials with a private key JWT, cached until just before expiry.

    Okta accepts only a key (not a client secret) for its own API scopes.
    """

    def __init__(self, org_url: str, client_id: str, private_key: str, key_id: str = "",
                 client: httpx.Client | None = None, scopes: tuple[str, ...] = OKTA_SCOPES) -> None:
        self._url = org_url.rstrip("/") + "/oauth2/v1/token"
        self._client_id = client_id
        self._key = _pem(private_key)
        self._kid = key_id
        self._scopes = " ".join(scopes)
        self._client = client or vendor_client("okta-oauth", timeout=15, methods=frozenset({"GET", "POST"}))
        self._token: str | None = None
        self._expires_at = 0.0

    def __call__(self) -> str:
        import time
        import uuid

        import jwt

        if self._token and time.monotonic() < self._expires_at - 60:  # #40: a clock change cannot extend it
            return self._token
        now = int(time.time())
        assertion = jwt.encode(
            {"iss": self._client_id, "sub": self._client_id, "aud": self._url, "iat": now, "exp": now + 300,
             "jti": uuid.uuid4().hex},
            self._key, algorithm="RS256", headers={"kid": self._kid} if self._kid else None)
        response = self._client.post(self._url, data={
            "grant_type": "client_credentials", "scope": self._scopes,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": assertion,
        }, headers={"Accept": "application/json"})
        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = {}
            error = str(body.get("error") or response.status_code)
            text = str(body.get("error_description") or "")[:200]
            hint = " (turn off \"Require DPoP\" on the app)" if "dpop" in (error + text).lower() else ""
            raise ConnectorError(f"Okta refused the service app token: {error} {text}{hint}".strip())
        payload = response.json()
        self._token = str(payload["access_token"])
        self._expires_at = time.monotonic() + int(payload.get("expires_in", 3600))
        return self._token


def _group_name(group: dict[str, Any]) -> str:
    """An Okta group's name; its id when the profile has no name (Okta always returns an id)."""
    return str((group.get("profile") or {}).get("name") or group["id"])


class OktaConnector:
    """Read-only Okta reads used by the chain: people, groups, push mappings, rules."""

    def __init__(
        self,
        org_url: str,
        token: str,
        push_app_id: str = "",
        push_apps: str = "",
        client: httpx.Client | None = None,
        leaver_watch_days: int = 30,
        termination_attribute: str = DEFAULT_TERMINATION_ATTRIBUTE,
        service_app: OktaServiceApp | None = None,
        dormant_credential_days: int = 90,
        max_credential_age_days: int = 180,
        inbound_idp_allowlist: str | Iterable[str] = (),
    ) -> None:
        self._service_app = service_app
        self._dormant_credential_days = dormant_credential_days
        self._max_credential_age_days = max_credential_age_days
        if isinstance(inbound_idp_allowlist, str):
            raw_idps = [p.strip() for p in inbound_idp_allowlist.replace(";", ",").split(",")]
        else:
            raw_idps = [str(p).strip() for p in inbound_idp_allowlist]
        self._inbound_idp_allowlist: frozenset[str] = frozenset(item.lower() for item in raw_idps if item)
        self._token = token
        self._termination_attribute = termination_attribute or DEFAULT_TERMINATION_ATTRIBUTE
        self._people: list[Person] | None = None
        self._people_at: float = 0.0
        self._rules_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._leaver_watch_days = leaver_watch_days
        self._base = org_url.rstrip("/")
        self._push_app_id = push_app_id
        # D6: "workspace=0oa1,slack=0oa2": the Okta app that pushes to each app.
        self._push_apps = {k.strip(): v.strip() for k, _, v in
                           (part.partition("=") for part in (push_apps or "").split(",")) if k.strip() and v.strip()}
        self._apps_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._push_log_apps_cache: tuple[float, dict[str, list[str]]] | None = None
        self._app_assignments_cache: dict[str, tuple[float, AppAssignments | None]] = {}
        self._sso_cache: dict[str, tuple[float, dict[str, tuple[datetime, str]] | None]] = {}
        self._client = client or vendor_client("okta", timeout=15)
        self._group_ids: dict[str, tuple[float, str | None]] = {}
        self._user_types: dict[str, str | None] = {}

    @property
    def _headers(self) -> dict[str, str]:
        """SSWS API token, or a Bearer token from the API service app (A5)."""
        if self._service_app is not None:
            return {"Authorization": f"Bearer {self._service_app()}", "Accept": "application/json"}
        return {"Authorization": f"SSWS {self._token}", "Accept": "application/json"}

    MAX_PAGES = 500

    def _same_origin_url(self, link: str | None) -> str | None:
        """A URL on this Okta org (HTTPS, matching scheme and netloc); raises ConnectorError otherwise."""
        from urllib.parse import urlsplit

        if not link:
            return None
        own, other = urlsplit(self._base), urlsplit(link)
        if other.scheme != "https" or (other.scheme, other.netloc) != (own.scheme, own.netloc):
            raise ConnectorError(f"Okta returned an off-origin or non-HTTPS link: {other.scheme}://{other.netloc}")
        return link

    def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return self._client.get(f"{self._base}{path}", headers=self._headers, params=params)

    def _get_all(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Follow Okta's Link header pagination."""
        url: str | None = f"{self._base}{path}"
        items: list[dict[str, Any]] = []
        for _ in range(self.MAX_PAGES):
            if not url:
                return items
            response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            items.extend(response.json())
            url = self._same_origin_url(response.links.get("next", {}).get("url"))
            params = None
        if url:
            raise ConnectorError(f"Okta pagination for {path} exceeded {self.MAX_PAGES} pages")
        return items

    def _iam_list(self, path: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Okta's /api/v1/iam/ lists: {"value": [...], "_links": {"next": {"href": ...}}}, not a bare list.

        Found 2026-11-23 against a live tenant (super admin token): the old
        code added the key "value" as an admin and then failed the whole read.
        """
        url: str | None = f"{self._base}{path}"
        items: list[dict[str, Any]] = []
        for _ in range(self.MAX_PAGES):
            if not url:
                return items
            response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            body = response.json()
            if isinstance(body, list):  # a bare list, with Link headers
                items.extend(i for i in body if isinstance(i, dict))
                url = self._same_origin_url(response.links.get("next", {}).get("url"))
            else:
                items.extend(i for i in (body or {}).get("value") or [] if isinstance(i, dict))
                next_href = (((body or {}).get("_links") or {}).get("next") or {}).get("href") or None
                url = self._same_origin_url(next_href)
            params = None
        if url:
            raise ConnectorError(f"Okta IAM pagination for {path} exceeded {self.MAX_PAGES} pages")
        return items

    ADMIN_ROLE_LOOKUPS = 50

    def _admin_roles(self) -> dict[str, str]:
        """S7: users with an Okta admin role, and the role (read-only).

        #46: a refused read returns {} but records why (``privilege_unread``),
        so the core reports "admin roles not read" instead of "no admins".
        """
        self._privilege_unread = None
        try:
            assignees = self._iam_list("/api/v1/iam/assignees/users", {"limit": 200})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403, 404):
                self._privilege_unread = _okta_refusal(exc.response, "/api/v1/iam/assignees/users")
                return {}
            raise
        out: dict[str, str] = {}
        for index, item in enumerate(assignees):
            uid = str(item.get("id") or "")
            if not uid:
                continue
            role = "admin"
            if index < self.ADMIN_ROLE_LOOKUPS:
                try:
                    response = self._get(f"/api/v1/users/{quote(uid, safe='')}/roles")
                    response.raise_for_status()
                    names = sorted({str(r.get("label") or r.get("type") or "").strip() for r in response.json()} - {""})
                    role = ", ".join(names)[:80] or role
                except httpx.HTTPError:
                    pass
            out[uid] = role
        return out

    def privilege_unread(self) -> str | None:
        """#46: why the last read of admin roles failed; None when it worked or did not run."""
        return getattr(self, "_privilege_unread", None)

    def people(self) -> list[Person]:
        """Active users, plus users that became inactive inside the leaver window.

        Leavers keep their profile attributes, so the core can tell which
        baselines they had; ``statusChanged`` is the leave time.
        """
        people: list[Person] = []
        since = (datetime.now(UTC) - timedelta(days=self._leaver_watch_days)).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z")
        queries = (
            'status eq "ACTIVE" or status eq "LOCKED_OUT" or status eq "RECOVERY" '
            'or status eq "PASSWORD_EXPIRED" or status eq "PROVISIONED" or status eq "STAGED"',
            f'(status eq "SUSPENDED" or status eq "DEPROVISIONED") and lastUpdated gt "{since}"',
        )
        seen: set[str] = set()
        admins = self._admin_roles()
        for query in queries:
            for user in self._get_all("/api/v1/users", {"limit": 200, "filter": query}):
                if user.get("id") in seen:
                    continue
                seen.add(user["id"])
                self._user_types[user["id"]] = (user.get("type") or {}).get("id")
                person = _person(user)
                if user["id"] in admins:
                    person = replace(person, privilege=admins[user["id"]])
                people.append(person)
        self._people = people
        self._people_at = time.monotonic()
        return people

    def _group_id(self, name: str) -> str | None:
        now = time.monotonic()
        cached = self._group_ids.get(name)
        if cached is not None and now - cached[0] < self.RULES_TTL:
            return cached[1]
        escaped = name.replace("\\", "\\\\").replace('"', '\\"')
        response = self._get("/api/v1/groups", {"search": f'profile.name eq "{escaped}"', "limit": 20})
        response.raise_for_status()
        groups = response.json()
        wanted = name_key(name)
        match = next((g for g in groups if _group_name(g) == name), None) or next(
            (g for g in groups if name_key(_group_name(g)) == wanted),
            None,
        )
        if match is None and len(groups) == 1 and not (groups[0].get("profile") or {}).get("name"):
            match = groups[0]
        gid = match["id"] if match else None
        self._group_ids[name] = (now, gid)
        return gid

    def idp_group(self, name: str) -> set[str]:
        group_id = self._group_id(name)
        if group_id is None:
            return set()
        return {u["id"] for u in self._get_all(f"/api/v1/groups/{quote(group_id, safe='')}/users", {"limit": 200})}

    def groups_of(self, person: Person) -> list[str]:
        """C2: the person's Okta groups (one paged read; the GCP plugin counts them)."""
        return [_group_name(g) for g in self._get_all(f"/api/v1/users/{quote(person.id, safe='')}/groups", {"limit": 200})]

    def person_groups(self) -> dict[str, list[str]]:
        """Okta groups by user id: each group and its users (read-only)."""
        out: dict[str, list[str]] = {}
        for group in self._get_all("/api/v1/groups", {"limit": 200}):
            name = _group_name(group)
            for user in self._get_all(f"/api/v1/groups/{quote(str(group['id']), safe='')}/users", {"limit": 200}):
                out.setdefault(user["id"], []).append(name)
        return out

    # Okta catalog app names that push to each Muster app.
    # M14: the GCP group path reads a Google group, so Okta's Google app pushes it.
    PUSH_APP_NAMES = {"workspace": ("google",), "gcp": ("google",), "slack": ("slack",)}

    def _active_apps(self) -> list[dict[str, Any]]:
        import time

        if self._apps_cache is not None and time.monotonic() - self._apps_cache[0] < self.RULES_TTL:
            return self._apps_cache[1]
        apps = self._get_all("/api/v1/apps", {"filter": 'status eq "ACTIVE"', "limit": 200})
        self._apps_cache = (time.monotonic(), apps)
        return apps

    def _discover_push_apps_from_logs(self) -> dict[str, list[str]]:
        """Discover Okta Group Push app IDs from System Log push events (bounded 30d lookback)."""
        if self._push_log_apps_cache is not None and time.monotonic() - self._push_log_apps_cache[0] < self.RULES_TTL:
            return self._push_log_apps_cache[1]
        since = (datetime.now(UTC) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        discovered: dict[str, list[str]] = {}
        try:
            response = self._get(
                "/api/v1/logs",
                {
                    "filter": 'eventType sw "application.provision.group_push"',
                    "since": since,
                    "limit": 100,
                },
            )
            if response.status_code in (401, 403, 404):
                self._push_log_apps_cache = (time.monotonic(), {})
                return {}
            response.raise_for_status()
            events = response.json()
            if not isinstance(events, list):
                events = []
        except (httpx.HTTPError, ValueError):
            self._push_log_apps_cache = (time.monotonic(), {})
            return {}

        for event in events:
            if not isinstance(event, dict):
                continue
            for target in event.get("target") or []:
                if not isinstance(target, dict) or target.get("type") != "AppInstance":
                    continue
                app_id = str(target.get("id") or "").strip()
                if not app_id:
                    continue
                haystack = f"{target.get('alternateId') or ''} {target.get('displayName') or ''}".lower()
                matched_tools: list[str] = []
                if "google" in haystack or "workspace" in haystack:
                    matched_tools.extend(["workspace", "gcp"])
                if "slack" in haystack:
                    matched_tools.append("slack")
                for tool, names in self.PUSH_APP_NAMES.items():
                    if tool in haystack or any(n in haystack for n in names):
                        matched_tools.append(tool)
                for tool in matched_tools:
                    bucket = discovered.setdefault(tool, [])
                    if app_id not in bucket:
                        bucket.append(app_id)

        self._push_log_apps_cache = (time.monotonic(), discovered)
        return discovered

    def _push_app_ids(self, app: str | None) -> list[str]:
        """The Okta apps that can push to `app`, best first (D6)."""
        if app and self._push_apps.get(app):
            return [self._push_apps[app]]
        names = self.PUSH_APP_NAMES.get(app or "", ())
        found_apps: list[dict[str, Any]] = []
        if app or names:
            try:
                app_l = (app or "").lower()
                for a in self._active_apps():
                    if not a.get("id"):
                        continue
                    aname = str(a.get("name") or "").lower()
                    alabel = str(a.get("label") or "").lower()
                    if (names and a.get("name") in names) or (app_l and (app_l in aname or app_l in alabel)):
                        found_apps.append(a)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (401, 403, 404):
                    raise
        found_apps.sort(key=lambda a: "GROUP_PUSH" not in (a.get("features") or []))
        found = [str(a["id"]) for a in found_apps]
        if app and not found:
            for app_id in self._discover_push_apps_from_logs().get(app, []):
                if app_id not in found:
                    found.append(app_id)
        if self._push_app_id and self._push_app_id not in found:
            found.append(self._push_app_id)
        return found

    def _discovered_push_apps(self) -> dict[str, str]:
        """Return explicit push apps, or auto-discovered {tool: app_id} when none configured."""
        if self._push_apps:
            return dict(self._push_apps)
        discovered: dict[str, str] = {}
        tools = sorted(set(self.PUSH_APP_NAMES) | set(self._discover_push_apps_from_logs()))
        for tool in tools:
            ids = self._push_app_ids(tool)
            if ids:
                discovered[tool] = ids[0]
        return discovered

    def app_assignments(self, app: str) -> AppAssignments | None:
        """#53: list Okta app-user assignments for `app` (e.g. 'workspace'), cached per TTL."""
        now = time.monotonic()
        cached = self._app_assignments_cache.get(app)
        if cached is not None and now - cached[0] < self.RULES_TTL:
            return cached[1]
        app_ids = self._push_app_ids(app)
        if not app_ids:
            self._app_assignments_cache[app] = (now, None)
            return None
        users: list[AppAssignment] = []
        for app_id in app_ids:
            try:
                records = self._get_all(f"/api/v1/apps/{quote(app_id, safe='')}/users", {"limit": 200})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403):
                    result = AppAssignments(
                        app=app,
                        proof_limit="missing_scope",
                        reason=f"GET /api/v1/apps/{app_id}/users: HTTP {exc.response.status_code}",
                    )
                    self._app_assignments_cache[app] = (now, result)
                    return result
                if exc.response.status_code == 404:
                    continue
                raise
            for u in records:
                creds = u.get("credentials") or {}
                prof = u.get("profile") or {}
                email = email_key(str(creds.get("userName") or prof.get("email") or ""))
                users.append(AppAssignment(
                    user_id=str(u.get("id") or ""),
                    email=email,
                    status=str(u.get("status") or "").upper(),
                    raw=raw_json(u),
                ))
        result = AppAssignments(app=app, users=tuple(users))
        self._app_assignments_cache[app] = (now, result)
        return result

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
        group_id = self._group_id(group)
        app_ids = self._push_app_ids(app)
        if not app_ids or group_id is None:
            return PushMapping("ok", "no group push mapping configured", "not applicable")

        last_response = None
        for app_id in app_ids:
            response = self._get(f"/api/v1/apps/{quote(app_id, safe='')}/group-push/mappings", {"sourceGroupId": group_id})
            if response.status_code in (400, 404):
                last_response = response
                continue  # this app does not push groups
            response.raise_for_status()
            last_response = response
            # Filter again: never take another group's mapping.
            mappings = [m for m in response.json() if m.get("sourceGroupId") in (None, group_id)]
            mappings = [m for m in mappings if m.get("sourceGroupId") == group_id] or (
                mappings if len(mappings) == 1 else [])
            if mappings:
                return _push_state(mappings[0], app_id)
        return PushMapping("ok", "no mapping for this group", "not applicable",
                           raw=raw_http(last_response) if last_response is not None else None)

    RULES_TTL = 60.0

    def _rules(self) -> list[dict[str, Any]]:
        """Every group rule, read once a minute at most (D7)."""
        import time

        cached = self._rules_cache
        if cached is not None and time.monotonic() - cached[0] < self.RULES_TTL:
            return cached[1]
        rules = self._get_all("/api/v1/groups/rules", {"limit": 200})
        self._rules_cache = (time.monotonic(), rules)
        return rules

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        """The state of the rule that fills `group` (D7); by the baseline id as the rule name otherwise.

        A group can have several rules: active when one of them is active.
        """
        if group:
            group_id = self._group_id(group)
            if group_id:
                rules = [r for r in self._rules()
                         if group_id in ((((r.get("actions") or {}).get("assignUserToGroups") or {})
                                          .get("groupIds")) or [])]
                if rules:
                    return "active" if any(r.get("status") == "ACTIVE" for r in rules) else "inactive"
        response = self._get("/api/v1/groups/rules", {"search": baseline_id, "limit": 50})
        response.raise_for_status()
        rules = [r for r in response.json() if r.get("name") == baseline_id]
        if not rules:
            return "missing"
        return "active" if rules[0].get("status") == "ACTIVE" else "inactive"

    # -- change log (System Log, read-only) --------------------------------

    # Event families that can change who is in a group or whether a push
    # delivers: group membership and profile, provisioning, user lifecycle.
    LOG_FILTER = (
        'eventType sw "group." or eventType sw "application.provision" '
        'or eventType sw "user.lifecycle" or eventType sw "app.user_management.grouppush"'
    )

    def changes(self, since: datetime, until: datetime) -> list[ChangeEvent]:
        params: dict[str, Any] | None = {
            "since": since.isoformat(timespec="seconds") + "Z",
            "until": until.isoformat(timespec="seconds") + "Z",
            "filter": self.LOG_FILTER,
            "sortOrder": "ASCENDING",
            "limit": 1000,
        }
        url: str | None = f"{self._base}/api/v1/logs"
        events: list[ChangeEvent] = []
        pages = 0
        while url and pages < 20:
            response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            batch = response.json()
            for item in batch:
                events.append(_okta_event(item))
            pages += 1
            # A bounded query ends when a page comes back empty.
            url = self._same_origin_url(response.links.get("next", {}).get("url")) if batch else None
            params = None
        if url:
            raise ConnectorError("Okta System Log exceeded 20 pages")
        return events

    POLL_PAGES = 20

    def _logs_link(self, link: str | None) -> str | None:
        """The path and query of a System Log link of this org; None for any other link."""
        from urllib.parse import urlsplit

        if not link:
            return None
        own, other = urlsplit(self._base), urlsplit(link)
        if (other.scheme, other.netloc) != (own.scheme, own.netloc) or other.path != "/api/v1/logs":
            return None
        return other.path + ("?" + other.query if other.query else "")

    def poll(self, cursor: str | None, since: datetime) -> tuple[list[ChangeEvent], str | None]:
        """A3: Okta's polling form: `since` with no `until`, ascending, then the `next` links.

        Okta returns a `next` link also on an empty page; that link is the
        cursor for the next poll. A cursor that is not a System Log link of
        this org is ignored. Okta refuses an old cursor (400): start again
        from `since`.
        """
        start: dict[str, str | int] = {"since": since.isoformat(timespec="seconds") + "Z", "filter": self.LOG_FILTER,
                 "sortOrder": "ASCENDING", "limit": 1000}
        path = self._logs_link(f"{self._base}{cursor}" if cursor and cursor.startswith("/") else None)
        params: dict[str, str | int] | None
        url, params = (f"{self._base}{path}", None) if path else (f"{self._base}/api/v1/logs", start)
        next_cursor = path
        events: list[ChangeEvent] = []
        for _ in range(self.POLL_PAGES):
            response = self._client.get(url, headers=self._headers, params=params)
            if response.status_code == 400 and params is None and not events:
                url, params, next_cursor = f"{self._base}/api/v1/logs", start, None
                response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            batch = response.json()
            events += [_okta_event(item) for item in batch]
            link = self._logs_link(response.links.get("next", {}).get("url"))
            if link:
                next_cursor = link
            if not batch or not link:
                break
            url, params = f"{self._base}{link}", None
        return events, next_cursor

    # -- configuration audit (S1, read-only) ---------------------------------

    RULE_LIMIT = 2000
    TARGET_LIMIT = 100
    _USER_ATTR = re.compile(r"user\.([A-Za-z0-9_]+)")
    _GROUP_REF = re.compile(r"isMemberOf(?:Any)?Group(?:Name)?\(([^)]*)\)")

    def _schema_properties(self, user_type: dict[str, Any]) -> set[str]:
        href = self._same_origin_url(((user_type.get("_links") or {}).get("schema") or {}).get("href"))
        if not href:
            return set()
        response = self._client.get(href, headers=self._headers)
        response.raise_for_status()
        definitions = response.json().get("definitions") or {}
        props: set[str] = set()
        for part in ("base", "custom"):
            props |= set(((definitions.get(part) or {}).get("properties") or {}).keys())
        return props

    def attribute_names(self) -> list[str]:
        """#61: every attribute in Okta's profile schema: base and custom, of every user type.

        A custom user type has its own schema, so its custom attributes are
        read too. When the user types cannot be listed, the default schema
        alone. A refused read raises with Okta's status and error.
        """
        names: set[str] = set()
        types_response = self._get("/api/v1/meta/types/user")
        if types_response.status_code < 400:
            for user_type in types_response.json() or []:
                names |= self._schema_names(user_type)
        if not names:
            response = self._get("/api/v1/meta/schemas/user/default")
            if response.status_code >= 400:
                raise ConnectorError(
                    "Okta did not give the profile schema: " + _okta_refusal(response, "/api/v1/meta/schemas/user/default"))
            names = self._definition_names(response.json())
        return sorted(names)

    def _schema_names(self, user_type: dict[str, Any]) -> set[str]:
        href = self._same_origin_url(((user_type.get("_links") or {}).get("schema") or {}).get("href"))
        if not href:
            return set()
        response = self._client.get(href, headers=self._headers)
        if response.status_code >= 400:
            raise ConnectorError(
                "Okta did not give the profile schema: " + _okta_refusal(response, httpx.URL(href).path))
        return self._definition_names(response.json())

    @staticmethod
    def _definition_names(schema: dict[str, Any]) -> set[str]:
        definitions = (schema or {}).get("definitions") or {}
        names: set[str] = set()
        for part in ("base", "custom"):
            names |= set(((definitions.get(part) or {}).get("properties") or {}).keys())
        return names

    def config_unread(self) -> list[ConfigUnread]:
        """#60: the parts of the last configuration check whose read failed."""
        return list(getattr(self, "_config_unread", []))

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """Silent configuration failures that Okta documents (types, rules, mappings).

        #60: each part reads on its own. A part whose read fails (after the
        transport's retries) reports nothing and is named in ``config_unread``;
        the other parts still run. Before, the first failed read ended the
        whole check, and every Okta risk went stale with only a log line.
        """
        issues: list[ConfigIssue] = []
        unread: list[ConfigUnread] = []
        self._config_unread = unread

        def failed(what: str, path: str, codes: tuple[str, ...], exc: Exception) -> None:
            reason = _read_failure(exc, path)
            log.warning("okta configuration part not read: %s: %s", what, reason)
            unread.append(ConfigUnread(what, reason, codes))

        rules: list[dict[str, Any]] | None
        try:
            rules = self._get_all("/api/v1/groups/rules", {"limit": 200})
        except READ_ERRORS as exc:
            rules = None
            # The user-type check needs the rules too (which attributes they read).
            failed("group rules", "/api/v1/groups/rules", RULE_CODES + TYPE_CODES, exc)

        if rules is not None:
            # Custom user types: a property only on the default type is null for them.
            try:
                issues += self._type_issues(rules, context)
            except READ_ERRORS as exc:
                failed("user types", "/api/v1/meta/types/user", TYPE_CODES, exc)
            issues += self._rule_issues(rules, context)

        # Profile mappings that use group membership do not update on a membership change.
        try:
            issues += self._mapping_issues()
        except READ_ERRORS as exc:
            failed("profile mappings", "/api/v1/mappings", MAPPING_CODES, exc)

        # S4: HR import health and termination timing.
        now = datetime.now(UTC).replace(tzinfo=None)
        try:
            issues += import_issues(self._import_events(now), now)
        except READ_ERRORS as exc:  # #60: a refused System Log is said, not hidden
            failed("HR imports", "/api/v1/logs", IMPORT_CODES, exc)
        people: list[Person]
        if self._people is not None and (
            self._people_at == 0.0 or time.monotonic() - self._people_at < self.RULES_TTL
        ):
            people = self._people
        else:
            try:
                people = self.people()
            except READ_ERRORS as exc:
                failed("users", "/api/v1/users", (), exc)
                people = []
        issues += termination_issues(people, self._termination_attribute, now)
        issues += lifecycle_timing_issues(
            people, now, self._termination_attribute, app_active_emails=context.app_active_emails,
        )
        for person in people:
            if person.status in ("suspended", "deprovisioned") and person.privilege:
                issues.append(okta_issue(
                    "inactive_admin_role",
                    person.email or person.name or person.id,
                    f"{person.status} in Okta; still holds {person.privilege}",
                    severity="high",
                    people=(person.id,),
                    raw=raw_json({
                        "id": person.id,
                        "email": person.email,
                        "status": person.status,
                        "privilege": person.privilege,
                    }),
                ))
        try:
            issues += self._deactivation_issues()  # S10
        except READ_ERRORS as exc:
            failed("app provisioning", "/api/v1/apps", APP_CODES, exc)
        issues += self._group_trap_issues(context, people, failed)
        try:
            issues += self._app_user_sync_issues()
        except READ_ERRORS as exc:
            failed("app user sync state", "/api/v1/apps/{appId}/users", ("app_user_sync_error",), exc)
        try:
            issues += self._api_token_issues(people)
        except READ_ERRORS as exc:
            failed("API tokens", "/api/v1/api-tokens", ("orphaned_api_token", "dormant_service_credential"), exc)
        try:
            issues += self._inbound_idp_issues()
        except READ_ERRORS as exc:
            failed("inbound Identity Providers", "/api/v1/idps", ("unknown_inbound_idp",), exc)
        issues += self._direct_app_assignment_issues(context)
        return issues

    def _inbound_idp_issues(self) -> list[ConfigIssue]:
        """#234: Detect active inbound Identity Providers configured in Okta."""
        try:
            idps = self._get_all("/api/v1/idps", {"limit": 200})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return []
            raise
        issues: list[ConfigIssue] = []
        for idp in idps:
            if str(idp.get("status") or "").upper() != "ACTIVE":
                continue
            idp_id = str(idp.get("id") or "").strip()
            name = str(idp.get("name") or idp_id or "Identity Provider")
            if (
                idp_id.lower() in self._inbound_idp_allowlist
                or name.strip().lower() in self._inbound_idp_allowlist
            ):
                continue
            idp_type = str(idp.get("type") or "unknown")
            issues.append(okta_issue(
                "unknown_inbound_idp",
                name,
                f"active {idp_type} inbound Identity Provider",
                "high",
                step_kind="idp_profile",
                raw=raw_json(idp),
            ))
        return issues

    def _api_token_issues(self, people: list[Person]) -> list[ConfigIssue]:
        """#220: Detect active Okta SSWS API tokens whose creator is inactive or missing."""
        try:
            tokens = self._get_all("/api/v1/api-tokens", {"limit": 200})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return []
            raise
        by_id = {p.id: p for p in people}
        now = datetime.now(UTC).replace(tzinfo=None)
        issues: list[ConfigIssue] = []
        token_inputs: list[dict[str, Any]] = []
        for tok in tokens:
            uid = str(tok.get("userId") or "")
            person = by_id.get(uid)
            name = str(tok.get("name") or tok.get("id") or "API token")
            safe_tok = {k: v for k, v in tok.items() if k != "tokenValue"}
            token_inputs.append({
                "name": name,
                "user_id": uid,
                "user_status": person.status if person is not None else "missing",
                "user_label": (person.email or uid) if person is not None else uid,
                "people": [uid] if uid else [],
                "safe_raw": safe_tok,
            })
            # #235: dormant (>90d unused) or unrotated (>180d created) SSWS API tokens.
            last_used = parse_instant(tok.get("lastUpdated"))
            created = parse_instant(tok.get("created"))
            reasons: list[str] = []
            if last_used is not None and (now - last_used).days > self._dormant_credential_days:
                reasons.append(f"unused for {(now - last_used).days}d (over {self._dormant_credential_days}d)")
            if created is not None and (now - created).days > self._max_credential_age_days:
                reasons.append(f"created {(now - created).days}d ago (over {self._max_credential_age_days}d)")
            if reasons:
                issues.append(okta_issue(
                    "dormant_service_credential",
                    name,
                    "; ".join(reasons),
                    "high",
                    step_kind="idp_profile",
                    people=(uid,) if uid else (),
                    raw=raw_json({"token": safe_tok}),
                ))
        issues = _evaluate_okta_rego({"api_tokens": token_inputs}, only={"orphaned_api_token"}) + issues
        return issues

    def _app_user_sync_issues(self) -> list[ConfigIssue]:
        """#215: Detect per-user app assignments in OUT_OF_SYNC or ERROR state."""
        app_users: list[dict[str, Any]] = []
        for app_name in sorted(self._discovered_push_apps()):
            for app_id in self._push_app_ids(app_name):
                try:
                    records = self._get_all(f"/api/v1/apps/{quote(app_id, safe='')}/users", {"limit": 200})
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 404:
                        continue
                    raise
                for u in records:
                    sync_state = str(u.get("syncState") or "").upper()
                    status = str(u.get("status") or "").upper()
                    creds = u.get("credentials") or {}
                    prof = u.get("profile") or {}
                    email = email_key(str(creds.get("userName") or prof.get("email") or ""))
                    uid = str(u.get("id") or "")
                    app_users.append({
                        "app_name": app_name,
                        "app_id": app_id,
                        "sync_state": sync_state,
                        "status": status,
                        "state_label": sync_state or status,
                        "label": email or uid or "unknown",
                        "status_message": str(u.get("statusMessage") or "").strip(),
                        "people": [uid] if uid else [],
                        "raw": u,
                    })
        issues = _evaluate_okta_rego({"app_users": app_users}, only={"app_user_sync_error"})
        order = {f"{u['label']} ({u['app_name']})": idx for idx, u in enumerate(app_users)}
        issues.sort(key=lambda issue: order.get(issue.subject, len(order)))
        return issues

    def _direct_app_assignment_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """#219: active movers holding individual (scope=USER) Okta app assignments."""
        if not context.mover_emails:
            return []
        issues: list[ConfigIssue] = []
        seen: set[tuple[str, str]] = set()
        for app_name in sorted({app for app, _path, _g in context.grants}):
            for app_id in self._push_app_ids(app_name):
                try:
                    records = self._get_all(f"/api/v1/apps/{quote(app_id, safe='')}/users", {"limit": 200})
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code in (401, 403, 404):
                        continue
                    raise
                for u in records:
                    if str(u.get("scope") or "").upper() != "USER":
                        continue
                    creds = u.get("credentials") or {}
                    prof = u.get("profile") or {}
                    email = email_key(str(creds.get("userName") or prof.get("email") or ""))
                    if email and email in context.mover_emails and (email, app_id) not in seen:
                        seen.add((email, app_id))
                        issues.append(okta_issue(
                            "direct_app_assignment",
                            email,
                            f"direct (scope=USER) assignment on Okta app {app_id} survives role/department moves",
                            severity="medium",
                            raw=raw_json(u),
                        ))
        return issues

    def _rule_reads(self, rule: dict[str, Any]) -> set[str]:
        """Profile attributes that a rule's expression reads."""
        return set(self._USER_ATTR.findall(((rule.get("conditions") or {}).get("expression") or {})
                                           .get("value") or ""))

    def _type_issues(self, rules: list[dict[str, Any]], context: ConfigAuditContext) -> list[ConfigIssue]:
        issues: list[ConfigIssue] = []
        response = self._get("/api/v1/meta/types/user")
        response.raise_for_status()
        types = response.json()
        default = next((t for t in types if t.get("default")), None)
        if default is None:
            return issues
        default_props = self._schema_properties(default)
        read_by_rules = {a for r in rules if r.get("status") == "ACTIVE" for a in self._rule_reads(r)}
        for user_type in types:
            if user_type.get("default"):
                continue
            missing = default_props - self._schema_properties(user_type)
            read = sorted(missing & (read_by_rules | context.attributes))
            type_people = tuple(sorted(uid for uid, tid in self._user_types.items() if tid == user_type.get("id")))
            if not type_people or not read:
                continue
            readers = sorted(r.get("name", r.get("id", "?")) for r in rules
                             if r.get("status") == "ACTIVE" and missing & self._rule_reads(r))
            name = user_type.get("displayName") or user_type.get("name") or user_type.get("id")
            issues.append(okta_issue(
                "custom_type_attribute", f"user type {name}",
                f"no {', '.join(read)}" + (f" (rules: {', '.join(readers)})" if readers else ""),
                "high", step_kind="idp_profile", people=type_people,
                raw=raw_json({"type": user_type, "missing": sorted(missing)})))
        return issues

    def _rule_issues(self, rules: list[dict[str, Any]], context: ConfigAuditContext) -> list[ConfigIssue]:
        """Rule state and limits, and A2 exclusions (no further read)."""
        issues: list[ConfigIssue] = []
        targets_by_rule = {
            rule.get("id"): set(((rule.get("actions") or {}).get("assignUserToGroups") or {}).get("groupIds") or [])
            for rule in rules
        }
        filled = set().union(*targets_by_rule.values()) if targets_by_rule else set()
        norm_rules: list[dict[str, Any]] = []
        for rule in rules:
            name = rule.get("name") or rule.get("id") or "?"
            if rule.get("status") == "INVALID":
                issues.append(okta_issue("rule_invalid", f"rule {name}", "status INVALID", "high", raw=raw_json(rule)))
            count = len(targets_by_rule.get(rule.get("id"), ()))
            norm_rules.append({"name": name, "target_count": count, "raw": rule})
            expression = ((rule.get("conditions") or {}).get("expression") or {}).get("value") or ""
            refs = {ref.strip().strip("'\"") for match in self._GROUP_REF.findall(expression)
                    for ref in match.split(",")}
            if rule.get("status") == "ACTIVE" and refs & (filled - targets_by_rule.get(rule.get("id"), set())):
                issues.append(okta_issue("rule_cascade", f"rule {name}", "reads a group that another rule fills",
                                         "low", raw=raw_json(rule)))
        issues.extend(_evaluate_okta_rego(
            {"rules": norm_rules, "target_limit": self.TARGET_LIMIT, "rule_limit": self.RULE_LIMIT},
            only={"rule_targets", "rule_capacity"},
        ))

        # A2: people that a rule for a baseline group excludes.
        if any(rule_exclusions(r) for r in rules):
            baseline_ids = {gid: g for g in sorted(context.groups) if (gid := self._group_id(g))}
            people_now = self._people if self._people is not None else self.people()
            issues += exclusion_issues(rules, baseline_ids, people_now)
        return issues

    def _mapping_issues(self) -> list[ConfigIssue]:
        mapping_inputs: list[dict[str, Any]] = []
        for mapping in self._get_all("/api/v1/mappings", {"limit": 200}):
            response = self._get(f"/api/v1/mappings/{quote(str(mapping.get('id')), safe='')}")
            response.raise_for_status()
            detail = response.json()
            mapping_inputs.append({
                "source": (mapping.get("source") or {}).get("name") or "?",
                "target": (mapping.get("target") or {}).get("name") or "?",
                "properties": {
                    prop: str((value or {}).get("expression") or "")
                    for prop, value in (detail.get("properties") or {}).items()
                },
                "raw": detail,
            })
        return _evaluate_okta_rego({"mappings": mapping_inputs}, only={"mapping_group_expression"})

    # S10: apps where Okta provisions users but does not deactivate them.
    # Okta's Application Features API supports these app names only.
    FEATURE_APPS = frozenset({"google", "office365", "slack", "zoomus", "zscalerbyz", "okta_org2org"})
    MAX_FEATURE_APPS = 20

    def _deactivation_issues(self) -> list[ConfigIssue]:
        # #60: a failed app list reaches config_issues, which reports it as unread.
        apps = [a for a in self._get_all("/api/v1/apps", {"filter": 'status eq "ACTIVE"', "limit": 200})
                if a.get("name") in self.FEATURE_APPS]
        app_inputs: list[dict[str, Any]] = []
        for app in apps[: self.MAX_FEATURE_APPS]:
            response = self._get(f"/api/v1/apps/{quote(str(app.get('id')), safe='')}/features")
            if response.status_code in (400, 401, 403, 404):
                continue  # provisioning not set up, or not readable
            response.raise_for_status()
            feature = next((f for f in response.json() if f.get("name") == "USER_PROVISIONING"), None)
            if feature is None:
                continue
            deactivate = (((feature.get("capabilities") or {}).get("update") or {}).get("lifecycleDeactivate") or {})
            app_inputs.append({
                "id": app.get("id"),
                "name": app.get("name"),
                "label": app.get("label") or app.get("name") or app.get("id"),
                "provisioning_enabled": str(feature.get("status") or "").upper() == "ENABLED",
                "deactivate_enabled": str(deactivate.get("status") or "").upper() == "ENABLED",
                "feature_raw": feature,
            })
        return _evaluate_okta_rego({"apps": app_inputs}, only={"app_deactivation_off"})

    def _group_trap_issues(
        self,
        context: ConfigAuditContext,
        people: list[Person],
        failed: Any,
    ) -> list[ConfigIssue]:
        """#216: detect APP_GROUP baseline targets, dual-use push+assign groups, and priority conflicts."""
        issues: list[ConfigIssue] = []
        try:
            groups = self._get_all("/api/v1/groups", {"limit": 200})
        except READ_ERRORS as exc:
            failed("groups", "/api/v1/groups", GROUP_TRAP_CODES, exc)
            return issues

        group_names = {
            str(g.get("id") or ""): _group_name(g)
            for g in groups
            if g.get("id")
        }
        issues += baseline_group_app_mastered_issues(groups, context.groups)

        try:
            apps = self._active_apps()
        except READ_ERRORS as exc:
            failed("app group traps", "/api/v1/apps", GROUP_TRAP_CODES[:1] + GROUP_TRAP_CODES[2:], exc)
            return issues

        members_cache: dict[str, set[str]] = {}
        for app in apps[: self.MAX_FEATURE_APPS]:
            app_id = str(app.get("id") or "")
            if not app_id:
                continue
            app_label = str(app.get("label") or app.get("name") or app_id)
            try:
                assigned = self._get_all(f"/api/v1/apps/{quote(app_id, safe='')}/groups", {"limit": 200})
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (400, 401, 403, 404):
                    continue
                raise
            except READ_ERRORS:
                continue

            push_mappings: list[dict[str, Any]] = []
            try:
                resp = self._get(f"/api/v1/apps/{quote(app_id, safe='')}/group-push/mappings")
                if resp.status_code not in (400, 401, 403, 404):
                    resp.raise_for_status()
                    body = resp.json()
                    if isinstance(body, list):
                        push_mappings = body
            except READ_ERRORS:
                pass

            issues += push_and_assign_conflict_issues(app_label, assigned, push_mappings, group_names)

            if len(assigned) >= 2:
                candidate_gids = [
                    str(g.get("id") or "")
                    for g in assigned
                    if g.get("id") and any((g.get("profile") or {}).get(k) for k in ("orgUnitPath", "licenses", "license", "sku"))
                ]
                if len(candidate_gids) >= 2:
                    for gid in candidate_gids:
                        if gid in members_cache:
                            continue
                        try:
                            users = self._get_all(f"/api/v1/groups/{quote(gid, safe='')}/users", {"limit": 200})
                            members_cache[gid] = {str(u.get("id") or "") for u in users if u.get("id")}
                        except READ_ERRORS:
                            members_cache[gid] = set()
                    issues += app_group_priority_conflict_issues(app_label, assigned, members_cache, people, group_names)
        return issues

    def _import_events(self, now: datetime) -> list[dict[str, Any]]:
        """Import events of the last 7 days (one bounded query, at most 5 pages)."""
        params: dict[str, Any] | None = {
            "since": (now - IMPORT_WINDOW).isoformat(timespec="seconds") + "Z",
            "until": now.isoformat(timespec="seconds") + "Z",
            "filter": IMPORT_LOG_FILTER,
            "sortOrder": "DESCENDING",
            "limit": 1000,
        }
        url: str | None = f"{self._base}/api/v1/logs"
        events: list[dict[str, Any]] = []
        pages = 0
        while url and pages < 5:
            response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            batch = response.json()
            events.extend(batch)
            pages += 1
            url = self._same_origin_url(response.links.get("next", {}).get("url")) if batch else None
            params = None
        return events

    # -- self test -------------------------------------------------------

    def test_read(self, context: TestReadContext) -> TestReadResult:
        rate: dict[str, str] = {}

        def remember_rate(response: httpx.Response) -> None:
            limit = response.headers.get("x-rate-limit-limit")
            remaining = response.headers.get("x-rate-limit-remaining")
            if limit and remaining:
                rate["value"] = f"{remaining}/{limit} remaining this window"

        def users() -> str:
            response = self._get("/api/v1/users", {"limit": 1})
            remember_rate(response)
            response.raise_for_status()
            return "users endpoint readable (1 row requested)"

        def groups() -> str:
            group = context.groups[0] if context.groups else None
            escaped = group.replace("\\", "\\\\").replace('"', '\\"') if group else ""
            params = {"search": f'profile.name eq "{escaped}"', "limit": 1} if group else {"limit": 1}
            response = self._get("/api/v1/groups", params)
            remember_rate(response)
            response.raise_for_status()
            if group and not response.json():
                return f"groups readable; '{group}' not found"
            return f"group '{group}' found" if group else "groups readable"

        def rules() -> str:
            response = self._get("/api/v1/groups/rules", {"limit": 1})
            remember_rate(response)
            response.raise_for_status()
            return "group rules readable"

        def push() -> str:
            # M14: read each chosen or auto-discovered app, and say per tool if it is active and pushes groups.
            chosen = self._discovered_push_apps()
            if self._push_app_id:
                chosen.setdefault("any other tool", self._push_app_id)
            parts = []
            for tool, app_id in sorted(chosen.items()):
                response = self._get(f"/api/v1/apps/{quote(app_id, safe='')}")
                remember_rate(response)
                if response.status_code == 404:
                    parts.append(f"{tool}: app {app_id} not found")
                    continue
                response.raise_for_status()
                body = response.json()
                pushes = "GROUP_PUSH" in (body.get("features") or [])
                parts.append(f"{tool}: '{body.get('label', app_id)}' {str(body.get('status', '')).lower()}"
                             + ("" if pushes else ", Group Push is off"))
            return "; ".join(parts)

        def system_log() -> str:
            response = self._get("/api/v1/logs", {"limit": 1})
            remember_rate(response)
            response.raise_for_status()
            return "System Log readable (1 event requested)"

        has_push_apps = bool(self._push_app_id or self._discovered_push_apps())
        checks = [
            run_check("Read users", "directory", users),
            run_check("Read System Log", "changes", system_log),
            run_check("Read groups", "groups", groups),
            run_check("Read group rules", "rules", rules),
            run_check("Read Group Push apps", "push_status", push)
            if has_push_apps
            else skipped("Read Group Push apps", "push_status",
                         "no Okta Group Push app discovered yet; Muster discovers them from Okta apps & System Log"),
        ]
        return TestReadResult(checks=tuple(checks), rate_limit=rate.get("value"))

    # -- C4: Okta SSO usage per app (including federation grants) -----------

    SSO_LOOKBACK_DAYS = 90
    FEDERATION_APP_NAMES = ("google_cloud", "google_workforce_identity", "oidc_client")

    def _sso_app_ids(self, target: GrantTarget) -> list[str]:
        """Okta app IDs that represent ``target.app`` (or federation pool) for SSO."""
        if target.app == "gcp" and target.path == "federation":
            configured = self._push_apps.get("gcp:federation") or self._push_apps.get("gcp")
            if configured:
                return [configured]
            try:
                apps = self._active_apps()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (401, 403, 404):
                    return []
                raise
            ids: list[str] = []
            for a in apps:
                aid = str(a.get("id") or "")
                if not aid:
                    continue
                aname = str(a.get("name") or "").lower()
                label = str(a.get("label") or "").lower()
                if aname in self.FEDERATION_APP_NAMES or any(
                    kw in label for kw in ("google cloud", "workforce", "gcp")
                ):
                    ids.append(aid)
            return ids
        return self._push_app_ids(target.app)

    def _sso_events_for_app(self, app_id: str) -> dict[str, tuple[datetime, str]] | None:
        """Batch-read ``user.authentication.sso`` events for ``app_id`` over the lookback window.

        Cached per app per poll TTL; returns None when the plan/scope cannot read
        the System Log (401/403), so callers treat it as no source rather than a finding.
        """
        import time

        cached = self._sso_cache.get(app_id)
        if cached is not None and time.monotonic() - cached[0] < self.RULES_TTL:
            return cached[1]
        since = (datetime.now(UTC).replace(tzinfo=None) - timedelta(days=self.SSO_LOOKBACK_DAYS))
        params: dict[str, Any] | None = {
            "since": since.isoformat(timespec="seconds") + "Z",
            "filter": f'eventType eq "user.authentication.sso" and target.id eq "{app_id}"',
            "sortOrder": "DESCENDING",
            "limit": 1000,
        }
        url: str | None = f"{self._base}/api/v1/logs"
        by_email: dict[str, tuple[datetime, str]] = {}
        for _ in range(self.POLL_PAGES):
            if not url:
                break
            response = self._client.get(url, headers=self._headers, params=params)
            if response.status_code in (401, 403):
                self._sso_cache[app_id] = (time.monotonic(), None)
                return None
            response.raise_for_status()
            batch = response.json()
            for item in batch:
                actor = item.get("actor") or {}
                email = email_key(actor.get("alternateId"))
                at = parse_instant(item.get("published"))
                if not email or at is None:
                    continue
                prev = by_email.get(email)
                if prev is None or at > prev[0]:
                    by_email[email] = (at, raw_json(item))
            url = self._same_origin_url(response.links.get("next", {}).get("url")) if batch else None
            params = None
        self._sso_cache[app_id] = (time.monotonic(), by_email)
        return by_email

    def last_use(self, target: GrantTarget, person: Person) -> Usage | None:
        """C4: newest ``user.authentication.sso`` event for ``person`` and ``target``'s app."""
        app_ids = self._sso_app_ids(target)
        if not app_ids:
            return None
        email = email_key(person.email)
        if not email:
            return None
        readable = False
        newest: tuple[datetime, str] | None = None
        for app_id in app_ids:
            events = self._sso_events_for_app(app_id)
            if events is None:
                continue
            readable = True
            hit = events.get(email)
            if hit is not None and (newest is None or hit[0] > newest[0]):
                newest = hit
        if not readable:
            return None
        if newest is not None:
            return Usage(
                at=newest[0],
                since=None,
                source="Okta SSO (System Log user.authentication.sso)",
                raw=newest[1],
            )
        return Usage(
            at=None,
            since=None,
            source="Okta SSO (System Log user.authentication.sso)",
            lookback_days=self.SSO_LOOKBACK_DAYS,
        )
