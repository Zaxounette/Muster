"""M3: one title scheme for every issue, "<what> · <where>" (design/GLOSSARY.md).

The server writes the title and the list line, so the list, the issue page,
the Overview and alerts say the same thing, and the identity provider has its
real name. Core only: tool names come from the plugins.
"""

from __future__ import annotations

from typing import Any

from .connectors.plugin import app_label, idp_label


def tool_name(app: str) -> str:
    if app == "idp":
        return idp_label()
    label = app_label(app)
    return label if label != app else app[:1].upper() + app[1:]


def _break_what(kind: str, root_kind: str, root_name: str, app: str) -> str:
    if kind in ("retained_access", "stale_access"):
        return "Access not removed"
    if kind == "out-of-band":
        return f"Changed outside {idp_label()}"
    return {
        "push": "Push failed",
        "app_state": "Missing in app",
        "app_presence": "Missing in app",
        "scim": "Not provisioned",
        "usergroup": "Missing in app",
        "group_expansion": "Missing in app",
        "iam_binding": "Cloud binding broken",
        "federation": "Federation broken",
        "federation_config": "Federation set up wrong",
        "rule": "Rule not active",
        "idp_group": f"Not in {idp_label()} group",
        "idp_profile": f"{idp_label()} profile mismatch",
    }.get(root_kind, root_name)


def _count_label(count: int, users: bool) -> str:
    """Count-only label ('1 user', '3 users', '1 item', '3 items')."""
    noun = ("user", "users") if users else ("item", "items")
    return f"{count} {noun[0] if count == 1 else noun[1]}"


def issue_title(*, issue: str, kind: str, root_kind: str, root_name: str, app: str, group: str,
                short: str | None, members: list[tuple[str, str, str | None]],
                impacted: list[str] | None = None, baseline_id: str = "") -> tuple[str, str]:
    """(title, line). `members` is (person id, person name, item detail) for each affected item."""
    real_users = [pid for pid, _, _ in members if not pid.startswith(("config:", "connector:", "acct:"))]
    distinct_users = len(set(real_users))
    distinct_items = len({pid for pid, _, _ in members})
    if kind == "connector_stale":
        tool = tool_name(app)
        return "No successful read", f"The system cannot see changes in {tool}. Results show old state."
    if kind == "unmanaged_account":
        tool = tool_name(app)
        count = "1 account" if distinct_items == 1 else f"{distinct_items} accounts"
        return (f"Accounts outside {idp_label()}",
                f"{tool} has {count} that {idp_label()} does not manage.")
    if issue == "risk":
        what = short or root_name
        if real_users:
            where = _count_label(distinct_users, True)
            return what, f"{root_name} affects {where}."
        if distinct_items > 1:
            where = _count_label(distinct_items, False)
            return what, f"{root_name} affects {where}."
        return what, f"{root_name}."
    if baseline_id == "no-baseline":
        tool = tool_name(app)
        return ("Account not removed",
                f"No baseline gives this account. Remove it in {tool}.")
    what = _break_what(kind, root_kind, root_name, app)
    line = f"{root_name} fails in {tool_name(app)}."
    if impacted:
        line += f" It stops the {', '.join(n.lower() for n in impacted)} step."
    return what, line


# -- M4: the issue page -----------------------------------------------------------

MAX_FIX_STEPS = 5


def human_age(minutes: int) -> str:
    """'45 min', '2 h 14 min', '3 days' (no 'Z' times in sentences)."""
    minutes = max(0, int(minutes))
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 48 * 60:
        h, m = divmod(minutes, 60)
        return f"{h} h {m} min" if m else f"{h} h"
    days = minutes // (24 * 60)
    return f"{days} days"


