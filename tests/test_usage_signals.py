"""C4: usage signals (the Google account's last sign-in), never part of the verdict."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from muster.connectors.base import Person, Usage
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.evaluate import GrantResult, _usage_hop, unused_grant_issues
from muster.spec import GrantTarget

NOW = datetime.now(UTC)


def _iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _workspace(users: dict[str, dict]) -> WorkspacePlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        email = request.url.path.split("/users/")[1]
        if email not in users:
            return httpx.Response(404, json={})
        return httpx.Response(200, json=dict(users[email], primaryEmail=email))
    return WorkspacePlugin(WorkspaceConnector(lambda: "t", "acme.test",
                                              client=httpx.Client(transport=httpx.MockTransport(handler))))


def _person(email):
    return Person(email.split("@")[0], email, email, "active", {})


WS = GrantTarget(app="workspace", group="eng", role="member")


def test_the_workspace_last_sign_in():
    plugin = _workspace({
        "ana@acme.test": {"lastLoginTime": _iso(3), "creationTime": _iso(400)},
        "new@acme.test": {"lastLoginTime": "1970-01-01T00:00:00.000Z", "creationTime": _iso(1)},
    })
    used = plugin.last_use(WS, _person("ana@acme.test"))
    # #40: vendor times are naive UTC, like the rest of the core.
    assert used is not None and used.at is not None and used.at.tzinfo is None
    assert (NOW.replace(tzinfo=None) - used.at).days == 3
    assert "lastLoginTime" in used.source and '"lastLoginTime"' in (used.raw or "")
    never = plugin.last_use(WS, _person("new@acme.test"))
    assert never is not None and never.at is None and never.since is not None
    assert plugin.last_use(WS, _person("gone@acme.test")) is None


class _World:
    def __init__(self, usage):
        self.usage = usage

    def last_use(self, target, person_id):
        return self.usage


def test_the_step_is_a_warning_only_when_unused():
    hop = _usage_hop(_World(Usage(NOW - timedelta(days=3), None, "src")), WS, "p", 90)
    assert (hop.kind, hop.name, hop.status, hop.detail) == ("usage", "Last use", "ok", "last use 3 days ago")
    old = _usage_hop(_World(Usage(NOW - timedelta(days=120), None, "src", note="Account only.")), WS, "p", 90)
    assert old.status == "warn" and old.detail == "last use 120 days ago"
    assert "does not change the result" in old.note and old.note.endswith("Account only.")
    fresh = _usage_hop(_World(Usage(None, NOW - timedelta(days=5), "src")), WS, "p", 90)
    assert fresh.status == "ok" and fresh.detail == "never used (account made 5 days ago)"
    stale = _usage_hop(_World(Usage(None, NOW - timedelta(days=200), "src")), WS, "p", 90)
    assert stale.status == "warn"
    assert _usage_hop(_World(None), WS, "p", 90) is None


def _result(hops, result="conformant"):
    return GrantResult(id="t:b:workspace:auto:eng:p1", baseline_id="b", person_id="p1", person_name="Ana",
                       app="workspace", group="eng", chain="Okta → Google Workspace", result=result,
                       phase=None, region=None, verification="verified_at_app", expected="", actual="",
                       age_minutes=0, hops=tuple(hops), person_email="ana@acme.test")


def test_an_unused_conformant_grant_is_a_finding_and_keeps_its_result():
    from muster.connectors.base import NON_VERDICT_KINDS
    assert "usage" in NON_VERDICT_KINDS
    old = _usage_hop(_World(Usage(NOW - timedelta(days=120), None, "src")), WS, "p", 90)
    issues = unused_grant_issues([_result([old])])
    assert len(issues) == 1
    issue = issues[0][1]
    assert issue.code == "unused_grant" and issue.people == ("p1",)
    assert "last use 120 days ago" in issue.item
    # A drifted grant is already a finding; a used grant is not one.
    assert unused_grant_issues([_result([old], result="drifted")]) == []
    used = _usage_hop(_World(Usage(NOW, None, "src")), WS, "p", 90)
    assert unused_grant_issues([_result([used])]) == []


def test_gcp_uses_the_account_sign_in_on_the_group_path_only():
    class Groups:
        def group_email(self, group):
            return f"{group}@acme.test"

        def last_use(self, target, person):
            return Usage(NOW, None, "Google account last sign-in")

    plugin = GcpPlugin(GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(500)))), Groups())
    group = GrantTarget(app="gcp", group="eng", path="group", binding="roles/viewer", scope="projects/p")
    usage = plugin.last_use(group, _person("ana@acme.test"))
    assert usage is not None and "not the use of this role" in (usage.note or "")
    fed = GrantTarget(app="gcp", group="eng", path="federation", binding="roles/viewer", scope="projects/p")
    assert plugin.last_use(fed, _person("ana@acme.test")) is None


def test_the_catalog_has_the_type():
    from muster.finding_types import get
    ftype = get("unused_grant")
    assert ftype is not None and ftype.severity == "low"
