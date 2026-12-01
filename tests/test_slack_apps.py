"""S8: Slack apps that a person who left added (2026-11-16; v0.65.0)."""

from __future__ import annotations

import httpx

from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.slack import SlackConnector, SlackPlugin, app_owner_issues
from muster.finding_types import get as get_type

CONTEXT = ConfigAuditContext(attributes=frozenset(), groups=frozenset())


def _log(app: str, change: str, user: str, date: int, name: str | None = None) -> dict:
    return {"app_id": app, "app_type": name or f"App {app}", "change_type": change, "user_id": user,
            "user_name": user.lower(), "date": str(date)}


USERS = {
    "UGONE": {"id": "UGONE", "deleted": True, "profile": {"email": "gone@acme.test"}},
    "UHERE": {"id": "UHERE", "deleted": False, "profile": {"email": "here@acme.test"}},
}


def test_an_app_that_a_leaver_added_and_is_still_on():
    logs = [
        _log("A1", "added", "UGONE", 1),  # on, added by a leaver: a row
        _log("A2", "added", "UGONE", 2), _log("A2", "removed", "UHERE", 3),  # removed: fine
        _log("A3", "added", "UHERE", 4),  # added by someone who is here: fine
        _log("A4", "added", "UHERE", 5), _log("A4", "disabled", "UHERE", 6),
        _log("A4", "enabled", "UGONE", 7),  # turned on again by the leaver: a row
        _log("A5", "added", "UGONE", 8), _log("A5", "expanded", "UHERE", 9),  # more scopes: still the leaver's
        _log("A6", "added", "UNKNOWN", 10),  # the adder is not in users.list: no guess
    ]
    issues = {i.subject: i for i in app_owner_issues(logs, USERS)}
    assert set(issues) == {"app App A1", "app App A4", "app App A5"}
    first = issues["app App A1"]
    assert first.code == "app_owner_left" and first.app == "slack" and first.severity is None
    assert first.item == "added by gone@acme.test, whose Slack account is deactivated"
    assert get_type("app_owner_left").severity == "medium"


def test_the_log_needs_the_optional_admin_token():
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        calls.append((request.url.path, request.headers["Authorization"]))
        if request.url.path.endswith("/team.integrationLogs"):
            page = int(request.url.params.get("page", "1"))
            logs = [_log("A1", "added", "UGONE", 1)] if page == 1 else [_log("A9", "added", "UHERE", 2)]
            return httpx.Response(200, json={"ok": True, "logs": logs, "paging": {"pages": 2, "page": page}})
        if request.url.path.endswith("/users.list"):
            return httpx.Response(200, json={"ok": True, "members": list(USERS.values()),
                                             "response_metadata": {"next_cursor": ""}})
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    # Without the admin token: no log read, no rows.
    assert SlackPlugin(SlackConnector("xoxb-bot", client=client)).config_issues(CONTEXT) == []
    assert not any(path.endswith("/team.integrationLogs") for path, _ in calls)

    plugin = SlackPlugin(SlackConnector("xoxb-bot", client=client, admin_token="xoxp-admin"))
    issues = plugin.config_issues(CONTEXT)
    assert [i.subject for i in issues] == ["app App A1"]
    log_calls = [auth for path, auth in calls if path.endswith("/team.integrationLogs")]
    assert log_calls == ["Bearer xoxp-admin", "Bearer xoxp-admin"]  # two pages, the admin token only
    assert all(auth == "Bearer xoxb-bot" for path, auth in calls if path.endswith("/users.list"))