def _wrong_now(group: dict[str, Any], check_title: str | None, check_description: str | None = None) -> str:
    """Sentence 1: what is wrong now, from the kind and the broken step (never the step's status line)."""
    kind, root, app = group["kind"], group["root"]["kind"], group["app"]
    tool, idp = tool_name(app), idp_label()
    if group.get("issue") == "risk" or kind in ("directory_config", "unexplained_member"):
        if check_description and check_description.strip():
            desc = check_description.strip()
            return desc if desc.endswith(".") else f"{desc}."
        return f"{check_title or group['root']['name']}."
    if kind == "connector_stale":
        return f"The system has no successful read from {tool}, so it cannot see changes there."
    if kind == "unmanaged_account":
        return f"{tool} has accounts that {idp} does not manage."
    if group.get("baseline_id") == "no-baseline":
        return f"{tool} keeps an account after the exit, and no baseline gives it."
    if kind in ("retained_access", "stale_access"):
        return f"{tool} still grants this access, and the user must not have it now."
    if kind == "out-of-band":
        return f"Someone changed this access in {tool}, outside {idp}."
    if root == "push":
        # The tool's own reason for a failed push is what is wrong, not evidence (M4).
        import re

        found = re.search(r"Reason from [^:]+: (.+?)\. ", (group["root"].get("note") or "") + " ")
        if found:
            target = "the app" if app == "idp" else tool
            return f"{idp} did not push this group to {target} ({idp} says: {found.group(1)})."
    return {
        "push": f"{idp} failed to push this group." if app == "idp" else f"{idp} did not push this group to {tool}.",
        "app_state": f"{tool} does not have this access for these users.",
        "app_presence": f"{tool} does not have these users.",
        "scim": f"{tool} did not get these users from {idp}.",
        "usergroup": f"{tool} does not have this group for these users.",
        "group_expansion": f"{tool} does not have these users in the group.",
        "iam_binding": "The Google Cloud binding is missing or wrong.",
        "federation": "A sign-in through the workforce pool does not grant this role.",
        "federation_config": "The workforce pool setup does not pass this role to Google Cloud.",
        "rule": f"The {idp} rule is not active.",
        "idp_group": f"These users are not in the {idp} group.",
        "idp_profile": f"The {idp} profile of these users does not match the baseline.",
    }.get(root, f"{group['root']['name']} fails in {tool}.")


def _who(group: dict[str, Any]) -> str | None:
    """Sentence 2: who it affects."""
    br, kind = group["blast_radius"], group["kind"]
    n = br["affected"]
    if kind == "connector_stale":
        return "Every result from this tool can be old."
    if group.get("issue") == "risk" or kind in ("directory_config", "unexplained_member"):
        real_members = [
            m for m in group.get("members", [])
            if not str(m["person"]["id"]).startswith(("config:", "connector:", "acct:"))
        ]
        if real_members:
            n_users = len({m["person"]["id"] for m in real_members})
            return "It affects 1 user." if n_users == 1 else f"It affects {n_users} users."
        n_items = len(group.get("members", []))
        if n_items == 0:
            return "It affects tenant configuration."
        return "It affects 1 item." if n_items == 1 else f"It affects {n_items} items."
    if kind == "unmanaged_account":
        return "1 account is outside the baselines." if n == 1 else f"{n} accounts are outside the baselines."
    if kind in ("retained_access", "stale_access") or group.get("baseline_id") == "no-baseline":
        return "1 user keeps it." if n == 1 else f"{n} users keep it."
    who = "1 user does" if n == 1 else f"{n} users do"
    return f"{who} not have it, of the {br['expected']} that the baseline expects."


def what_happened(
    group: dict[str, Any],
    check_title: str | None,
    check_description: str | None = None,
) -> list[str]:
    """Plain-English description of what is wrong (no timestamps/ages, no counts, no named entities)."""
    s = _wrong_now(group, check_title, check_description)
    return [s] if s else []


def one_fix(remedy: dict[str, Any] | None, check_fix: list[str] | None, last_step: str) -> list[str]:
    """One numbered list: the steps for this issue when a plugin gives them, else the check's steps.

    Never both (D4), at most MAX_FIX_STEPS, the last step kept.
    """
    if remedy and remedy.get("steps"):
        steps = [s for s in remedy["steps"] if s != last_step]
    else:
        steps = list(check_fix or [])
    seen: list[str] = []
    for step in steps:
        if step not in seen:
            seen.append(step)
    return seen[: MAX_FIX_STEPS - 1] + [last_step]
