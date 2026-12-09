"""In-memory world used by the skeleton and tests.

Mirrors the synthetic tenant from the mock dashboard so the API returns the
same story the UI tells. Replace with real connectors one at a time.
"""

from __future__ import annotations

from dataclasses import replace

from ...models import utcnow
from ...spec import GrantTarget
from ..base import Observation, Person, PushMapping, Stage, raw_json
from ..demo_data_responses import okta_push_mapping, okta_user, stage_raw
from ..plugin import (
    Account,
    ConfigAuditContext,
    ConfigIssue,
    attribute_pairs,
)
from .data import (
    APP_GROUPS,
    DEFECTS,
    HR_ATTRIBUTES,
    IDP_GROUPS,
    LEAVER_ACCESS,
    LEAVER_IDP_GROUPS,
    LEAVERS,
    MOVERS,
    PEOPLE,
    PUSH,
    RULES,
    SLACK_FORGOTTEN,
    _issue,
    hr_import_events,
    settings_demo_data_leavers,
)


class DemoDataWorld:
    """Deterministic read-only world for local development."""

    def __init__(self, leavers: bool | None = None) -> None:
        # Leavers are on for the development tenant; most tests turn them off
        # (MUSTER_DEMO_DATA_LIFECYCLE=false) so their counts stay about joiners.
        self._leavers = settings_demo_data_leavers() if leavers is None else leavers
        people = PEOPLE + (LEAVERS + MOVERS if self._leavers else ())
        if self._leavers:
            people = tuple(replace(p, attributes={**p.attributes, **HR_ATTRIBUTES[p.id]}) if p.id in HR_ATTRIBUTES
                           else p for p in people)
        self._people = {p.id: p for p in people}

    def supported_apps(self) -> set[str]:
        return {"workspace", "slack", "gcp"}

    def people(self) -> list[Person]:
        # S7 (lifecycle demo): Picard (People Ops) is an admin in the IdP.
        return [replace(p, raw=okta_user(p), privilege="Super Administrator" if self._leavers and p.id == "u-picard" else None)
                for p in self._people.values()]

    def account_sources(self) -> list[tuple[str, DemoDataWorld]]:
        return [("demo_data", self)]

    def directory_source(self) -> str:
        return "demo_data"

    def person_groups(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        groups = {g: set(m) for g, m in IDP_GROUPS.items()}
        if self._leavers:
            for g, m in LEAVER_IDP_GROUPS.items():
                groups.setdefault(g, set()).update(m)
        for group, members in groups.items():
            for pid in members:
                out.setdefault(pid, []).append(group)
        return out

    def accounts(self) -> list[Account]:
        """Workspace and Slack accounts for the people directory.

        Every person has both. A leaver's Workspace account is suspended; the
        Slack account stays active where the exit has not reached Slack (Riker
        through a baseline, Janeway outside any baseline). With the lifecycle
        demo on, two accounts are not in the IdP: a Slack guest and a shared
        mailbox.
        """
        out: list[Account] = []
        slack_kept = {pid for (app, _), ids in LEAVER_ACCESS.items() if app == "slack" for pid in ids}
        slack_kept |= SLACK_FORGOTTEN if self._leavers else set()
        ws_groups: dict[str, list[str]] = {}
        for (app, group), members in APP_GROUPS.items():
            if app == "workspace":
                for pid in members:
                    ws_groups.setdefault(pid, []).append(f"{group}@acme.test")
        tz = {"EMEA": "Europe/Berlin", "AMER": "America/New_York", "APAC": "Asia/Singapore"}
        for p in self._people.values():
            active = p.status == "active"
            local = p.email.split("@")[0]
            dept = str(p.attributes.get("department") or "")
            out.append(Account(
                "workspace", f"ws-{p.id}", p.email, p.name, "active" if active else "suspended",
                raw_json({"kind": "admin#directory#user", "primaryEmail": p.email, "suspended": not active}),
                attributes=attribute_pairs({
                    "Org unit": f"/{dept}" if dept else "/", "Department": dept,
                    "Admin": p.id == "u-picard", "2-step verification on": p.id not in {"u-seven", "u-worf"},
                    "2-step verification enforced": True, "Created": "2024-03-04T09:00:00.000Z",
                    "Last sign-in": "2026-11-14T08:12:00.000Z" if active else "2026-11-13T17:40:00.000Z",
                    "Suspended": not active,
                }),
                groups=tuple(sorted(ws_groups.get(p.id, []))),
                privilege="super admin" if self._leavers and p.id == "u-picard" and active else None,
            ))
            slack_active = active or p.id in slack_kept
            on_call = p.id in IDP_GROUPS.get("emea-oncall", set())
            out.append(Account(
                "slack", f"U{local.upper().replace('.', '')[:9]}", p.email, p.name,
                "active" if slack_active else "deactivated",
                raw_json({"id": f"U{local.upper()}", "deleted": not slack_active,
                          "profile": {"email": p.email, "real_name": p.name}}),
                attributes=attribute_pairs({
                    "Title": f"{dept} · {p.attributes.get('jobLevel', '')}".strip(" ·"),
                    "Time zone": tz.get(str(p.attributes.get("region")), "UTC"),
                    "Admin": p.id == "u-picard", "Owner": False,
                    "Guest": p.attributes.get("workerType") == "Contractor",
                    # No 2FA: Slack returns has_2fa to admins only, never to a bot
                    # token (seen on a real tenant, 2026-11-15).
                    "Deactivated": not slack_active,
                }),
                groups=tuple(["@emea-oncall"] if on_call else []) + (("@all-staff",) if slack_active else ()),
                privilege="admin" if self._leavers and p.id == "u-picard" and slack_active else None,
            ))
        if self._leavers:
            out.append(Account(
                "slack", "UQUARK", "quark.ferengi@partner.test", "Quark Ferengi", "active",
                raw_json({"id": "UQUARK", "is_restricted": True,
                          "profile": {"email": "quark.ferengi@partner.test", "real_name": "Quark Ferengi"}}),
                attributes=attribute_pairs({"Title": "Partner agency", "Guest": True, "Time zone": "Europe/London"}),
                groups=("@all-staff",),
            ))
            # S6: Bashir's Slack account kept his old email (the join breaks), and
            # Worf has a second Slack account with his email in other letter case.
            out.append(Account(
                "slack", "UBASHIROLD", "julian.b@acme.test", "Julian Bashir", "active",
                raw_json({"id": "UBASHIROLD", "profile": {"email": "julian.b@acme.test", "real_name": "Julian Bashir"}}),
                attributes=attribute_pairs({"Title": "Support · L1", "Guest": False}),
                groups=("@all-staff",),
            ))
            out.append(Account(
                "slack", "UWORF2", "Worf.Rozhenko@acme.test", "Worf R.", "active",
                raw_json({"id": "UWORF2", "profile": {"email": "Worf.Rozhenko@acme.test", "real_name": "Worf R."}}),
                attributes=attribute_pairs({"Title": "Support · L1", "Guest": False}),
                groups=("@all-staff",),
            ))
            out.append(Account(
                "workspace", "ws-shared-finance", "finance-shared@acme.test", "Finance shared mailbox", "active",
                raw_json({"primaryEmail": "finance-shared@acme.test", "suspended": False}),
                attributes=attribute_pairs({"Org unit": "/Shared", "2-step verification on": False}),
                groups=("fin-analysts@acme.test",),
            ))
        return out

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        """The synthetic tenant's silent configuration failures (S1, S2), as finding types."""
        issues: list[ConfigIssue] = []
        if "region" in context.attributes:
            issues.append(_issue(
                "custom_type_attribute", "user type Contractor", "no region (read by emea-oncall, sales-emea)",
                people=("u-seven",),
                raw=raw_json({"type": {"name": "contractor", "displayName": "Contractor"}, "missing": ["region"]})))
        issues.append(_issue(
            "mapping_group_expression", "mapping Okta to Slack", "properties: title",
            raw=raw_json({"properties": {"title": {"expression": 'isMemberOfGroupName("eng-platform") ? "Engineer" : "Staff"'}}})))
        google = {g for app, path, g in context.grants if app == "workspace" or (app == "gcp" and path != "federation")}
        if "eng-platform" in google:
            issues.append(_issue(
                "group_external_members", "elim.garak@partner.example", "in eng-platform@acme.test · the group has a GCP binding · Google classifies the group as "
                "external (since Q2 2026); adding more external members fails",
                raw=raw_json({"group": "eng-platform@acme.test",
                              "member": {"email": "elim.garak@partner.example", "type": "USER", "role": "MEMBER"}})))
        if "emea-oncall" in google:
            issues.append(_issue(
                "group_self_join", "emea-oncall@acme.test", "whoCanJoin ALL_IN_DOMAIN_CAN_JOIN",
                raw=raw_json({"email": "emea-oncall@acme.test", "whoCanJoin": "ALL_IN_DOMAIN_CAN_JOIN",
                              "allowExternalMembers": "false"})))
        if "eng-platform" in google:
            issues.append(_issue(
                "group_unexpected_owner", "khan.noonien@acme.test",
                "holds OWNER role in eng-platform@acme.test · the group has a GCP binding",
                raw=raw_json({"group": "eng-platform@acme.test",
                              "member": {"email": "khan.noonien@acme.test", "type": "USER", "role": "OWNER"}})))
        if "contractors" in google:
            issues.append(_issue(
                "group_is_dynamic", "contractors@acme.test",
                "is a Google Dynamic Group; Okta Group Push cannot manage membership",
                raw=raw_json({
                    "name": "groups/01dyn-contractors",
                    "groupKey": {"id": "contractors@acme.test"},
                    "labels": {"cloudidentity.googleapis.com/groups.dynamic": ""},
                    "dynamicGroupMetadata": {"queries": [{"query": "user.organizations.exists(org, org.title == 'Contractor')"}]},
                })))
        if "support-l1" in google:
            issues.append(_issue(
                "group_contains_org_wide", "support-l1@acme.test",
                "contains all-users CUSTOMER member through all-staff",
                raw=raw_json({
                    "group": "support-l1@acme.test",
                    "path": ["all-staff@acme.test"],
                    "member": {"id": "C01acme", "type": "CUSTOMER", "role": "MEMBER"},
                })))
        if self._leavers:
            issues.append(_issue(
                "gmail_delegate_risk",
                "benjamin.sisko@acme.test -> billing@acme.test",
                "deactivated in the identity provider · path billing@acme.test -> finance-delegates@acme.test -> benjamin.sisko@acme.test",
                people=("u-sisko",),
                raw=raw_json({
                    "mailbox": "billing@acme.test",
                    "delegate": {"delegateEmail": "finance-delegates@acme.test", "verificationStatus": "accepted"},
                    "group": "finance-delegates@acme.test",
                    "path": "billing@acme.test -> finance-delegates@acme.test -> benjamin.sisko@acme.test",
                    "resolved_members": ["benjamin.sisko@acme.test", "kira.nerys@acme.test"],
                }),
            ))
            issues.append(_issue(
                "gmail_forwarding_leaver",
                "seven.ofnine@acme.test -> seven.personal@gmail.test",
                "deactivated or unmanaged in the identity provider · auto-forwarding enabled (leaveInInbox)",
                people=("u-seven",),
                raw=raw_json({
                    "mailbox": "seven.ofnine@acme.test",
                    "auto_forwarding": {"enabled": True, "emailAddress": "seven.personal@gmail.test", "disposition": "leaveInInbox"},
                    "forwarding_addresses": [{"forwardingEmail": "seven.personal@gmail.test", "verificationStatus": "accepted"}],
                }),
            ))
            issues.append(_issue(
                "calendar_delegate_risk",
                "benjamin.sisko@acme.test -> exec@acme.test",
                "deactivated or unmanaged in the identity provider · writer ACL · path exec@acme.test -> benjamin.sisko@acme.test",
                people=("u-sisko",),
                raw=raw_json({
                    "calendar": "exec@acme.test",
                    "acl": {"scope": {"type": "user", "value": "benjamin.sisko@acme.test"}, "role": "writer"},
                    "path": "exec@acme.test -> benjamin.sisko@acme.test",
                }),
            ))
            issues.append(_issue(
                "shared_drive_direct_leaver",
                "seven.ofnine@acme.test -> Finance Close",
                "deactivated or unmanaged in the identity provider · direct organizer on Shared Drive Finance Close",
                people=("u-seven",),
                raw=raw_json({
                    "drive": {"id": "0AD-finance", "name": "Finance Close"},
                    "permission": {"id": "p-seven", "type": "user", "role": "organizer", "emailAddress": "seven.ofnine@acme.test"},
                }),
            ))
            issues.append(_issue(
                "workspace_sheet_iam_risk",
                "benjamin.sisko@acme.test -> Q4 Board Pack",
                "deactivated or unmanaged in the identity provider · writer via group finance-viewers@acme.test · "
                "path Q4 Board Pack -> finance-viewers@acme.test -> benjamin.sisko@acme.test",
                people=("u-sisko",),
                raw=raw_json({
                    "sheet": {"id": "1SheetQ4", "name": "Q4 Board Pack",
                              "mimeType": "application/vnd.google-apps.spreadsheet"},
                    "permission": {"type": "group", "role": "writer", "emailAddress": "finance-viewers@acme.test"},
                    "group": "finance-viewers@acme.test",
                    "path": "Q4 Board Pack -> finance-viewers@acme.test -> benjamin.sisko@acme.test",
                }),
            ))
            issues.append(_issue(
                "rehire_inherited_access",
                "workspace account kira.nerys@acme.test",
                "IdP account created 180d after Google Workspace account; retains non-baseline groups: legacy-finance@acme.test",
                people=("u-kira",),
                raw=raw_json({
                    "email": "kira.nerys@acme.test",
                    "app": "workspace",
                    "non_baseline_groups": ["legacy-finance@acme.test"],
                }),
            ))
            issues.append(_issue(
                "gcp_deleted_iam_tombstone",
                "deleted:user:former.eng@acme.test?uid=111 · roles/viewer on projects/prod-core",
                "role roles/viewer on projects/prod-core",
                raw=raw_json({
                    "resource": "//cloudresourcemanager.googleapis.com/projects/prod-core",
                    "role": "roles/viewer",
                    "member": "deleted:user:former.eng@acme.test?uid=111",
                }),
            ))
            issues.append(_issue(
                "slack_guest_no_expiration",
                "vendor.guest@partner.example",
                "active multi-channel guest has no guest_expiration_ts",
                raw=raw_json({"id": "U-GUEST-1", "is_restricted": True, "profile": {"email": "vendor.guest@partner.example"}}),
            ))
            issues.append(_issue(
                "slack_guest_past_expiration",
                "expired.guest@partner.example",
                "active single-channel guest expired at 1700000000",
                raw=raw_json({"id": "U-GUEST-2", "is_ultra_restricted": True, "profile": {"email": "expired.guest@partner.example", "guest_expiration_ts": 1700000000}}),
            ))
            issues.append(_issue(
                "slack_guest_orphaned_sponsor",
                "orphan.guest@partner.example",
                "active single-channel guest invited by benjamin.sisko@acme.test: sponsor deactivated in Slack",
                people=("u-sisko",),
                raw=raw_json({"guest": {"id": "U-GUEST-3"}, "sponsor_id": "U-SISKO"}),
            ))
            issues.append(_issue(
                "slack_inactive_admin_role",
                "benjamin.sisko@acme.test",
                "deactivated Slack account still holds admin flag(s)",
                people=("u-sisko",),
                raw=raw_json({"id": "U-SISKO", "deleted": True, "is_admin": True, "profile": {"email": "benjamin.sisko@acme.test"}}),
            ))
            issues.append(_issue(
                "slack_primary_owner_unmanaged",
                "founder@acme.test",
                "Slack primary owner is missing or inactive in the identity provider",
                raw=raw_json({"id": "U-PRIMARY", "deleted": False, "is_primary_owner": True, "profile": {"email": "founder@acme.test"}}),
            ))
            issues.append(_issue(
                "slack_guest_in_usergroup",
                "vendor.guest@partner.example in @eng-oncall",
                "active multi-channel guest is a member of baseline Slack user group @eng-oncall",
                raw=raw_json({
                    "usergroup": {"id": "S-ENG", "handle": "eng-oncall", "users": ["U-GUEST-1"]},
                    "guest": {"id": "U-GUEST-1", "is_restricted": True, "profile": {"email": "vendor.guest@partner.example"}},
                }),
            ))
            issues.append(_issue(
                "unapproved_wide_oauth_grant",
                "Unverified Mail Exporter (kira.nerys@acme.test)",
                "active user holds unapproved wide OAuth grant · client 999888777.apps.googleusercontent.com · scopes: mail.google.com",
                people=("u-kira",),
                raw=raw_json({
                    "user": "kira.nerys@acme.test",
                    "token": {
                        "clientId": "999888777.apps.googleusercontent.com",
                        "displayText": "Unverified Mail Exporter",
                        "scopes": ["https://mail.google.com/"],
                    },
                }),
            ))
            issues.append(_issue(
                "gcp_wif_unrestricted_provider",
                "locations/global/workforcePools/okta-prod/providers/okta-oidc (workforce pool okta-prod)",
                "Muster cannot prove this federated GCP role is limited to baseline users — root cause: empty attributeCondition on workforce pool okta-prod provider okta-oidc",
                raw=raw_json({
                    "name": "locations/global/workforcePools/okta-prod/providers/okta-oidc",
                    "state": "ACTIVE",
                    "attributeCondition": "",
                }),
            ))
            issues.append(_issue(
                "gcp_hmac_key_leaver_or_aged",
                "benjamin.sisko@acme.test · prod-data",
                "active GCS HMAC key GOOG1E... is 240d old and owned by inactive user benjamin.sisko@acme.test",
                people=("u-sisko",),
                raw=raw_json({
                    "accessId": "GOOG1E12345",
                    "serviceAccountEmail": "benjamin.sisko@acme.test",
                    "state": "ACTIVE",
                    "projectId": "prod-data",
                }),
            ))
            issues.append(_issue(
                "gcp_project_ssh_metadata_key",
                "benjamin.sisko · prod-data",
                "project-wide Compute ssh-keys entry for benjamin.sisko bypasses IAM and persists after offboarding",
                people=("u-sisko",),
                raw=raw_json({
                    "project": "prod-data",
                    "metadata_key": "ssh-keys",
                    "entry": "benjamin.sisko:ssh-rsa AAAAB3Nza...",
                }),
            ))
            issues.append(_issue(
                "gcp_bucket_iam_risk",
                "benjamin.sisko@acme.test via legacy-bucket-readers@acme.test · gs://acme-prod-backups",
                "path acme-prod-backups -> legacy-bucket-readers@acme.test -> benjamin.sisko@acme.test (roles/storage.objectViewer): member is not active in the identity provider",
                people=("u-sisko",),
                raw=raw_json({
                    "project": "prod-data",
                    "bucket": "acme-prod-backups",
                    "role": "roles/storage.objectViewer",
                    "member": "group:legacy-bucket-readers@acme.test",
                    "path": "acme-prod-backups -> legacy-bucket-readers@acme.test -> benjamin.sisko@acme.test",
                }),
            ))
        # #216: Okta group push, APP_GROUP, and group priority traps.
        issues.append(_issue(
            "group_push_and_assign_conflict",
            "Google Workspace · sales-emea",
            "group is both assigned to the app and pushed via Group Push",
            raw=raw_json({"app": "Google Workspace", "group_id": "00g-sales-emea", "group_name": "sales-emea"}),
        ))
        if "contractors" in {g for _app, _path, g in context.grants}:
            issues.append(_issue(
                "baseline_group_app_mastered",
                "contractors",
                "group type is APP_GROUP; Okta group rules cannot manage its membership",
                raw=raw_json({"id": "00g-contractors", "type": "APP_GROUP", "profile": {"name": "contractors"}}),
            ))
        issues.append(_issue(
            "app_group_priority_conflict",
            "Google Workspace · beverly.crusher@acme.test",
            "conflicting orgUnitPath across eng-platform, support-l1; priority eng-platform wins",
            people=("u-crusher",),
            raw=raw_json({
                "app": "Google Workspace",
                "user": "beverly.crusher@acme.test",
                "conflicts": ["orgUnitPath"],
                "groups": [
                    {"id": "00g-eng", "name": "eng-platform", "priority": 1, "profile": {"orgUnitPath": "/Engineering"}},
                    {"id": "00g-sup", "name": "support-l1", "priority": 2, "profile": {"orgUnitPath": "/Support"}},
                ],
            }),
        ))
        if self._leavers:
            # S4: HR import health (lifecycle demo), as Okta reports it.
            issues.append(_issue(
                "import_safeguard_stop", "app HR system (demo)",
                "stopped 5 hours ago by an import safeguard; last successful import 30 hours ago",
                raw=raw_json({"app": {"id": "0oa-hr-demo", "name": "HR system (demo)"},
                              "events": hr_import_events(utcnow())})))
            issues.append(_issue(
                "active_after_termination", "seven.ofnine@acme.test",
                f"end date {HR_ATTRIBUTES['u-seven']['terminationDate']} (Asia/Singapore); still active 2 days after it",
                people=("u-seven",), raw=raw_json(HR_ATTRIBUTES["u-seven"])))
            issues.append(_issue(
                "termination_lag", "benjamin.sisko@acme.test",
                f"end date {HR_ATTRIBUTES['u-sisko']['terminationDate']} (Australia/Sydney); deactivated 18 hours after it",
                people=("u-sisko",), raw=raw_json(HR_ATTRIBUTES["u-sisko"])))
            issues.append(_issue(
                "suspended_split_brain", "benjamin.sisko@acme.test",
                "active in workspace while suspended in Okta",
                people=("u-sisko",), raw=raw_json({"status": "suspended", "active_apps": ["workspace"]})))
            issues.append(_issue(
                "inactive_admin_role", "benjamin.sisko@acme.test",
                "suspended in Workspace; still holds Delegated Admin",
                people=("u-sisko",), raw=raw_json({"primaryEmail": "benjamin.sisko@acme.test", "suspended": True})))
            issues.append(_issue(
                "break_glass_no_2sv", "breakglass@acme.test",
                "Workspace Super Admin has 2-step verification off",
                raw=raw_json({"primaryEmail": "breakglass@acme.test", "isAdmin": True, "isEnrolledIn2Sv": False})))
            issues.append(_issue(
                "cloud_identity_fallback", "ex.contractor@acme.test",
                "active in Workspace while not active in Okta (retains Cloud Identity / GCP / Group access)",
                raw=raw_json({"primaryEmail": "ex.contractor@acme.test", "suspended": False})))
            issues.append(_issue(
                "suspended_in_privileged_group", "benjamin.sisko@acme.test",
                "suspended in Workspace; still in eng-platform@acme.test",
                people=("u-sisko",), raw=raw_json({"group": "eng-platform@acme.test", "suspended": True})))
            issues.append(_issue(
                "workspace_ou_mismatch", "kira.nerys@acme.test",
                "orgUnitPath /Contractors != expected /Engineering (group eng-platform@acme.test)",
                people=("u-kira",), raw=raw_json({"orgUnitPath": "/Contractors", "expected_ou": "/Engineering"})))
            issues.append(_issue(
                "workspace_license_missing", "kira.nerys@acme.test",
                "active baseline user has no Workspace license assigned",
                people=("u-kira",), raw=raw_json({"primaryEmail": "kira.nerys@acme.test", "licenses": []})))
            issues.append(_issue(
                "suspended_holds_license", "benjamin.sisko@acme.test",
                "suspended user still holds Workspace license (Google Workspace Enterprise)",
                people=("u-sisko",), raw=raw_json({"primaryEmail": "benjamin.sisko@acme.test", "suspended": True})))
            issues.append(_issue(
                "hidden_gal_unmanaged", "ghost.admin@acme.test",
                "active unmanaged or leaver account is hidden from the Global Address List",
                raw=raw_json({"primaryEmail": "ghost.admin@acme.test", "includeInGlobalAddressList": False})))
            issues.append(_issue(
                "admin_waiver_stale_after_move", "kira.nerys@acme.test",
                "waiver 'On-call admin' granted with department Engineering -> now Sales",
                people=("u-kira",), raw=raw_json({"snapshot": {"department": "Engineering"}, "current": {"department": "Sales"}})))
            issues.append(_issue(
                "direct_app_assignment", "kira.nerys@acme.test",
                "direct (scope=USER) assignment on Okta app 0oa-ws survives role/department moves",
                people=("u-kira",), raw=raw_json({"scope": "USER", "id": "u-kira"})))
            issues.append(_issue(
                "waived_leaver_excess_access", "benjamin.sisko@acme.test",
                "waived leaver still holds 1 group, Delegated Admin",
                people=("u-sisko",), raw=raw_json({"email": "benjamin.sisko@acme.test", "groups": ["eng-platform"]})))
            # #236: dormant active account outside baselines.
            issues.append(_issue(
                "dormant_active_account", "idp account svc-legacy-test@acme.test",
                "never signed in; created 2024-03-04 (>90 days ago)",
                step_kind="idp_profile",
                raw=raw_json({"id": "u-legacy-test", "email": "svc-legacy-test@acme.test",
                              "status": "ACTIVE", "created": "2024-03-04T09:00:00.000Z", "lastLogin": None})))
            # #248: GCP IAM binding open to allUsers / allAuthenticatedUsers past baselines.
            issues.append(_issue(
                "gcp_public_iam_binding",
                "allAuthenticatedUsers · roles/viewer on projects/acme-shared-data",
                "role roles/viewer on projects/acme-shared-data",
                raw=raw_json({
                    "resource": "//cloudresourcemanager.googleapis.com/projects/acme-shared-data",
                    "role": "roles/viewer",
                    "member": "allAuthenticatedUsers",
                    "binding": {"role": "roles/viewer", "members": ["allAuthenticatedUsers"]},
                }),
            ))
            # S8: an app that Sisko added is still on; his Slack account is deactivated.
            issues.append(_issue(
                "app_owner_left", "app Expense reports (demo)",
                "added by benjamin.sisko@acme.test, whose Slack account is deactivated",
                raw=raw_json({"log": {"app_id": "A0EXPENSE", "app_type": "Expense reports (demo)",
                                      "change_type": "added", "user_id": "UBENJAMINS"},
                              "user": {"id": "UBENJAMINS", "deleted": True}})))
            # S10: Okta provisions Slack but does not deactivate (why Riker keeps Slack).
            issues.append(_issue(
                "app_deactivation_off", "app Slack", "Okta provisions users to the app, but Deactivate Users is off",
                raw=raw_json({"app": {"name": "slack", "label": "Slack"}, "feature": {
                    "name": "USER_PROVISIONING", "status": "ENABLED", "capabilities": {
                        "create": {"lifecycleCreate": {"status": "ENABLED"}},
                        "update": {"lifecycleDeactivate": {"status": "DISABLED"}}}}})))
            # A2: an admin removed Crusher by hand from eng-platform during her move,
            # so the rule for eng-platform excludes her (and never adds her back).
            if "eng-platform" in context.groups:
                issues.append(_issue(
                    "rule_excluded_person", "beverly.crusher@acme.test",
                    "excluded from rule eng-platform, which fills eng-platform; the rule does not add them back",
                    step_kind="rule", people=("u-crusher",),
                    raw=raw_json({"rule": {"id": "0pr-eng-platform", "name": "eng-platform", "status": "ACTIVE",
                                           "conditions": {"people": {"users": {"exclude": ["u-crusher"]}}}},
                                  "excluded": "u-crusher"})))
            # S9: a service account key that Janeway made is still valid.
            issues.append(_issue(
                "sa_key_creator_left", "key ci-deployer@acme-prod.iam.gserviceaccount.com · 3f2a9c1d",
                "in acme-prod; made by kathryn.janeway@acme.test, who is not an active person",
                raw=raw_json({"project": "acme-prod", "creator": "kathryn.janeway@acme.test",
                              "key": {"name": "projects/acme-prod/serviceAccounts/ci-deployer@acme-prod"
                                              ".iam.gserviceaccount.com/keys/3f2a9c1d7e", "keyType": "USER_MANAGED"}})))
            # #209: active OAuth token on a leaver account, and orphaned wide-scope DWD grant.
            issues.append(_issue(
                "oauth_token_leaver", "kathryn.janeway@acme.test",
                "1 active OAuth grant (Zoom) on suspended account",
                raw=raw_json({"user": "kathryn.janeway@acme.test", "status": "suspended",
                              "tokens": [{"clientId": "zoom-oauth-client", "displayText": "Zoom",
                                          "scopes": ["https://www.googleapis.com/auth/calendar"]}]})))
            issues.append(_issue(
                "oauth_high_privilege_grant", "Legacy Mail Sync (10884422-legacy-dwd)",
                "authorizing owner kathryn.janeway@acme.test is not active · scopes: mail.google.com, drive",
                raw=raw_json({"clientId": "10884422-legacy-dwd", "displayText": "Legacy Mail Sync",
                              "owner": "kathryn.janeway@acme.test",
                              "scopes": ["https://mail.google.com/", "https://www.googleapis.com/auth/drive"]})))
            # #215: Okta app user sync error and broken provisioning admin SPOF.
            issues.append(_issue(
                "app_user_sync_error", "kira.nerys@acme.test (workspace)",
                "OUT_OF_SYNC: Google Workspace license quota exceeded",
                step_kind="push",
                raw=raw_json({"app": "workspace", "id": "u-kira", "syncState": "OUT_OF_SYNC",
                              "statusMessage": "Google Workspace license quota exceeded"})))
            issues.append(_issue(
                "provisioning_admin_broken", "okta-sync-admin@acme.test",
                "provisioning admin account is suspended in Workspace",
                step_kind="push",
                raw=raw_json({"primaryEmail": "okta-sync-admin@acme.test", "suspended": True})))
            # #220: orphaned Okta SSWS API token.
            issues.append(_issue(
                "orphaned_api_token", "Legacy SCIM Sync Token",
                "creator kathryn.janeway@acme.test is suspended",
                step_kind="idp_profile",
                raw=raw_json({"token": {"id": "00T-legacy-1", "name": "Legacy SCIM Sync Token",
                                        "userId": "u-janeway"}, "user": {"id": "u-janeway", "status": "suspended"}})))
            # #234: active inbound Identity Provider in Okta.
            issues.append(_issue(
                "unknown_inbound_idp", "External Partner SAML IdP",
                "active SAML2 inbound Identity Provider",
                step_kind="idp_profile",
                raw=raw_json({"id": "0oa-idp-1", "name": "External Partner SAML IdP",
                              "type": "SAML2", "status": "ACTIVE"})))
            # #235: dormant or unrotated service credential.
            issues.append(_issue(
                "dormant_service_credential", "key ci-deploy@acme-prod.iam.gserviceaccount.com · k-old-1",
                "in acme-prod; user-managed key is 240d old (over 180d)",
                step_kind="app_state",
                raw=raw_json({"project": "acme-prod", "key": {
                    "name": "projects/acme-prod/serviceAccounts/ci-deploy@acme-prod.iam.gserviceaccount.com/keys/k-old-1",
                    "keyType": "USER_MANAGED",
                }})))
            # #247: broad GCP SA impersonation and external-domain IAM principal.
            issues.append(_issue(
                "gcp_broad_sa_impersonation", "user:beverly.crusher@acme.test · roles/iam.serviceAccountTokenCreator on projects/acme-prod",
                "broad service account impersonation role roles/iam.serviceAccountTokenCreator on projects/acme-prod",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/iam.serviceAccountTokenCreator", "member": "user:beverly.crusher@acme.test"})))
            issues.append(_issue(
                "gcp_external_iam_principal", "user:contractor@partner.test · roles/viewer on projects/acme-prod",
                "external principal outside acme.test with roles/viewer on projects/acme-prod",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/viewer", "member": "user:contractor@partner.test"})))
            # #258: privileged default SA, custom role escalation, standing Owner/Editor.
            issues.append(_issue(
                "gcp_default_sa_privileged", "serviceAccount:123456-compute@developer.gserviceaccount.com · roles/editor on projects/acme-prod",
                "users who can launch workloads or actAs in projects/acme-prod inherit roles/editor past their baseline — root cause: default service account holds roles/editor",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/editor", "member": "serviceAccount:123456-compute@developer.gserviceaccount.com"})))
            issues.append(_issue(
                "gcp_custom_role_escalation", "projects/acme-prod/roles/deployHelper on projects/acme-prod",
                "bound custom role includes iam.serviceAccounts.actAs, allowing users to escalate past their baseline",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "projects/acme-prod/roles/deployHelper", "permissions": ["iam.serviceAccounts.actAs"]})))
            issues.append(_issue(
                "gcp_primitive_owner_editor_binding", "user:beverly.crusher@acme.test · roles/owner on projects/acme-prod",
                "standing roles/owner on projects/acme-prod can modify IAM policies outside the identity provider and baselines",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/owner", "member": "user:beverly.crusher@acme.test"})))
            # #259: service account resource IAM and BigQuery dataset ACL risks.
            issues.append(_issue(
                "gcp_sa_resource_iam_risk",
                "kathryn.janeway@acme.test via eng-platform@acme.test · ci@acme-prod.iam.gserviceaccount.com",
                "path ci@acme-prod.iam.gserviceaccount.com -> eng-platform@acme.test -> kathryn.janeway@acme.test (roles/iam.serviceAccountTokenCreator): member is not active in the identity provider",
                step_kind="app_state",
                raw=raw_json({"serviceAccount": "ci@acme-prod.iam.gserviceaccount.com",
                              "role": "roles/iam.serviceAccountTokenCreator", "member": "group:eng-platform@acme.test"})))
            issues.append(_issue(
                "gcp_bigquery_dataset_iam_risk",
                "allAuthenticatedUsers · acme-prod.analytics",
                "allAuthenticatedUsers has READER on BigQuery dataset acme-prod.analytics",
                step_kind="app_state",
                raw=raw_json({"project": "acme-prod", "dataset": "analytics",
                              "access": {"specialGroup": "allAuthenticatedUsers", "role": "READER"}})))
            # #265: domain-wide IAM binding and wildcard principalSet binding.
            issues.append(_issue(
                "gcp_domain_wide_iam_binding",
                "domain:acme.test · roles/viewer on projects/acme-prod",
                "every account in acme.test (including movers, contractors, and fallback accounts) can reach roles/viewer on projects/acme-prod outside baselines",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/viewer", "member": "domain:acme.test"})))
            issues.append(_issue(
                "gcp_broad_principalset_wildcard",
                "principalSet://iam.googleapis.com/locations/global/workforcePools/okta-pool/* · roles/viewer on projects/acme-prod",
                "wildcard principalSet://iam.googleapis.com/locations/global/workforcePools/okta-pool/* grants roles/viewer on projects/acme-prod to every identity in the pool, bypassing group-scoped baselines",
                step_kind="app_state",
                raw=raw_json({"resource": "//cloudresourcemanager.googleapis.com/projects/acme-prod",
                              "role": "roles/viewer",
                              "member": "principalSet://iam.googleapis.com/locations/global/workforcePools/okta-pool/*"})))
        return issues

    def app_members(self, target: GrantTarget) -> set[str] | None:
        """D2 (lifecycle demo): the Workspace group eng-platform has Seven, added by hand."""
        if not self._leavers or (target.app, target.group) != ("workspace", "eng-platform"):
            return None
        emails = {self._people[p].email for p in self.idp_group(target.group) if p in self._people}
        return emails | {"seven.ofnine@acme.test"}

    def config_audits(self) -> list[tuple[str, DemoDataWorld]]:
        """Direct use (tests, the CLI): the demo_data world audits itself as the "demo_data" plugin."""
        return [("demo_data", self)]

    def idp_group(self, group: str) -> set[str]:
        members = set(IDP_GROUPS.get(group, set()))
        if self._leavers:
            members |= LEAVER_IDP_GROUPS.get(group, set())
        return members

    def observe_exit(self, target: GrantTarget, person_id: str) -> Observation:
        """Exit reads: ``ok`` means the access is gone."""
        person = self._people[person_id]
        holds = person_id in LEAVER_ACCESS.get((target.app, target.group), set())
        if target.app == "workspace":
            stages = (
                Stage("app_state", "Workspace account", "ok",
                      f"Workspace account {person.email} is suspended", "directory read",
                      raw=raw_json({"primaryEmail": person.email, "suspended": True,
                                    "suspensionReason": "ADMIN"})),
                # Shown, not a verdict: tokens stop working while the account is suspended.
                Stage("residual", "OAuth tokens and app passwords", "warn",
                      "2 OAuth grants (Zoom, Notion) and 1 app password remain",
                      "tokens.list · asps.list read",
                      "They do not work while the account is suspended. If someone restores the account, "
                      "they work again: revoke them.",
                      raw=raw_json({"kind": "admin#directory#tokenList", "items": [
                          {"displayText": "Zoom", "scopes": ["openid", "email"]},
                          {"displayText": "Notion", "scopes": ["openid", "email", "profile"]}],
                          "asps": [{"codeId": 7, "name": "Thunderbird", "creationTime": "1735689600000"}]})),
            ) if person_id == "u-riker" else (
                Stage("app_state", "Workspace account", "ok",
                      f"Workspace account {person.email} is suspended", "directory read",
                      raw=raw_json({"primaryEmail": person.email, "suspended": True})),
                Stage("residual", "OAuth tokens and app passwords", "ok",
                      "no OAuth tokens and no app passwords", "tokens.list · asps.list read",
                      raw=raw_json({"tokens": {"kind": "admin#directory#tokenList", "items": []},
                                    "asps": {"kind": "admin#directory#asps", "items": []}})),
            )
            return Observation(stages=stages, expected="removed", actual="removed")
        if target.app == "slack":
            stage = Stage(
                "app_presence", "Slack account", "drift" if holds else "ok",
                f"Slack account for {person.email} is " + ("still active" if holds else "deactivated"),
                "users.list read",
                "Deactivate the account in Slack. Without SCIM, Okta cannot remove it." if holds else None,
                raw=raw_json({"id": "U0RIKER", "name": person.email.split("@")[0], "deleted": not holds,
                              "profile": {"email": person.email}}),
            )
            return Observation(stages=(stage,), expected="removed",
                               actual="access remains" if holds else "removed")
        if target.path == "federation":
            return Observation(stages=(
                Stage("federation", "Federation session", "ok",
                      "the identity provider cannot issue a token to an inactive account", "directory status"),
                Stage("evidence", "Evidence", "unk",
                      "a session issued before the exit lasts until it expires; STS usage is not read",
                      "coverage gap", proof_limit="usage_not_observed"),
            ), expected="removed", actual="removed")
        stage = Stage(
            "group_expansion", "Group membership", "drift" if holds else "ok",
            f"{target.group} · " + ("still a member" if holds else "removed") + " after expanding the group",
            "group read · includeDerivedMembership",
            "The group holds the IAM binding, so membership is access." if holds else None,
            raw=raw_json({"kind": "admin#directory#member", "email": person.email, "status": "ACTIVE"})
            if holds else raw_json({"error": {"code": 404, "message": "Resource Not Found: memberKey"}}),
        )
        return Observation(stages=(stage,), expected="removed",
                           actual="access remains" if holds else "removed")

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
        mapping = PUSH.get(group) or PushMapping("ok", "no mapping required", "n/a")
        return replace(mapping, raw=okta_push_mapping(group, mapping))

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        return RULES.get(baseline_id, "active")

    def observe(self, target: GrantTarget, person_id: str) -> Observation:
        observation = self._observe(target, person_id)
        person = self._people.get(person_id)
        if person is None:
            return observation
        listed = len(APP_GROUPS.get((target.app, target.group), set()))
        stages = tuple(
            replace(stage, raw=stage_raw(target, person, stage, listed)) for stage in observation.stages
        )
        return replace(observation, stages=stages)

    def _observe(self, target: GrantTarget, person_id: str) -> Observation:
        defect = DEFECTS.get((target.app, target.group, person_id))
        age = int(defect["age"]) if defect else 0
        cause = defect["cause"] if defect else None
        expected = defect["expected"] if defect else "as declared"
        actual = defect["actual"] if defect else "as declared"
        stage_name = defect.get("stage") if defect else None
        defect_path = defect.get("path", "group") if defect else None

        if target.app == "slack" and target.group == "contractors":
            return Observation(
                stages=(
                    # The seat is readable on any plan, so presence is proven.
                    Stage("app_presence", "Seat check (Web API)", "ok",
                          "Slack account for seven.ofnine@acme.test is active",
                          "users.list read"),
                    # IdP group membership needs SCIM, which this plan does not
                    # include: a coverage gap, not a finding.
                    Stage("scim", "SCIM push", "unk",
                          "Slack workspace is on Pro; SCIM needs Business+",
                          "plan check",
                          "SCIM is gated behind higher plans, so group membership cannot be verified.",
                          gap="Slack Business+ or Enterprise Grid, with an opt-in SCIM token"),
                ),
                # A plan limit is not a misconfiguration: no failure region.
                age_minutes=0, cause=None,
                expected="SCIM managed", actual="no SCIM",
            )

        stages: list[Stage] = []

        if target.app == "workspace":
            listed = person_id in APP_GROUPS.get(("workspace", target.group), set())
            if defect:
                status, detail = defect["status"], defect["detail"]
            elif listed:
                status, detail = "ok", f"Workspace group {target.group} · member present"
            else:
                status, detail = "drift", f"Workspace group {target.group} · member missing"
            stages.append(Stage(
                "app_state", "App state", status, detail,
                defect["evidence"] if defect else "directory read",
                defect.get("note") if defect else None,
                defect.get("caused_by") if defect else None,
            ))
        elif target.app == "slack":
            status = defect["status"] if defect else "ok"
            stages.append(Stage(
                "scim", "SCIM push", status,
                defect["detail"] if defect else "Slack SCIM · user present",
                defect["evidence"] if defect else "SCIM read",
                defect.get("note") if defect else None,
            ))
            # Outage scenario: the public Web API used for seat checks is
            # timing out, so this read cannot prove anything either way. The
            # SCIM defect above still decides the finding; a vendor incident
            # never clears real drift.
            if (target.group, person_id) == ("sales-emea", "u-kira"):
                stages.append(Stage(
                    "app_presence", "Seat check (Web API)", "unk",
                    "users.list timed out after 10s · 3 attempts, no response",
                    "vendor incident active on the Slack status page",
                    "An unreachable API means not provable: never right, never not right.",
                    proof_limit="read_failed",
                ))
        elif target.app == "gcp" and target.path == "federation":
            # D4: as the GCP plugin: the session is not read.
            stages.append(Stage(
                "federation_session", "Federation session", "unk",
                "not read: Muster does not see the token exchange; the binding is the proof",
                "not read", proof_limit="usage_not_observed",
            ))
            # C2: as the GCP plugin: the pool's providers, read live in the real plugin.
            stages.append(Stage(
                "federation_config", "Federation setup", "ok",
                "Pool acme · provider okta-oidc maps google.groups from assertion.groups",
                "workforcePools.providers.list · workforcePools.list",
            ))
            if stage_name == "iam_binding" and defect and defect_path == "federation":
                stages.append(Stage(
                    "iam_binding", "IAM binding", defect["status"],
                    defect["detail"], defect["evidence"], defect.get("note"),
                ))
            else:
                stages.append(Stage(
                    "iam_binding", "IAM binding", "ok",
                    f"{target.binding} on {target.scope} · resolves",
                    "policy read",
                ))
            stages.append(Stage(
                "evidence", "Evidence", "unk",
                "Data Access logs for the STS API are off",
                "coverage gap, billed feature",
                "Without STS logs, revocation lag is bounded by session duration, not observed.",
                proof_limit="usage_not_observed",
            ))
        elif target.app == "gcp":
            in_group_path = defect_path != "federation"
            expanded = APP_GROUPS.get(("gcp", target.group), set())
            present = person_id in expanded
            group_defect = defect if not present and stage_name == "google_group" else None
            stages.append(Stage(
                "group_expansion", "Group membership",
                "ok" if present else "drift",
                group_defect["detail"] if group_defect else
                f"{target.group} · {'member present' if present else 'member missing'} "
                f"after expanding {len(expanded)} member(s)",
                group_defect["evidence"] if group_defect
                else "group read · includeDerivedMembership",
                group_defect.get("note") if group_defect else None,
                group_defect.get("caused_by") if group_defect else None,
            ))
            iam_defect = defect if stage_name == "iam_binding" else None
            binding_status = iam_defect["status"] if iam_defect and in_group_path else "ok"
            stages.append(Stage(
                "iam_binding", "IAM binding", binding_status,
                iam_defect["detail"] if iam_defect else f"{target.binding} on {target.scope} · resolves",
                iam_defect["evidence"] if iam_defect else "policy read",
                iam_defect.get("note") if iam_defect else None,
            ))
            if present and binding_status == "ok":
                # C1: as the GCP plugin with gcp_effective_access on.
                stages.append(Stage(
                    "effective_access", "Effective access", "ok",
                    f"Google says the person holds {target.binding} on {target.scope}"
                    f" · through group:{target.group}@acme.test",
                    "Policy Troubleshooter · role bindings on the scope and its parents",
                ))

        return Observation(
            stages=tuple(stages),
            age_minutes=age,
            cause=cause,
            expected=expected,
            actual=actual,
        )


