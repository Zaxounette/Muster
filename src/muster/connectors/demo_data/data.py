"""In-memory world used by the skeleton and tests.

Mirrors the synthetic tenant from the mock dashboard so the API returns the
same story the UI tells. Replace with real connectors one at a time.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ...models import utcnow
from ..base import Person, PushMapping
from ..plugin import (
    ConfigIssue,
)


def settings_demo_data_leavers() -> bool:
    from ...config import settings

    return settings.demo_data_lifecycle


PEOPLE: tuple[Person, ...] = (
    Person("u-uhura", "Nyota Uhura", "nyota.uhura@acme.test", "active",
           {"department": "Support", "jobLevel": "L1", "region": "AMER", "workerType": "Employee"}),
    Person("u-sulu", "Hikaru Sulu", "hikaru.sulu@acme.test", "active",
           {"department": "Support", "jobLevel": "L1", "region": "AMER", "workerType": "Employee"}),
    Person("u-geordi", "Geordi La Forge", "geordi.laforge@acme.test", "active",
           {"department": "Engineering", "jobLevel": "L3", "region": "EMEA", "workerType": "Employee"}),
    Person("u-scotty", "Montgomery Scott", "montgomery.scott@acme.test", "active",
           {"department": "Engineering", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"}),
    Person("u-obrien", "Miles O'Brien", "miles.obrien@acme.test", "active",
           {"department": "Engineering", "jobLevel": "L3", "region": "AMER", "workerType": "Employee"}),
    Person("u-torres", "B'Elanna Torres", "belanna.torres@acme.test", "active",
           {"department": "Engineering", "jobLevel": "L5", "region": "APAC", "workerType": "Employee"}),
    Person("u-kira", "Kira Nerys", "kira.nerys@acme.test", "active",
           {"department": "Sales", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"}),
    Person("u-dax", "Jadzia Dax", "jadzia.dax@acme.test", "active",
           {"department": "Finance", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"}),
    Person("u-picard", "Jean-Luc Picard", "jeanluc.picard@acme.test", "active",
           {"department": "People Ops", "jobLevel": "L3", "region": "AMER", "workerType": "Employee"}),
    Person("u-seven", "Seven of Nine", "seven.ofnine@acme.test", "active",
           {"department": "Contractors", "jobLevel": "L1", "region": "APAC", "workerType": "Contractor"}),
    # Support hire wave: same start date as Uhura, all behind the same push.
    Person("u-chekov", "Pavel Chekov", "pavel.chekov@acme.test", "active",
           {"department": "Support", "jobLevel": "L1", "region": "AMER", "workerType": "Employee"}),
    Person("u-worf", "Worf Rozhenko", "worf.rozhenko@acme.test", "active",
           {"department": "Support", "jobLevel": "L1", "region": "AMER", "workerType": "Employee"}),
    Person("u-bashir", "Julian Bashir", "julian.bashir@acme.test", "active",
           {"department": "Support", "jobLevel": "L1", "region": "AMER", "workerType": "Employee"}),
    Person("u-troi", "Deanna Troi", "deanna.troi@acme.test", "active",
           {"department": "Finance", "jobLevel": "L2", "region": "AMER", "workerType": "Employee"}),
)

# Leavers, relative to process start. Okta keeps their profile attributes.
_NOW = utcnow()
LEAVERS: tuple[Person, ...] = (
    # Left 3 hours ago: Slack is not SCIM-managed, so the account is still active.
    Person("u-riker", "William Riker", "william.riker@acme.test", "deprovisioned",
           {"department": "Sales", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"},
           status_changed=_NOW - timedelta(hours=3)),
    # Left 20 minutes ago: the GCP group still lists her (removal in flight).
    Person("u-janeway", "Kathryn Janeway", "kathryn.janeway@acme.test", "deprovisioned",
           {"department": "Engineering", "jobLevel": "L2", "region": "AMER", "workerType": "Employee"},
           status_changed=_NOW - timedelta(minutes=20)),
    # Left 2 days ago: every access is gone.
    Person("u-sisko", "Benjamin Sisko", "benjamin.sisko@acme.test", "deprovisioned",
           {"department": "Finance", "jobLevel": "L3", "region": "AMER", "workerType": "Employee"},
           status_changed=_NOW - timedelta(days=2)),
)

# S4: HR end dates (lifecycle demo). Seven's contract ended two days ago and her
# account is still active. Sisko left in Sydney; Okta deactivated him on UTC
# time, 18 hours after the end of his last day.
HR_ATTRIBUTES: dict[str, dict[str, str]] = {
    "u-seven": {"terminationDate": (_NOW - timedelta(days=2)).date().isoformat(), "timezone": "Asia/Singapore"},
    "u-sisko": {"terminationDate": (_NOW - timedelta(days=2, hours=18)).replace(microsecond=0).isoformat() + "+00:00",
              "timezone": "Australia/Sydney"},
}


def hr_import_events(now: datetime) -> list[dict[str, Any]]:
    """Okta System Log import events for the synthetic HR app: a safeguard stop."""
    app = [{"type": "AppInstance", "id": "0oa-hr-demo", "displayName": "HR system (demo)"}]

    def event(kind: str, ago: timedelta, result: str = "SUCCESS") -> dict[str, Any]:
        return {"eventType": f"system.import.{kind}", "published": (now - ago).isoformat(timespec="seconds") + "Z",
                "outcome": {"result": result}, "target": app}

    return [event("start", timedelta(hours=30, minutes=5)), event("complete", timedelta(hours=30)),
            event("start", timedelta(hours=6)), event("roadblock", timedelta(hours=5, minutes=50), "DENY")]


# What each leaver still has downstream: (app, group) -> person ids.
LEAVER_ACCESS: dict[tuple[str, str], set[str]] = {
    ("slack", "sales-emea"): {"u-riker"},
    ("gcp", "eng-platform"): {"u-janeway"},
}
# Leavers whose Slack account no baseline covers and nobody deactivated.
SLACK_FORGOTTEN: set[str] = {"u-janeway"}
# Leavers that Okta still lists in an IdP group (inactive, but reactivation restores it).
LEAVER_IDP_GROUPS: dict[str, set[str]] = {"sales-emea": {"u-riker"}, "fin-analysts": {"u-crusher"}}

# Movers: active people whose attributes changed. Beverly moved from Engineering
# to Finance 2 hours ago. Okta moved her groups, but the Workspace group
# eng-platform still lists her (managed by hand there).
MOVERS: tuple[Person, ...] = (
    Person("u-crusher", "Beverly Crusher", "beverly.crusher@acme.test", "active",
           {"department": "Finance", "jobLevel": "L2", "region": "AMER", "workerType": "Employee"}),
)
# What the dev seed records as each mover's earlier access, and when they moved.
MOVER_BEFORE: dict[str, tuple[str, timedelta]] = {"u-crusher": ("eng-platform", timedelta(hours=2))}

IDP_GROUPS: dict[str, set[str]] = {
    "app-support-l1": {"u-uhura", "u-sulu", "u-chekov", "u-worf", "u-bashir"},
    "eng-platform": {"u-geordi", "u-scotty", "u-obrien", "u-torres"},
    "fin-analysts": {"u-dax", "u-troi"},
    "sales-emea": {"u-kira"},
    # Deanna (Finance) was added to people-ops by hand: no baseline expects her (S1).
    "people-ops": {"u-picard", "u-troi"},
    "contractors": {"u-seven"},
    "emea-oncall": {"u-geordi", "u-scotty", "u-dax", "u-kira"},
}

# Downstream membership that is actually present.
APP_GROUPS: dict[tuple[str, str], set[str]] = {
    ("workspace", "app-support-l1"): set(),          # push regressed, no replay
    ("workspace", "eng-platform"): {"u-geordi", "u-scotty", "u-torres", "u-crusher"},
    ("workspace", "people-ops"): {"u-picard"},
    ("workspace", "emea-oncall"): {"u-scotty", "u-dax", "u-kira"},  # Geordi never added
    ("gcp", "eng-platform"): {"u-scotty", "u-obrien", "u-torres"},
    ("gcp", "fin-analysts"): {"u-dax", "u-troi"},
    ("slack", "sales-emea"): set(),
    ("slack", "contractors"): set(),
}

PUSH: dict[str, PushMapping] = {
    "app-support-l1": PushMapping(
        "ok",
        "Group Push → Google Workspace · active again",
        "mapping turned on again; the error before did not send the missed members",
        "A reactivated mapping does not replay missed changes — Push Now is required.",
    ),
    "eng-platform": PushMapping(
        "ok",
        "Group Push → Google Workspace · healthy",
        "last success",
    ),
    "people-ops": PushMapping("ok", "Group Push → Google Workspace · healthy", "last success"),
    # No mapping attached: the group is changed outside Okta, so nothing replays.
    "emea-oncall": PushMapping(
        "ok",
        "Group Push → Google Workspace · not attached",
        "No mapping read for emea-oncall; group changed outside Okta",
    ),
}

RULES: dict[str, str] = {
    "support-l1": "active",
    "eng-platform": "active",
    "finance": "active",
    "sales-emea": "active",
    "people-ops": "active",
    "contractors": "active",
    "emea-oncall": "active",
}

# Per-person downstream defects. Anything absent is conformant.
DEFECTS: dict[tuple[str, str, str], dict[str, Any]] = {
    ("workspace", "app-support-l1", "u-uhura"): dict(
        status="drift",
        detail="Workspace group app-support-l1 · member missing",
        evidence="directory read · account active, membership missing",
        age=134, cause="systemic",
        note="The add landed in Okta but never reached Workspace; the mapping had been in ERROR.",
        expected="in group", actual="missing",
        # The push mapping is the root cause: reactivating does not replay.
        caused_by="push",
    ),
    **{
        ("workspace", "app-support-l1", person): dict(
            status="drift",
            detail="Workspace group app-support-l1 · member missing",
            evidence="directory read · account active, membership missing",
            age=age, cause="systemic",
            note="The add landed in Okta but never reached Workspace; the mapping had been in ERROR.",
            expected="in group", actual="missing",
            caused_by="push",
        )
        for person, age in (("u-chekov", 131), ("u-worf", 129), ("u-bashir", 126))
    },
    ("workspace", "app-support-l1", "u-sulu"): dict(
        status="warn",
        detail="Workspace group app-support-l1 · add in flight",
        evidence="directory read · 38m elapsed, inside the 60m window",
        age=38, cause=None,
        expected="in group", actual="propagating",
    ),
    ("workspace", "eng-platform", "u-obrien"): dict(
        status="drift",
        detail="Workspace group eng-platform · member changed outside Okta",
        evidence="audit event REMOVE_GROUP_MEMBER · actor admin@acme.test",
        age=310, cause="out-of-band",
        note="Edits made in the target app misalign with Okta; a reconcile is the only repair.",
        expected="in group", actual="removed",
    ),
    ("workspace", "emea-oncall", "u-geordi"): dict(
        status="drift",
        detail="Workspace group emea-oncall · Geordi missing",
        evidence="directory read · group changed outside Okta, no push mapping",
        age=95, cause="config",
        note="A group managed by hand drifts silently; attach a mapping or verify membership on a schedule.",
        expected="in group", actual="missing",
    ),
    ("gcp", "eng-platform", "u-geordi"): dict(
        stage="google_group",
        status="drift",
        detail="Google group eng-platform · Geordi missing after partial push",
        evidence="group read · push reported healthy",
        age=185, cause="systemic",
        expected="in group", actual="missing",
        # A silently partial push is the root cause of the missing membership.
        caused_by="push",
    ),
    ("gcp", "eng-platform", "u-scotty"): dict(
        stage="iam_binding",
        path="group",
        status="warn",
        detail="IAM role roles/container.developer · propagation in flight",
        evidence="policy read · 52m since grant",
        age=52, cause=None,
        expected="binding present", actual="propagating",
    ),
    ("gcp", "fin-analysts", "u-dax"): dict(
        stage="iam_binding",
        path="federation",
        status="drift",
        detail="Binding references fin-analysts-prod; Okta group renamed to fin-analysts on 11-09",
        evidence="policy read · group names must match the token exactly",
        age=362, cause="config",
        note="A rename silently breaks every member of the group.",
        expected="binding resolves", actual="name mismatch",
    ),
    ("gcp", "fin-analysts", "u-troi"): dict(
        stage="iam_binding",
        path="federation",
        status="drift",
        detail="Binding references fin-analysts-prod; Okta group renamed to fin-analysts on 11-09",
        evidence="policy read · group names must match the token exactly",
        age=362, cause="config",
        note="A rename silently breaks every member of the group.",
        expected="binding resolves", actual="name mismatch",
    ),
    ("slack", "sales-emea", "u-kira"): dict(
        stage="scim",
        status="drift",
        detail="Slack SCIM · 400 user not found (deleted downstream)",
        evidence="SCIM 400 on every retry since",
        age=41, cause="systemic",
        note="One deleted downstream user can break a whole group push.",
        expected="in workspace", actual="user not found",
    ),
}


# The synthetic tenant emulates Okta and Google Workspace: it reports their
# finding-type ids (the words are in the catalogs) and imports no connector.
DEMO_DATA_FINDING_TYPES = ("custom_type_attribute", "mapping_group_expression", "group_external_members",
                      "group_self_join", "gmail_delegate_risk", "import_safeguard_stop", "active_after_termination",
                      "termination_lag", "joiner_stuck_staged", "premature_access", "suspended_split_brain",
                      "active_after_contract_end", "inactive_admin_role", "break_glass_no_2sv",
                      "cloud_identity_fallback", "suspended_in_privileged_group",
                      "workspace_ou_mismatch", "workspace_license_missing",
                      "suspended_holds_license", "hidden_gal_unmanaged",
                      "admin_waiver_stale_after_move", "direct_app_assignment", "waived_leaver_excess_access",
                      "app_owner_left", "sa_key_creator_left", "app_deactivation_off",
                      "rule_excluded_person", "oauth_token_leaver", "oauth_high_privilege_grant",
                      "app_user_sync_error", "provisioning_admin_broken", "orphaned_api_token",
                      "unknown_inbound_idp", "dormant_active_account", "dormant_service_credential",
                      "gcp_broad_sa_impersonation", "gcp_external_iam_principal",
                      "gcp_public_iam_binding", "gcp_default_sa_privileged",
                      "gcp_custom_role_escalation", "gcp_primitive_owner_editor_binding",
                      "workspace_sheet_iam_risk", "gcp_sa_resource_iam_risk", "gcp_bigquery_dataset_iam_risk",
                      "gcp_domain_wide_iam_binding", "gcp_broad_principalset_wildcard")
_GOOGLE_CODES = {
    "group_external_members", "group_self_join", "gmail_delegate_risk",
    "oauth_token_leaver", "oauth_high_privilege_grant",
    "inactive_admin_role", "break_glass_no_2sv", "cloud_identity_fallback", "suspended_in_privileged_group",
    "workspace_ou_mismatch", "workspace_license_missing", "suspended_holds_license", "hidden_gal_unmanaged",
    "provisioning_admin_broken", "waived_leaver_excess_access", "workspace_sheet_iam_risk",
}
_SLACK_CODES = {"app_owner_left"}
_GCP_CODES = {
    "sa_key_creator_left", "api_key_creator_left", "dormant_service_credential",
    "gcp_broad_sa_impersonation", "gcp_external_iam_principal", "gcp_public_iam_binding",
    "gcp_default_sa_privileged", "gcp_custom_role_escalation", "gcp_primitive_owner_editor_binding",
    "gcp_sa_resource_iam_risk", "gcp_bigquery_dataset_iam_risk",
    "gcp_domain_wide_iam_binding", "gcp_broad_principalset_wildcard",
}


def _issue(code: str, subject: str, item: str, *, step_kind: str | None = None,
           people: tuple[str, ...] = (), raw: str | None = None) -> ConfigIssue:
    return ConfigIssue(code=code, subject=subject, step_kind=step_kind, people=people, raw=raw,
                       item=item, app="workspace" if code in _GOOGLE_CODES else "slack" if code in _SLACK_CODES
                       else "gcp" if code in _GCP_CODES else "idp")


