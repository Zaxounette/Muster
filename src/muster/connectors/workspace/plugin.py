from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime

import httpx

from ...config import Settings
from ...spec import GrantTarget
from ...status import StatusSource
from ...textkeys import email_key
from ..base import Observation, Person, Stage, Usage, raw_json
from ..plugin import (
    GROUP_DIRECTORY,
    GROUP_EXPANSION,
    Account,
    CapabilityInfo,
    ChangeEvent,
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
from ..probe import CoverageGap
from .client import (
    CALENDAR_READONLY_SCOPE,
    DRIVE_READONLY_SCOPE,
    GMAIL_READONLY_SCOPE,
    GOOGLE_FINDING_TYPES,
    GROUP_SETTINGS_SCOPE,
    LICENSING_SCOPE,
    LOGGING_SCOPE,
    NEST_DEPTH,
    REPORTS_SCOPE,
    RESIDUAL_NAME,
    ROLE_SCOPE,
    SECURITY_SCOPE,
    WORKSPACE_SCOPES,
    WorkspaceConnector,
)


class WorkspacePlugin:
    """App probe for Workspace, and the group directory IAM plugins rely on."""

    apps = frozenset({"workspace"})
    privilege_app = "workspace"

    def __init__(self, connector: WorkspaceConnector) -> None:
        self._connector = connector
        self._paths: dict[str, dict[str, tuple[str, ...]]] = {}

    def privilege_unread(self) -> str | None:
        return self._connector.privilege_unread()

    def group_email(self, group: str) -> str:
        return self._connector.group_email(group)

    def group_members(self, group: str) -> set[str]:
        return self._connector.group_members(group)

    def expand_members(self, group: str) -> set[str]:
        return self._connector.expand_members(group)

    def member_raw(self, group: str, email: str, include_derived: bool = False) -> str:
        return self._connector.member_raw(group, email, include_derived)

    def changes(self, since: datetime, until: datetime) -> list[ChangeEvent]:
        return self._connector.changes(since, until)

    def user_create_attribution(
        self, email: str, events: list[ChangeEvent] | None = None,
    ) -> tuple[str, str, datetime | None, str | None]:
        return self._connector.user_create_attribution(email, events=events)

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        return self._connector.config_issues(context)

    def config_unread(self) -> list[object]:
        return list(self._connector.config_unread())

    def test_read(self, context: TestReadContext) -> TestReadResult:
        return self._connector.test_read(context)

    def accounts(self) -> list[Account]:
        try:
            groups: dict[str, list[str]] | None = self._connector.groups_by_member()
        except (httpx.HTTPError, ValueError):
            groups = None  # the pane says the groups are not readable
        users = self._connector.list_users()
        admins = self._connector.admin_assignments(users)
        out = []
        for user in users:
            state = "archived" if user.get("archived") else "suspended" if user.get("suspended") else "active"
            email = email_key(user.get("primaryEmail"))
            org = (user.get("organizations") or [{}])[0] if user.get("organizations") else {}
            admin_info = admins.get(email, {})
            out.append(Account(
                app="workspace", external_id=str(user.get("id") or user.get("primaryEmail")),
                email=email,
                name=(user.get("name") or {}).get("fullName") or user.get("primaryEmail") or "",
                status=state, raw=raw_json(user),
                attributes=attribute_pairs({
                    "Org unit": user.get("orgUnitPath"),
                    "Title": org.get("title"),
                    "Department": org.get("department"),
                    "Admin": user.get("isAdmin"),
                    "Delegated admin": user.get("isDelegatedAdmin"),
                    "Admin roles": admin_info.get("privilege"),
                    "Admin assignment": admin_info.get("path"),
                    "Admin assigned by": admin_info.get("assigned_by"),
                    "Admin direct": admin_info.get("direct"),
                    "Admin group assignment unsupported": admin_info.get("edition_unsupported"),
                    "2-step verification on": user.get("isEnrolledIn2Sv"),
                    "2-step verification enforced": user.get("isEnforcedIn2Sv"),
                    "Created": user.get("creationTime"),
                    "Last sign-in": user.get("lastLoginTime"),
                    "Suspended": user.get("suspended"),
                    "Archived": user.get("archived"),
                    "Aliases": ", ".join(
                        email_key(a)
                        for a in (*(user.get("aliases") or []), *(user.get("nonEditableAliases") or []))
                        if email_key(a)
                    ) or None,
                }),
                groups=None if groups is None else tuple(sorted(groups.get(email, []))),
                privilege=admin_info.get("privilege"),
            ))
        return out

    def app_members(self, target: GrantTarget) -> set[str] | None:
        """D2: the people in the group on the Google side, direct or through nested groups (C3).

        A nested group is never a member here: its people are.
        """
        if target.app != "workspace":
            return None
        paths, _cut = self._connector.member_paths(target.group)
        self._paths[target.group] = paths
        return set(paths)

    def last_use(self, target: GrantTarget, person: Person) -> Usage | None:
        """C4: for any Workspace group, the account's last sign-in."""
        return self._connector.last_sign_in(person.email)

    def app_member_path(self, target: GrantTarget, email: str) -> str | None:
        """C3: "through eng-platform" when the person is in the group only through nested groups."""
        path = self._paths.get(target.group, {}).get(email_key(email))
        return f"through {self._connector.path_text(path)}" if path else None

    def observe(self, target: GrantTarget, person: Person) -> Observation:
        email = email_key(person.email)
        if not email:
            return Observation(
                stages=(Stage(
                    "app_state", "App state", "unk",
                    "cannot verify Workspace account: person has no email",
                    "directory read", proof_limit="read_failed",
                ),),
                expected="active account", actual="unknown",
            )
        members = self._connector.group_members(target.group)
        state = self._connector.user_state(email)
        if state != "active":
            return Observation(
                stages=(Stage("app_state", "App state", "drift",
                              f"Workspace account is {state}", "directory read",
                              raw=self._connector.user_raw(email)),),
                expected="active account", actual=state,
            )
        if email in members:
            stages = [Stage("app_state", "App state", "ok",
                            f"Workspace group {target.group} · member present", "directory read",
                            raw=self._connector.member_raw(target.group, email))]
            if self._connector._reports_token is not None or self._connector._uses_logging():
                kind, detail, ev_raw = self._connector.member_add_attribution(target.group, email)
                stages.append(Stage(
                    "evidence", "Added by", "unk" if kind == "missing" else "ok",
                    detail, "audit log", raw=ev_raw,
                    proof_limit="usage_not_observed" if kind == "missing" else None,
                ))
            return Observation(stages=tuple(stages), expected="in group", actual="present")
        paths, cut = self._connector.member_paths(target.group)
        path = paths.get(email)
        if path:
            # C3: in the group only through nested groups.
            text = self._connector.path_text(path)
            first = self._connector.path_text(path[:1])
            stages = [Stage("app_state", "App state", "ok",
                            f"Workspace group {target.group} · member through {text}", "directory read",
                            f"Not a direct member: the access depends on {first} staying in "
                            f"{target.group}. If someone takes {first} out of {target.group}, this "
                            "person loses the access, and the identity provider does not see it.",
                            raw=self._connector.member_raw(path[-1], email))]
            if self._connector._reports_token is not None or self._connector._uses_logging():
                kind, detail, ev_raw = self._connector.member_add_attribution(target.group, email)
                stages.append(Stage(
                    "evidence", "Added by", "unk" if kind == "missing" else "ok",
                    detail, "audit log", raw=ev_raw,
                    proof_limit="usage_not_observed" if kind == "missing" else None,
                ))
            return Observation(stages=tuple(stages), expected="in group", actual="present")
        return Observation(
            stages=(Stage("app_state", "App state", "drift",
                          f"Workspace group {target.group} · member missing", "directory read",
                          f"Nested groups go deeper than {NEST_DEPTH} levels; the read stopped there."
                          if cut else None,
                          raw=self._connector.member_raw(target.group, email),
                          proof_limit="no_group_expansion" if cut else None),),
            expected="in group", actual="missing",
        )


    def observe_exit(self, target: GrantTarget, person: Person) -> Observation:
        """A leaver's Workspace access is gone when the account is suspended, archived or deleted."""
        email = email_key(person.email)
        if not email:
            return Observation(
                stages=(Stage(
                    "app_state", "Workspace account", "unk",
                    "cannot verify Workspace account: person has no email",
                    "directory read", proof_limit="read_failed",
                ),),
                expected="removed", actual="unknown",
            )
        state = self._connector.user_state(email)
        active = state == "active"
        account = Stage(
            "app_state", "Workspace account", "drift" if active else "ok",
            f"Workspace account {email} is " + ("still active" if active else state),
            "directory read",
            "An active account keeps mail, Drive and every app that uses Google sign-in." if active else None,
            raw=self._connector.user_raw(email),
        )
        members = self._connector.group_members(target.group)
        listed = email in members
        through = ""
        if not listed:
            # C3: still in the group through a nested group counts as listed.
            path = self._connector.member_paths(target.group)[0].get(email)
            if path:
                listed, through = True, f" through {self._connector.path_text(path)}"
        group = Stage(
            "app_group", "Workspace group", "ok",
            f"Workspace group {target.group} · " + (f"still listed{through}" if listed else "removed"),
            "directory read",
            f"A {state} account cannot use the group. Remove it to keep the group clean."
            if listed and not active else None,
            raw=self._connector.member_raw(target.group, email),
        )
        if listed and active:
            group = replace(group, status="drift")
        return Observation(
            stages=(account, group, self._residual(email, state)),
            expected="removed", actual="access remains" if active else "removed",
        )


    def _residual(self, email: str, state: str) -> Stage:
        """Other ways in after the exit: never part of the verdict, always shown."""
        if state == "deleted":
            return Stage("residual", RESIDUAL_NAME, "ok",
                         "the account is deleted, so its tokens and app passwords are deleted with it",
                         "directory read")
        try:
            tokens, asps, raw = self._connector.user_residual(email)
        except CoverageGap as exc:
            reason = str(exc)
            return Stage(
                "residual", RESIDUAL_NAME, "unk",
                "the connector cannot read tokens and app passwords", "no read",
                f"Delegate {SECURITY_SCOPE} to the service account to prove that no token remains. "
                "Google gives no read-only scope for this read. The scope can also revoke tokens; "
                "the system only reads with it.",
                gap=reason,
                proof_limit="missing_scope" if "delegate" in reason.lower() else None,
            )
        except (httpx.HTTPError, ValueError) as exc:
            return Stage("residual", RESIDUAL_NAME, "unk",
                         f"the read of tokens and app passwords failed: {type(exc).__name__}",
                         "read failed", proof_limit="read_failed")
        if not tokens and not asps:
            return Stage("residual", RESIDUAL_NAME, "ok", "no OAuth tokens and no app passwords",
                         "tokens.list · asps.list", raw=raw)
        parts = []
        if tokens:
            names = ", ".join(t.get("displayText") or t.get("clientId") or "unknown" for t in tokens)
            parts.append(f"{len(tokens)} OAuth {'grant' if len(tokens) == 1 else 'grants'} ({names})")
        if asps:
            parts.append(f"{len(asps)} app {'password' if len(asps) == 1 else 'passwords'}")
        detail = " and ".join(parts) + (" remain" if len(tokens) + len(asps) > 1 else " remains")
        if state == "active":
            return Stage("residual", RESIDUAL_NAME, "drift", detail, "tokens.list · asps.list",
                         "The account is active, so these work now. Suspend or archive the account, "
                         "then revoke them.", raw=raw)
        restore = "unarchives" if state == "archived" else "restores"
        return Stage("residual", RESIDUAL_NAME, "warn", detail, "tokens.list · asps.list",
                     f"They do not work while the account is {state}. If someone {restore} the account, "
                     "they work again: revoke them.", raw=raw)


def _build(settings: Settings, _capabilities: Mapping[str, object]) -> WorkspacePlugin:
    import muster.connectors.workspace as _ws_pkg

    token = _ws_pkg.google_token(settings, scopes=WORKSPACE_SCOPES)
    role_token = _ws_pkg.google_token(settings, scopes=[ROLE_SCOPE])
    reports = _ws_pkg.google_token(settings, scopes=[REPORTS_SCOPE])
    organization = str(plugin_setting(settings, "google_organization") or "")
    logging = _ws_pkg.google_token(settings, scopes=[LOGGING_SCOPE]) if organization else None
    security = (_ws_pkg.google_token(settings, scopes=[SECURITY_SCOPE])
                if plugin_setting(settings, "google_residual") else None)
    group_settings = (_ws_pkg.google_token(settings, scopes=[GROUP_SETTINGS_SCOPE])
                      if plugin_setting(settings, "google_group_settings") else None)
    gmail_factory = (
        (lambda user_email: _ws_pkg.google_token(settings, scopes=[GMAIL_READONLY_SCOPE], subject=user_email))
        if plugin_setting(settings, "google_gmail_delegation")
        else None
    )
    calendar_factory = (
        (lambda user_email: _ws_pkg.google_token(settings, scopes=[CALENDAR_READONLY_SCOPE], subject=user_email))
        if plugin_setting(settings, "google_calendar_delegation")
        else None
    )
    licensing = (_ws_pkg.google_token(settings, scopes=[LICENSING_SCOPE])
                 if plugin_setting(settings, "google_licensing") else None)
    drive = (_ws_pkg.google_token(settings, scopes=[DRIVE_READONLY_SCOPE])
             if plugin_setting(settings, "google_drive_audit") else None)
    return WorkspacePlugin(
        WorkspaceConnector(token, plugin_setting(settings, "google_workspace_domain"), reports_token=reports,
                           security_token=security, settings_token=group_settings,
                           logging_token=logging, audit_organization=organization,
                           okta_api_admin=str(plugin_setting(settings, "google_okta_api_admin") or ""),
                           role_token=role_token,
                           group_admin_roles_supported=bool(plugin_setting(settings, "google_group_admin_roles")),
                           gmail_token_factory=gmail_factory,
                           calendar_token_factory=calendar_factory,
                           licensing_token=licensing,
                           drive_token=drive,
                           oauth_allowlist=str(plugin_setting(settings, "google_oauth_allowlist") or ""))
    )


def remedy(context: RemedyContext) -> Remedy | None:
    """Fix steps for the Workspace app state (design critique, Next 10)."""
    if context.app != "workspace" or context.hop_kind not in {"app_state", "app_presence"}:
        return None
    if "account" in (context.detail or "") and "group" not in (context.detail or ""):
        return Remedy(
            steps=(
                "In the Google Admin console, open Users and find each affected user.",
                "Restore or create the account, or correct the license, so the user can use Workspace.",
            ),
            console_url="https://admin.google.com/ac/users",
            console_label="Open the users in Google Admin",
        )
    return Remedy(
        steps=(
            "In the Google Admin console, open Groups and find the affected group.",
            "Compare the members with the affected users. If a push from the identity provider manages "
            "the group, fix the push first. Members that you add by hand can go away at the next push.",
        ),
        console_url="https://admin.google.com/ac/groups",
        console_label="Open the groups in Google Admin",
    )


CONTRACTS = (
    ResponseContract("users.list", lambda i: i._connector.list_users(), (
        ("id", True), ("primaryEmail", True), ("suspended", True), ("name.fullName", True),
        ("archived", False), ("orgUnitPath", False), ("isAdmin", False), ("isEnrolledIn2Sv", False),
        ("lastLoginTime", False), ("creationTime", False),
    )),
    ResponseContract("groups.list", lambda i: i._connector.list_groups(), (("email", True), ("name", False))),
)


PLUGIN = PluginSpec(
    id="workspace",
    app_labels={"workspace": "Google Workspace"},
    settings_defaults={**{"google_service_account_file": "", "google_service_account_json": "", "google_workspace_domain": ""}, "google_group_settings": False, "google_residual": False, "google_gmail_delegation": False, "google_calendar_delegation": False, "google_licensing": False, "google_drive_audit": False, "google_organization": "", "google_okta_api_admin": "", "google_oauth_allowlist": "", "google_group_admin_roles": True},
    live_preset=True,
    contracts=CONTRACTS,
    finding_types=GOOGLE_FINDING_TYPES,
    tiers={"workspace": "fast"},
    chain_label=lambda target: "Google Workspace",
    setting_labels={"google_service_account_file": "Service account key file", "google_service_account_json": "Service account key (JSON)", "google_workspace_domain": "Workspace domain",
                    "google_organization": "Google Cloud organization id",
                    "google_okta_api_admin": "Okta API admin email",
                    "google_oauth_allowlist": "Approved OAuth client IDs",
                    "google_group_admin_roles": "Group-based admin roles supported",
                    "google_gmail_delegation": "Verify Gmail mailbox delegates",
                    "google_calendar_delegation": "Verify Calendar delegation ACLs",
                    "google_licensing": "Read Workspace license assignments",
                    "google_drive_audit": "Audit Shared Drive direct permissions"},
    remedy=remedy,
    provides=frozenset({"app:workspace", GROUP_DIRECTORY, GROUP_EXPANSION}),
    # The domain is required: a service account that holds an admin role (no
    # delegation) gets HTTP 400 for customer=my_customer (found against a live tenant).
    requires_settings=("google_service_account_file", "google_workspace_domain"),
    setting_alternatives=(("google_service_account_file", "google_service_account_json"),),
    optional_settings=("google_organization", "google_residual", "google_gmail_delegation", "google_calendar_delegation", "google_licensing", "google_drive_audit", "google_okta_api_admin", "google_oauth_allowlist", "google_group_admin_roles"),
    secret_settings=("google_service_account_json",),
    description="Google Workspace: group membership and account state; also the group directory.",
    label="Google Workspace",
    capabilities=(
        CapabilityInfo("credential", "Service account", "the key is valid and can mint tokens",
                       "a custom admin role that reads users, groups and org units, assigned to the "
                       "service account (no delegation)"),
        CapabilityInfo("app_state", "Account state", "the user exists and is not suspended or archived",
                       "admin.directory.user.readonly"),
        CapabilityInfo("membership", "Group membership", "the user is a direct member of the group",
                       "admin.directory.group.readonly"),
        CapabilityInfo("group_expansion", "Nested membership", "effective membership through nested groups"),
        CapabilityInfo("admin_roles", "Admin role assignments",
                       "which users hold built-in or custom admin roles, directly or through a group",
                       f"{ROLE_SCOPE} (without it, admin roles are reported as not read)", optional=True),
        CapabilityInfo("changes", "Admin audit log", "who added or removed a member, renamed a group or suspended a user",
                       "Google Cloud sharing on in the Admin console, the organization id, and "
                       "roles/logging.viewer on the organization (reads every Admin Activity audit log "
                       "of the organization; see the README)", optional=True),
        CapabilityInfo("group_settings", "Group settings",
                       "who can join each baseline group, and if it allows external members",
                       f"{GROUP_SETTINGS_SCOPE} and MUSTER_GOOGLE_GROUP_SETTINGS=true "
                       "(no read-only variant: it can also change settings; the system only reads)",
                       optional=True),
        CapabilityInfo("residual", "Tokens after an exit",
                       "which OAuth tokens and app passwords a leaver still has",
                       f"{SECURITY_SCOPE} (no read-only variant: it can also revoke; the system only reads)",
                       optional=True),
        CapabilityInfo("gmail_delegates", "Gmail mailbox delegates",
                       "which users or groups hold delegate access to a mailbox",
                       f"{GMAIL_READONLY_SCOPE} (domain-wide delegation) and MUSTER_GOOGLE_GMAIL_DELEGATION=true",
                       optional=True),
        CapabilityInfo("calendar_delegates", "Google Calendar delegates",
                       "which users or groups hold owner or writer ACLs on a calendar",
                       f"{CALENDAR_READONLY_SCOPE} (domain-wide delegation) and MUSTER_GOOGLE_CALENDAR_DELEGATION=true",
                       optional=True),
        CapabilityInfo("shared_drives", "Shared Drive direct permissions",
                       "which users hold direct non-group permissions on Shared Drives",
                       f"{DRIVE_READONLY_SCOPE} and MUSTER_GOOGLE_DRIVE_AUDIT=true",
                       optional=True),
    ),
    factory=_build,
    status_sources=(
        StatusSource(
            app="workspace",
            format="google_incidents",
            url="https://www.google.com/appsstatus/dashboard/incidents.json",
        ),
    ),
)
