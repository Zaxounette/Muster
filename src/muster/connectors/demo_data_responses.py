"""Synthetic vendor responses for the development tenant.

Each step the demo data world reports gets a response shaped like the real API that
would have produced it (Okta user and Group Push mapping, Workspace directory
member records, GCP getIamPolicy bindings, Slack users.list and SCIM bodies),
so the "Show the response" view behaves as it will against live tenants. These
are synthetic: field values are invented and consistent with the scenario.
"""

from __future__ import annotations

import hashlib
from typing import Any

from ..spec import GrantTarget
from .base import Person, PushMapping, Stage, raw_json

DOMAIN = "acme.test"


def _okta_id(prefix: str, seed: str) -> str:
    return prefix + hashlib.sha256(seed.encode()).hexdigest()[:17]


def okta_user(person: Person) -> str:
    first, _, last = person.name.partition(" ")
    attrs = person.attributes
    return raw_json({
        "id": _okta_id("00u", person.id),
        "status": "ACTIVE",
        "created": "2025-01-06T09:12:44.000Z",
        "lastLogin": "2026-11-14T08:12:00.000Z",
        "lastUpdated": "2026-11-13T09:02:11.000Z",
        "type": {"id": "oty1a2b3c4d5e6f7g8h9"},
        "profile": {
            "firstName": first,
            "lastName": last,
            "email": person.email,
            "login": person.email,
            "department": attrs.get("department"),
            "jobLevel": attrs.get("jobLevel"),
            "region": attrs.get("region"),
            "workerType": attrs.get("workerType"),
        },
    })


def okta_push_mapping(group: str, mapping: PushMapping) -> str:
    if "not attached" in mapping.detail:
        return "HTTP 200 OK\n[]"
    status = "ACTIVE"
    error = None
    if "reactivated" in mapping.evidence:
        error = None
    return raw_json([{
        "id": _okta_id("gPm", group),
        "status": status,
        "sourceGroupId": _okta_id("00g", group),
        "targetGroupName": f"{group}@{DOMAIN}",
        "lastPush": "2026-11-13T10:00:03.000Z" if "10:00" in mapping.detail else "2026-11-13T10:05:12.000Z",
        "lastUpdated": "2026-11-13T10:00:00.000Z",
        "errorSummary": error,
        "_links": {"app": {"href": f"https://acme.okta.com/api/v1/apps/{_okta_id('0oa', 'google')}"}},
    }])


def _member(email: str) -> dict[str, Any]:
    return {
        "kind": "admin#directory#member",
        "etag": '"' + hashlib.sha256(email.encode()).hexdigest()[:27] + '"',
        "id": str(int(hashlib.sha256(email.encode()).hexdigest()[:15], 16)),
        "email": email,
        "role": "MEMBER",
        "type": "USER",
        "status": "ACTIVE",
    }


def _missing(group: str, email: str, listed: int, derived: bool = False) -> str:
    request = f"GET /admin/directory/v1/groups/{group}@{DOMAIN}/members"
    if derived:
        request += "?includeDerivedMembership=true"
    return raw_json({"request": request, "result": f"{email} is not in the response ({listed} members listed)"})


def stage_raw(target: GrantTarget, person: Person, stage: Stage, listed: int) -> str | None:
    email = person.email
    if stage.kind == "app_state" and target.app == "workspace":
        if stage.status == "ok":
            return raw_json(_member(email))
        if "suspended" in stage.detail:
            return raw_json({"kind": "admin#directory#user", "primaryEmail": email, "suspended": True,
                             "suspensionReason": "ADMIN"})
        return _missing(target.group, email, listed)
    if stage.kind == "group_expansion":
        if stage.status == "ok":
            return raw_json({**_member(email), "delivery_settings": "ALL_MAIL"})
        return _missing(target.group, email, listed, derived=True)
    if stage.kind == "iam_binding":
        principal = (
            f"principalSet://iam.googleapis.com/locations/global/workforcePools/acme/group/{target.group}"
            if target.path == "federation" else f"group:{target.group}@{DOMAIN}"
        )
        if stage.status == "drift" and "renamed" in stage.detail:
            principal = principal.replace(target.group, f"{target.group}-prod")
        members = [] if (stage.status == "drift" and "renamed" not in stage.detail) else [principal]
        if stage.status == "warn":
            members = []
        return raw_json({
            "resource": target.scope,
            "role": target.binding,
            "bindings": [{"role": target.binding, "members": members}] if members else [],
        })
    if stage.kind == "effective_access":
        resource = f"//cloudresourcemanager.googleapis.com/{target.scope}"
        group = f"group:{target.group}@{DOMAIN}"
        return raw_json({"role": target.binding, "asked_with": "resourcemanager.projects.get",
                         "resource": resource, "response": {
            "overallAccessState": "CAN_ACCESS",
            "accessTuple": {"principal": email, "fullResourceName": resource,
                            "permission": "resourcemanager.projects.get"},
            "allowPolicyExplanation": {"allowAccessState": "ALLOW_ACCESS_STATE_GRANTED", "explainedPolicies": [{
                "fullResourceName": resource, "allowAccessState": "ALLOW_ACCESS_STATE_GRANTED",
                "bindingExplanations": [{
                    "role": target.binding, "allowAccessState": "ALLOW_ACCESS_STATE_GRANTED",
                    "rolePermission": "ROLE_PERMISSION_INCLUDED",
                    "combinedMembership": {"membership": "MEMBERSHIP_MATCHED"},
                    "memberships": {group: {"membership": "MEMBERSHIP_MATCHED"}},
                }],
            }]},
        }})
    if stage.kind == "federation_config":
        return raw_json({
            "pool": {"name": "locations/global/workforcePools/acme", "parent": "organizations/104484318",
                     "state": "ACTIVE", "sessionDuration": "3600s"},
            "providers": [{
                "name": "locations/global/workforcePools/acme/providers/okta-oidc",
                "state": "ACTIVE",
                "attributeMapping": {"google.subject": "assertion.sub", "google.groups": "assertion.groups"},
                "oidc": {"issuerUri": "https://acme.okta.com", "clientId": "0oa" + "1" * 17},
            }],
        })
    if stage.kind == "federation":
        return raw_json({
            "access_token": "[redacted]",
            "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "groups_in_token": [target.group, "all-staff", "region-" + str(person.attributes.get("region", "")).lower()],
        })
    if stage.kind == "scim":
        if stage.gap:
            return ("HTTP 403 Forbidden\n"
                    '{"schemas":["urn:ietf:params:scim:api:messages:2.0:Error"],'
                    '"detail":"SCIM API is available on Business+ and Enterprise Grid plans","status":"403"}')
        if stage.status == "drift":
            return ("HTTP 400 Bad Request\n"
                    '{"schemas":["urn:ietf:params:scim:api:messages:2.0:Error"],'
                    '"detail":"User not found: U07QX2B9K1M (deleted downstream)","status":"400"}')
        return raw_json({
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
            "id": "S0" + hashlib.sha256(target.group.encode()).hexdigest()[:9].upper(),
            "displayName": target.group,
            "members": [{"value": email, "display": person.name}],
        })
    if stage.kind == "app_presence":
        if stage.status == "unk":
            return "ReadTimeout: users.list did not answer within 10s (attempt 3 of 3)\nNo response body."
        return raw_json({
            "id": "U0" + hashlib.sha256(email.encode()).hexdigest()[:9].upper(),
            "name": email.split("@")[0],
            "deleted": False,
            "is_restricted": False,
            "is_ultra_restricted": False,
            "profile": {"email": email, "real_name": person.name},
        })
    return None
