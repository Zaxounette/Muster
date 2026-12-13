"""People directory: every person the connectors read, merged by email."""

from __future__ import annotations

import httpx
from sqlalchemy import delete

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.db import get_session_factory
from muster.models import DirectoryAccount, Grant, Leaver
from muster.service import reconcile


def run(world) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), world)
    finally:
        session.close()


def by_email(body, email):
    return next(p for p in body["people"] if p["email"] == email)


def test_directory_merges_every_connector_and_filters_findings(client):
    # Two passes: a directory account exit must not turn into a baseline
    # target on the next pass (it did once, and the exit then read "removed").
    run(DemoDataWorld(leavers=True))
    run(DemoDataWorld(leavers=True))
    try:
        body = client.get("/api/v1/people").json()
        maya = by_email(body, "nyota.uhura@acme.test")
        assert {a["app"] for a in maya["accounts"]} == {"idp", "workspace", "slack"}
        assert maya["person_id"] == "u-uhura" and maya["idp_status"] == "active" and maya["flags"] == []

        # Not in the IdP: an unmanaged-account finding in Baseline Watch.
        jordan = by_email(body, "quark.ferengi@partner.test")
        assert jordan["flags"] == ["not_in_idp"] and jordan["person_id"] == "acct:slack:UQUARK"
        assert jordan["findings"]["open"] == 1
        assert jordan["product"] == "baseline" and jordan["lifecycle"] == "unmanaged"
        # 3: Jordan, the shared mailbox, and Kofi's Slack account on his old
        # email (S6: its finding is email_mismatch, not unmanaged_account).
        assert body["counts"]["not_in_idp"] == 3
        unmanaged = client.get("/api/v1/findings", params={"person": "acct:slack:UQUARK"}).json()["findings"]
        assert [(f["kind"], f["hop"]["kind"]) for f in unmanaged] == [("unmanaged_account", "idp_profile")]

        # Marco left; Slack still has him active (a baseline covers it).
        marco = by_email(body, "william.riker@acme.test")
        assert marco["flags"] == ["active_after_exit"] and marco["lifecycle"] == "leaver"
        assert marco["findings"]["open"] > 0 and marco["product"] == "leavers"
        assert {s["source"] for s in body["sources"]} >= {"demo_data", "demo_data:idp"}

        # Elif's Slack account: no baseline covers it, so the directory checks the exit.
        elif_rows = client.get("/api/v1/findings", params={"person": "u-janeway", "product": "leavers"}).json()
        slack = [f for f in elif_rows["findings"] if f["grant"]["app"] == "slack"]
        assert [(f["kind"], f["grant"]["group"]) for f in slack] == [
            ("retained_access", "account")]  # left 20 min ago: inside the SLA
        # Gustavo's Slack account is deactivated: an account exit that is proven.
        session = get_session_factory()()
        try:
            gus = session.get(Grant, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:account:slack:u-sisko")
            assert gus.result == "conformant" and gus.lifecycle == "leaver"
        finally:
            session.close()

        # The person pane: attributes and groups for each tool.
        detail = client.get("/api/v1/people/detail", params={"key": "geordi.laforge@acme.test"}).json()
        tools = {t["app"]: t for t in detail["tools"]}
        assert list(tools) == ["idp", "slack", "workspace"]
        assert {"name": "department", "value": "Engineering"} in tools["idp"]["attributes"]
        assert "eng-platform" in tools["idp"]["groups"]
        assert "eng-platform@acme.test" in tools["workspace"]["groups"]
        assert "@emea-oncall" in tools["slack"]["groups"]
        assert client.get("/api/v1/people/detail", params={"key": "nobody@acme.test"}).status_code == 404

        # A click filters the findings and the root causes to the person.
        rows = client.get("/api/v1/findings", params={"person": "u-riker", "product": "leavers"}).json()
        assert rows["findings"] and all(f["grant"]["person"]["id"] == "u-riker" for f in rows["findings"])
        groups = client.get("/api/v1/finding-groups", params={"person": "u-riker", "product": "leavers"}).json()
        assert groups["total"] >= 1
        none = client.get("/api/v1/findings", params={"person": "u-uhura", "product": "leavers"}).json()
        assert none["findings"] == []
    finally:
        session = get_session_factory()()
        try:
            session.execute(delete(Leaver))
            session.execute(delete(DirectoryAccount))
            session.commit()
            reconcile(session, get_spec(), DemoDataWorld())
        finally:
            session.close()


def test_a_failed_source_keeps_its_last_accounts(client):
    run(DemoDataWorld())

    class Broken(DemoDataWorld):
        def accounts(self):
            raise RuntimeError("users.list timed out")

    run(Broken())
    body = client.get("/api/v1/people").json()
    assert {a["app"] for a in by_email(body, "nyota.uhura@acme.test")["accounts"]} == {"idp", "workspace", "slack"}


def test_workspace_and_slack_list_accounts():
    def ws(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("pageToken") == "p2":
            return httpx.Response(200, json={"users": [
                {"id": "2", "primaryEmail": "Bo@acme.test", "name": {"fullName": "Bo"}, "archived": True}]})
        return httpx.Response(200, json={"nextPageToken": "p2", "users": [
            {"id": "1", "primaryEmail": "al@acme.test", "name": {"fullName": "Al"}, "suspended": True}]})

    plugin = WorkspacePlugin(WorkspaceConnector(lambda: "t", "acme.test",
                                                client=httpx.Client(transport=httpx.MockTransport(ws))))
    accounts = plugin.accounts()
    assert [(a.email, a.status) for a in accounts] == [("al@acme.test", "suspended"), ("bo@acme.test", "archived")]

    def slack(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "members": [
            {"id": "U1", "profile": {"email": "Al@acme.test", "real_name": "Al"}},
            {"id": "U2", "deleted": True, "profile": {"email": "bo@acme.test"}},
            {"id": "B1", "is_bot": True, "profile": {}},
            {"id": "USLACKBOT", "profile": {}},
        ]})

    splugin = SlackPlugin(SlackConnector("xoxb", client=httpx.Client(transport=httpx.MockTransport(slack))))
    assert [(a.external_id, a.email, a.status) for a in splugin.accounts()] == [
        ("U1", "al@acme.test", "active"), ("U2", "bo@acme.test", "deactivated")]


def test_connectors_read_attributes_and_groups():
    def ws(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [{"email": "eng@acme.test"}]})
        if path.endswith("/groups/eng@acme.test/members"):
            return httpx.Response(200, json={"members": [{"email": "al@acme.test", "status": "ACTIVE"}]})
        return httpx.Response(200, json={"users": [{
            "id": "1", "primaryEmail": "al@acme.test", "name": {"fullName": "Al"}, "orgUnitPath": "/Eng",
            "isAdmin": False, "isEnrolledIn2Sv": True, "organizations": [{"title": "SRE"}]}]})

    account = WorkspacePlugin(WorkspaceConnector(
        lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(ws)))).accounts()[0]
    assert ("Org unit", "/Eng") in account.attributes and ("Title", "SRE") in account.attributes
    assert ("Admin", "no") in account.attributes and account.groups == ("eng@acme.test",)

    def slack(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("usergroups.list"):
            return httpx.Response(200, json={"ok": False, "error": "paid_only"})
        return httpx.Response(200, json={"ok": True, "members": [
            {"id": "U1", "tz": "Europe/Paris", "is_admin": True, "profile": {"email": "al@acme.test", "title": "SRE"}}]})

    member = SlackPlugin(SlackConnector("xoxb", client=httpx.Client(transport=httpx.MockTransport(slack)))).accounts()[0]
    assert ("Time zone", "Europe/Paris") in member.attributes and ("Admin", "yes") in member.attributes
    assert member.groups is None  # Free plan: the pane says the groups are not readable



def test_person_detail_standalone_by_person_id_and_authoritative_test_links(client) -> None:
    """Standalone /people/detail?person_id=... resolves managed & unmanaged users and every test_id is valid."""
    run(DemoDataWorld(leavers=True))

    # Managed user (Hikaru Sulu): failing Workspace grant + ungoverned Slack group risk.
    ana = client.get("/api/v1/people/detail", params={"person_id": "u-sulu"})
    assert ana.status_code == 200
    ana_body = ana.json()
    assert ana_body["person_id"] == "u-sulu"
    assert ana_body["access"]
    assert ana_body["risks"]
    assert ana_body["baseline_groups"]
    for row in ana_body["access"]:
        assert row["resource_type"]
        assert row["test_id"]
        grp = client.get(f"/api/v1/finding-groups/{row['test_id']}")
        assert grp.status_code == 200
        g_body = grp.json()
        ids = {m["person"]["id"] for m in g_body["members"]} | {
            pm["person"]["id"] for pm in g_body.get("passing_members", [])
        }
        assert "u-sulu" in ids
    for risk in ana_body["risks"]:
        assert risk["resource_type"]
        assert risk["test_id"]
        grp = client.get(f"/api/v1/finding-groups/{risk['test_id']}")
        assert grp.status_code == 200
        g_body = grp.json()
        assert any(m["person"]["id"] == "u-sulu" for m in g_body["members"])

    # Passing grant user (Geordi La Forge): passing access rows link to scenario-split access:active:<app> and include Geordi in passing_members.
    dan = client.get("/api/v1/people/detail", params={"person_id": "u-geordi"})
    assert dan.status_code == 200
    dan_passing = [a for a in dan.json()["access"] if a["result"] == "conformant"]
    assert dan_passing
    for row in dan_passing:
        expected_scen = "leaver" if row["lifecycle"] == "leaver" else "active"
        assert row["test_id"] == f"access:{expected_scen}:{row['app']}"
        grp = client.get(f"/api/v1/finding-groups/{row['test_id']}")
        assert grp.status_code == 200
        assert any(pm["person"]["id"] == "u-geordi" for pm in grp.json().get("passing_members", []))

    # Unmanaged user (Quark Ferengi): standalone lookup via acct:... person_id works without email in query.
    jordan = client.get("/api/v1/people/detail", params={"person_id": "acct:slack:UQUARK"})
    assert jordan.status_code == 200
    assert jordan.json()["flags"] == ["not_in_idp"]
    assert jordan.json()["risks"]
    j_grp = client.get(f"/api/v1/finding-groups/{jordan.json()['risks'][0]['test_id']}")
    assert j_grp.status_code == 200
    assert any(m["person"]["id"] == "acct:slack:UQUARK" for m in j_grp.json()["members"])
