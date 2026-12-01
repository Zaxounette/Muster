from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from ...config import Settings
from ...status import StatusSource
from ..base import ConnectorError
from ..okta_hr import (
    DEFAULT_TERMINATION_ATTRIBUTE,
)
from ..plugin import (
    DIRECTORY,
    CapabilityInfo,
    MappingSpec,
    PluginSpec,
    Remedy,
    RemedyContext,
    ResponseContract,
)
from .client import OktaConnector, OktaServiceApp
from .config_checks import OKTA_FINDING_TYPES
from .events import push_choices


def _build(settings: Settings, _capabilities: Mapping[str, object]) -> OktaConnector:
    import muster.connectors.okta as _okta_pkg

    org_url = _okta_pkg.plugin_setting(settings, "okta_org_url")
    service_app = None
    key = (_okta_pkg.plugin_setting(settings, "okta_private_key") or "").strip()
    if key:
        # A5: the API service app wins over the API token.
        client_id = (_okta_pkg.plugin_setting(settings, "okta_client_id") or "").strip()
        if not client_id:
            raise ConnectorError("plugin 'okta' requires MUSTER_OKTA_CLIENT_ID with a private key")
        service_app = OktaServiceApp(
            org_url, client_id, key, (_okta_pkg.plugin_setting(settings, "okta_key_id") or "").strip()
        )
    return OktaConnector(
        org_url,
        _okta_pkg.plugin_setting(settings, "okta_token"),
        _okta_pkg.plugin_setting(settings, "okta_push_app_id"),
        _okta_pkg.plugin_setting(settings, "okta_push_apps"),
        leaver_watch_days=settings.leaver_watch_days,
        termination_attribute=_okta_pkg.plugin_setting(settings, "okta_termination_attribute"),
        service_app=service_app,
        dormant_credential_days=int(getattr(settings, "service_credential_dormant_days", 90)),
        max_credential_age_days=int(getattr(settings, "service_credential_max_age_days", 180)),
    )


# -- Fix steps (design critique, Next 10) ---------------------------------------

DIRECTORY_STEPS = {"idp_profile", "rule", "idp_group", "push"}


def admin_url(org_url: str) -> str | None:
    """https://acme.okta.com -> https://acme-admin.okta.com (Okta-hosted orgs only)."""
    host = org_url.removeprefix("https://").removeprefix("http://").strip("/").split("/")[0]
    label, _, rest = host.partition(".")
    if not label or not rest.startswith(("okta.", "oktapreview.", "okta-emea.")):
        return None  # a custom domain: no reliable admin URL
    if label.endswith("-admin"):
        return f"https://{host}"
    return f"https://{label}-admin.{rest}"


def remedy(context: RemedyContext) -> Remedy | None:
    """Okta owns the directory steps: profile, rule, group and Group Push."""
    if context.hop_kind not in DIRECTORY_STEPS:
        return None
    if context.kind == "unmanaged_account":
        return None  # the account is in the app, not in Okta: the type's fix says what to do
    admin = admin_url(getattr(context.settings, "okta_org_url", "") or "")
    if context.hop_kind == "push":
        return Remedy(
            steps=(
                "In Okta, open the affected app, then open the Push Groups tab.",
                "If the mapping shows an error, remove its cause. The error message says what it is. "
                "A push that failed, or that was turned off and on again, does not send the missed changes by itself.",
                "Select Push Now for the affected group.",
            ),
            console_url=f"{admin}/admin/apps/active" if admin else None,
            console_label="Open the applications in Okta",
        )
    if context.hop_kind == "rule":
        return Remedy(
            steps=(
                "In Okta, open Groups, then the Rules tab, and find the affected rule.",
                "Activate the rule, or correct its condition so that it matches the affected users.",
            ),
            console_url=f"{admin}/admin/groups" if admin else None,
            console_label="Open the groups in Okta",
        )
    if context.hop_kind == "idp_group":
        return Remedy(
            steps=(
                "In Okta, open the affected group and compare its members with the affected users.",
                "If a rule manages the group, correct the rule. Do not add users by hand to a group that a rule manages.",
            ),
            console_url=f"{admin}/admin/groups" if admin else None,
            console_label="Open the groups in Okta",
        )
    return Remedy(
        steps=(
            "In Okta, open the profile of each affected user.",
            "Activate the user, or correct the attribute that the baseline uses.",
        ),
        console_url=f"{admin}/admin/users" if admin else None,
        console_label="Open the people in Okta",
    )


CONTRACTS = (
    ResponseContract("users", lambda i: [json.loads(p.raw) for p in i.people() if p.raw], (
        ("id", True), ("status", True), ("profile.email", True), ("profile.firstName", True),
        ("profile.lastName", True), ("statusChanged", False), ("profile.department", False),
    )),
)


PLUGIN = PluginSpec(
    id="okta",
    idp_label="Okta",
    settings_defaults={"okta_org_url": "", "okta_token": "", "okta_push_app_id": "",
                       "okta_termination_attribute": DEFAULT_TERMINATION_ATTRIBUTE, "okta_push_apps": "",
                       "okta_client_id": "", "okta_private_key": "", "okta_key_id": ""},
    contracts=CONTRACTS,
    finding_types=OKTA_FINDING_TYPES,
    finding_catalog=str(Path(__file__).resolve().parent.parent.parent / "checks" / "okta"),
    live_preset=True,
    app_labels={"okta": "Okta"},
    setting_labels={"okta_org_url": "Org URL", "okta_token": "API token (read-only admin)", "okta_push_app_id": "Push app ID",
                    "okta_termination_attribute": "HR end date attribute",
                    "okta_push_apps": "Push app for each app (workspace=ID,slack=ID)",
                    "okta_private_key": "Service app private key (PEM)", "okta_client_id": "Service app client ID",
                    "okta_key_id": "Service app key ID"},
    remedy=remedy,
    mapping=MappingSpec(
        setting="okta_push_apps",
        title="Group Push: which Okta app pushes to each tool",
        help="Muster checks the push of each baseline group in the Okta app you choose here.",
        choices=push_choices,
    ),
    provides=frozenset({DIRECTORY}),
    requires_settings=("okta_org_url", "okta_token"),
    # A5: an API service app (private key JWT) instead of the API token.
    setting_alternatives=(("okta_token", "okta_private_key"),),
    secret_settings=("okta_token", "okta_private_key"),
    description="Okta directory: people, groups, Group Push status, rule status.",
    label="Okta",
    optional_settings=("okta_push_app_id", "okta_termination_attribute", "okta_push_apps",
                       "okta_client_id", "okta_key_id"),
    capabilities=(
        CapabilityInfo("directory", "People", "who is active and their attributes",
                       "API token or API service app with okta.*.read scopes (Read-only Admin for users/groups/apps/logs; "
                       "Organization Administrator for profile schema; Super Administrator for admin roles)"),
        CapabilityInfo("groups", "Groups and membership", "who Okta put in each group"),
        CapabilityInfo("rules", "Group rules", "whether the baseline rule is active"),
        CapabilityInfo("push_status", "Group Push mappings", "whether push to each tool is healthy",
                       "the Okta app for each tool (Group Push section)", optional=True),
        CapabilityInfo("changes", "System Log", "who changed a group, a push or a user, and when",
                       "read-only API token with System Log access", optional=True),
    ),
    factory=_build,
    status_sources=(
        StatusSource(app="okta", format="statuspage", url="https://status.okta.com/api/v2/summary.json"),
    ),
)
