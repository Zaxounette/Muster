from __future__ import annotations

import logging
from typing import Any

import httpx

from ..base import ConnectorError, Person, raw_json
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


def exclusion_issues(rules: list[dict[str, Any]], baseline_group_ids: dict[str, str],
                     people: list[Person]) -> list[ConfigIssue]:
    """A2: active people that a rule for a baseline group excludes; lists near the limit.

    `baseline_group_ids` maps an Okta group id to the group name that a
    baseline grants. Leavers are left out: the exit checks own them.
    """
    by_id = {p.id: p for p in people}
    issues: list[ConfigIssue] = []
    for rule in rules:
        targets = ((rule.get("actions") or {}).get("assignUserToGroups") or {}).get("groupIds") or []
        groups = sorted({baseline_group_ids[g] for g in targets if g in baseline_group_ids})
        if not groups:
            continue
        name = rule.get("name") or rule.get("id") or "?"
        excluded = rule_exclusions(rule)
        for uid in excluded:
            person = by_id.get(uid)
            if person is None or person.status != "active":
                continue
            issues.append(okta_issue(
                "rule_excluded_person", person.email or person.name or uid,
                f"excluded from rule {name}, which fills {', '.join(groups)}; the rule does not add them back",
                step_kind="rule", people=(uid,),
                raw=raw_json({"rule": {"id": rule.get("id"), "name": name, "status": rule.get("status"),
                                       "groupIds": targets}, "excluded": uid})))
        if len(excluded) >= EXCLUSION_LIMIT * 0.9:
            issues.append(okta_issue(
                "rule_exclusion_limit", f"rule {name}", f"{len(excluded)} of {EXCLUSION_LIMIT} excluded people",
                "low", step_kind="rule", raw=raw_json({"rule": {"id": rule.get("id"), "name": name},
                                                        "excluded": len(excluded)})))
    return issues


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
    issues: list[ConfigIssue] = []
    for group in groups:
        name = str((group.get("profile") or {}).get("name") or "")
        if not name or name not in baseline_groups:
            continue
        gtype = str(group.get("type") or "").upper()
        if gtype == "APP_GROUP":
            issues.append(okta_issue(
                "baseline_group_app_mastered",
                name,
                "group type is APP_GROUP; Okta group rules cannot manage its membership",
                "high",
                step_kind="rule",
                raw=raw_json({"id": group.get("id"), "type": gtype, "profile": group.get("profile")}),
            ))
    return issues


def push_and_assign_conflict_issues(
    app_label: str,
    assigned_groups: list[dict[str, Any]],
    push_mappings: list[dict[str, Any]],
    group_names: dict[str, str],
) -> list[ConfigIssue]:
    """#216: detect Okta groups used for both App Assignment and Group Push on the same app."""
    assigned_ids = {str(g.get("id") or "") for g in assigned_groups if g.get("id")}
    pushed_ids = {
        str(m.get("sourceGroupId") or "")
        for m in push_mappings
        if m.get("sourceGroupId") and str(m.get("status") or "ACTIVE").upper() == "ACTIVE"
    }
    issues: list[ConfigIssue] = []
    for gid in sorted(assigned_ids & pushed_ids):
        gname = group_names.get(gid, gid)
        issues.append(okta_issue(
            "group_push_and_assign_conflict",
            f"{app_label} · {gname}",
            "group is both assigned to the app and pushed via Group Push",
            "high",
            step_kind="push",
            raw=raw_json({"app": app_label, "group_id": gid, "group_name": gname}),
        ))
    return issues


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
    issues: list[ConfigIssue] = []
    for person in people:
        if person.status != "active":
            continue
        member_groups = [g for g in ordered if person.id in members_by_group.get(str(g.get("id") or ""), set())]
        if len(member_groups) < 2:
            continue
        conflicts: list[str] = []
        for attr in _CONFLICT_ATTRS:
            vals = [_norm_attr((g.get("profile") or {}).get(attr)) for g in member_groups]
            non_empty = [v for v in vals if v]
            if len(set(non_empty)) > 1:
                conflicts.append(attr)
        if not conflicts:
            continue
        gnames = [group_names.get(str(g.get("id") or ""), str(g.get("id") or "")) for g in member_groups]
        winner = gnames[0]
        issues.append(okta_issue(
            "app_group_priority_conflict",
            f"{app_label} · {person.email or person.name or person.id}",
            f"conflicting {', '.join(conflicts)} across {', '.join(gnames)}; priority {winner} wins",
            "medium",
            step_kind="idp_profile",
            people=(person.id,),
            raw=raw_json({
                "app": app_label,
                "user": person.email or person.id,
                "conflicts": conflicts,
                "groups": [{"id": g.get("id"), "name": group_names.get(str(g.get("id") or ""), ""), "priority": g.get("priority"), "profile": g.get("profile")} for g in member_groups],
            }),
        ))
    return issues


