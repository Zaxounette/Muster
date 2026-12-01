from __future__ import annotations

import logging
from typing import Any

import httpx

from ..base import ConnectorError, Person
from ..okta_hr import (
    HR_FINDING_TYPES,
)
from ..plugin import (
    ConfigIssue,
)

log = logging.getLogger("muster.connectors.okta")

# #60: what each part of the configuration check reports. When a part's read
# fails, the core keeps the last risks of these types and shows why.
RULE_CODES = ("rule_invalid", "rule_targets", "rule_cascade", "rule_capacity",
              "rule_excluded_person", "rule_exclusion_limit")
TYPE_CODES = ("custom_type_attribute",)
MAPPING_CODES = ("mapping_group_expression",)
IMPORT_CODES = ("import_safeguard_stop", "import_failed", "import_stale")
APP_CODES = ("app_deactivation_off",)
GROUP_TRAP_CODES = (
    "group_push_and_assign_conflict",
    "baseline_group_app_mastered",
    "app_group_priority_conflict",
)
# A read that failed after the transport's retries (httpx errors, our rate-limit stop).
READ_ERRORS: tuple[type[Exception], ...] = (httpx.HTTPError, ConnectorError)


def _read_failure(exc: Exception, path: str) -> str:
    """What failed, in words safe to show: the request path, the status and Okta's own error."""
    if isinstance(exc, httpx.HTTPStatusError):
        return _okta_refusal(exc.response, exc.request.url.path or path)
    where = path
    if isinstance(exc, httpx.RequestError):
        try:
            where = exc.request.url.path or path
        except RuntimeError:  # no request attached
            pass
    return f"GET {where}: {type(exc).__name__}" + (f" ({str(exc)[:160]})" if str(exc) else "")

# Finding types (v0.57.0): the words are in the catalogs (finding_types.yaml
# in the core, okta_types.yaml here); this plugin gives ids and items.
OKTA_FINDING_TYPES = ("custom_type_attribute", "mapping_group_expression", "rule_targets", "rule_capacity",
                      "rule_invalid", "rule_cascade") + HR_FINDING_TYPES + (
                      "app_deactivation_off", "rule_excluded_person", "rule_exclusion_limit",
                      "inactive_admin_role", "app_user_sync_error", "orphaned_api_token",
                      "dormant_service_credential", "direct_app_assignment", "unknown_inbound_idp") + GROUP_TRAP_CODES

# A2: Okta allows at most 100 excluded people for each group rule.
EXCLUSION_LIMIT = 100


def rule_exclusions(rule: dict[str, Any]) -> list[str]:
    """The user ids on a rule's exclusion list (`conditions.people.users.exclude`)."""
    users = ((((rule.get("conditions") or {}).get("people") or {}).get("users") or {}).get("exclude")) or []
    return [str(u) for u in users if u]


def _evaluate_okta_rego(
    inventory: dict[str, Any],
    *,
    only: set[str] | frozenset[str],
) -> list[ConfigIssue]:
    from ...rego.engine import BUILTIN_CHECKS_DIR, RegoEngine

    engine = RegoEngine((BUILTIN_CHECKS_DIR / "okta",))
    return engine.evaluate(inventory, only=set(only))


def exclusion_issues(rules: list[dict[str, Any]], baseline_group_ids: dict[str, str],
                     people: list[Person]) -> list[ConfigIssue]:
    """A2: active people that a rule for a baseline group excludes; lists near the limit.

    `baseline_group_ids` maps an Okta group id to the group name that a
    baseline grants. Leavers are left out: the exit checks own them.
    """
    people_by_id = {
        p.id: {"id": p.id, "status": p.status, "label": p.email or p.name or p.id}
        for p in people
    }
    norm_rules = []
    for rule in rules:
        targets = ((rule.get("actions") or {}).get("assignUserToGroups") or {}).get("groupIds") or []
        groups = sorted({baseline_group_ids[g] for g in targets if g in baseline_group_ids})
        norm_rules.append({
            "id": rule.get("id"),
            "name": rule.get("name") or rule.get("id") or "?",
            "status": rule.get("status"),
            "target_ids": targets,
            "baseline_groups": groups,
            "excluded": rule_exclusions(rule),
        })
    return _evaluate_okta_rego(
        {
            "rules": norm_rules,
            "people_by_id": people_by_id,
            "exclusion_limit": EXCLUSION_LIMIT,
        },
        only={"rule_excluded_person", "rule_exclusion_limit"},
    )


