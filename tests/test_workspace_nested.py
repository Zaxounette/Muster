"""C3: nested groups on the Workspace path (found live, 2026-11-17)."""

from __future__ import annotations

import httpx

from muster.connectors.base import Person
from muster.connectors.workspace import NEST_DEPTH, WorkspaceConnector, WorkspacePlugin
from muster.spec import GrantTarget


def _user(email):
    return {"email": email, "type": "USER", "role": "MEMBER"}


def _group(email):
    return {"email": email, "type": "GROUP", "role": "MEMBER"}


# eng-all holds bob directly and eng-platform; eng-platform holds jo and team-x;
# team-x holds deep and, by mistake, eng-all again (a loop).
GROUPS = {
    "eng-all@acme.test": [_user("bob@acme.test"), _group("eng-platform@acme.test")],
    "eng-platform@acme.test": [_user("jo@acme.test"), _group("team-x@acme.test")],
    "team-x@acme.test": [_user("deep@acme.test"), _group("eng-all@acme.test"), _user("jo@acme.test")],
}


def _plugin(groups=GROUPS):
    reads: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path.endswith("/members"):
            key = path.split("/groups/")[1].split("/")[0]
            reads.append(key)
            if key not in groups:
                return httpx.Response(404, json={})
            assert "includeDerivedMembership" not in request.url.params
            return httpx.Response(200, json={"members": groups[key]})
        if path.endswith("/tokens") or path.endswith("/asps"):
            return httpx.Response(200, json={"items": []})
        if "/users/" in path:
            email = path.split("/users/")[1]
            return httpx.Response(200, json={"primaryEmail": email, "suspended": email == "gone@acme.test"})
        raise AssertionError(path)

    connector = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return WorkspacePlugin(connector), connector, reads


TARGET = GrantTarget(app="workspace", group="eng-all", role="member")


def _person(email):
    return Person(email.split("@")[0], email, email, "active", {})


def test_a_member_through_a_nested_group_is_ok_with_a_note():
    plugin, _, _ = _plugin()
    stage = plugin.observe(TARGET, _person("jo@acme.test")).stages[0]
    assert stage.status == "ok"
    assert stage.detail == "Workspace group eng-all · member through eng-platform"
    assert "depends on eng-platform staying in eng-all" in (stage.note or "")
    deep = plugin.observe(TARGET, _person("deep@acme.test")).stages[0]
    assert deep.detail.endswith("member through eng-platform → team-x")
    direct = plugin.observe(TARGET, _person("bob@acme.test")).stages[0]
    assert direct.detail.endswith("member present") and direct.note is None
    missing = plugin.observe(TARGET, _person("eve@acme.test"))
    assert missing.actual == "missing" and missing.stages[0].note is None


def test_the_walk_guards_loops_and_reads_each_group_once():
    _, connector, reads = _plugin()
    paths, cut = connector.member_paths("eng-all")
    assert not cut
    # jo is in eng-platform and in team-x: the shortest path wins.
    assert paths == {"bob@acme.test": (), "jo@acme.test": ("eng-platform@acme.test",),
                     "deep@acme.test": ("eng-platform@acme.test", "team-x@acme.test")}
    assert sorted(reads) == ["eng-all@acme.test", "eng-platform@acme.test", "team-x@acme.test"]


def test_the_walk_stops_at_the_depth_limit():
    chain = {f"g{i}@acme.test": [_group(f"g{i + 1}@acme.test")] for i in range(NEST_DEPTH + 2)}
    chain[f"g{NEST_DEPTH + 2}@acme.test"] = [_user("far@acme.test")]
    plugin, connector, _ = _plugin(chain)
    paths, cut = connector.member_paths("g0")
    assert cut and "far@acme.test" not in paths
    stage = plugin.observe(GrantTarget(app="workspace", group="g0", role="member"), _person("far@acme.test")).stages[0]
    assert stage.status == "drift" and f"deeper than {NEST_DEPTH} levels" in (stage.note or "")


def test_extra_members_are_people_never_groups():
    plugin, _, _ = _plugin()
    members = plugin.app_members(TARGET)
    assert members == {"bob@acme.test", "jo@acme.test", "deep@acme.test"}
    assert plugin.app_member_path(TARGET, "deep@acme.test") == "through eng-platform → team-x"
    assert plugin.app_member_path(TARGET, "bob@acme.test") is None


def test_a_leaver_still_in_through_a_nested_group_is_listed():
    plugin, _, _ = _plugin()
    stages = plugin.observe_exit(TARGET, _person("jo@acme.test")).stages
    assert stages[1].detail == "Workspace group eng-all · still listed through eng-platform"
    assert stages[1].status == "drift"