def _okta_refusal(response: httpx.Response, path: str) -> str:
    """The status and Okta's own error words for a refused read (no secrets: Okta's error body only)."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    summary = str((body or {}).get("errorSummary") or "").strip()[:160] if isinstance(body, dict) else ""
    return f"GET {path}: HTTP {response.status_code}" + (f" ({summary})" if summary else "")


def okta_issue(code: str, subject: str, item: str, severity: str | None = None, *, step_kind: str | None = None,
               people: tuple[str, ...] = (), raw: str | None = None) -> ConfigIssue:
    return ConfigIssue(code=code, subject=subject, severity=severity, step_kind=step_kind, people=people,
                       raw=raw, item=item)


# A5: read-only scopes for an API service app (Okta's OAuth scope list).
OKTA_SCOPES = ("okta.users.read", "okta.groups.read", "okta.apps.read", "okta.logs.read", "okta.roles.read",
               "okta.schemas.read", "okta.userTypes.read", "okta.profileMappings.read")

_CONFLICT_ATTRS = ("orgUnitPath", "licenses", "license", "sku")


def baseline_group_app_mastered_issues(
    groups: list[dict[str, Any]],
    baseline_groups: set[str] | frozenset[str],
) -> list[ConfigIssue]:
    """#216: detect baseline target groups that are APP_GROUP (not OKTA_GROUP)."""
    norm_groups: list[dict[str, Any]] = [
        {
            "name": str((g.get("profile") or {}).get("name") or ""),
            "type": str(g.get("type") or "").upper(),
            "raw": {"id": g.get("id"), "type": str(g.get("type") or "").upper(), "profile": g.get("profile")},
        }
        for g in groups
    ]
    return _evaluate_okta_rego(
        {"groups": norm_groups, "baseline_groups": sorted(baseline_groups)},
        only={"baseline_group_app_mastered"},
    )


def push_and_assign_conflict_issues(
    app_label: str,
    assigned_groups: list[dict[str, Any]],
    push_mappings: list[dict[str, Any]],
    group_names: dict[str, str],
) -> list[ConfigIssue]:
    """#216: detect Okta groups used for both App Assignment and Group Push on the same app."""
    assigned_ids = sorted({str(g.get("id") or "") for g in assigned_groups if g.get("id")})
    pushed_ids = sorted({
        str(m.get("sourceGroupId") or "")
        for m in push_mappings
        if m.get("sourceGroupId") and str(m.get("status") or "ACTIVE").upper() == "ACTIVE"
    })
    return _evaluate_okta_rego(
        {
            "app_label": app_label,
            "assigned_group_ids": assigned_ids,
            "pushed_group_ids": pushed_ids,
            "group_names": group_names,
        },
        only={"group_push_and_assign_conflict"},
    )


def _norm_attr(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(sorted(str(v) for v in value if v is not None))
    return str(value).strip()


def app_group_priority_conflict_issues(
    app_label: str,
    assigned_groups: list[dict[str, Any]],
    members_by_group: dict[str, set[str]],
    people: list[Person],
    group_names: dict[str, str],
) -> list[ConfigIssue]:
    """#216: detect active users in 2+ assigned groups with conflicting profile attributes."""
    ordered = sorted(
        (g for g in assigned_groups if g.get("id")),
        key=lambda g: (int(g["priority"]) if isinstance(g.get("priority"), int) else 9999, str(g.get("id") or "")),
    )
    norm_groups: list[dict[str, Any]] = [
        {
            "id": str(g.get("id") or ""),
            "name": group_names.get(str(g.get("id") or ""), str(g.get("id") or "")),
            "norm_attrs": {attr: _norm_attr((g.get("profile") or {}).get(attr)) for attr in _CONFLICT_ATTRS},
            "raw": {
                "id": g.get("id"),
                "name": group_names.get(str(g.get("id") or ""), ""),
                "priority": g.get("priority"),
                "profile": g.get("profile"),
            },
        }
        for g in ordered
    ]
    candidates = []
    for person in people:
        if person.status != "active":
            continue
        member_groups = [ng for ng in norm_groups if person.id in members_by_group.get(ng["id"], set())]
        if len(member_groups) < 2:
            continue
        candidates.append({
            "id": person.id,
            "label": person.email or person.name or person.id,
            "raw_user": person.email or person.id,
            "member_groups": member_groups,
        })
    return _evaluate_okta_rego(
        {"app_label": app_label, "priority_candidates": candidates},
        only={"app_group_priority_conflict"},
    )


