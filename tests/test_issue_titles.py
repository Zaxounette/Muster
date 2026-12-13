"""M3: one title scheme for every issue, "<what> · <where>"."""

from __future__ import annotations

from muster.finding_types import catalog
from muster.titles import issue_title

SEP = " · "


def test_every_issue_has_entity_free_title_and_line(client):
    for issues in ("breaks", "risks"):
        for g in client.get("/api/v1/finding-groups", params={"issues": issues}).json()["groups"]:
            assert g["title"], g
            assert "IdP" not in g["title"] and "identity provider" not in g["title"].lower()
            assert g["line"] and "\n" not in g["line"]
            for m in g["members"]:
                pid = m["person"]["id"]
                if not pid.startswith(("config:", "connector:", "acct:")):
                    assert m["person"]["name"] not in g["title"]
                    assert m["person"]["name"] not in g["line"]
                    if m["person"]["email"]:
                        assert m["person"]["email"] not in g["title"]
                        assert m["person"]["email"] not in g["line"]
            if g["group"] and g["kind"] not in ("connector_stale", "unmanaged_account"):
                assert g["group"] not in g["title"]
    titles = {g["title"] for g in client.get("/api/v1/finding-groups").json()["groups"]}
    assert "Push failed" in titles
    assert not any(" · " in t for t in titles)
    # The Overview's Needs action table uses the same title.
    top = client.get("/api/v1/overview").json()["needs_action"]["top"]
    assert top and {t["title"] for t in top} <= titles


def test_the_title_rules():
    member = [("u1", "Ana", None)]
    assert issue_title(issue="break", kind="systemic", root_kind="push", root_name="Push channel", app="workspace",
                       group="eng", short=None, members=member)[0] == "Push failed"
    assert issue_title(issue="break", kind="retained_access", root_kind="app_presence", root_name="Slack account",
                       app="slack", group="sales", short=None, members=member)[0] == "Access not removed"
    title, line = issue_title(issue="risk", kind="directory_config", root_kind="idp_profile",
                              root_name="Late deactivation", app="idp", group="", short="Late deactivation",
                              members=[("u-g", "Benjamin Sisko", "deactivated 3 days after the end date")])
    assert title == "Late deactivation"
    assert "Benjamin Sisko" not in title and "Benjamin Sisko" not in line
    many = [("u1", "Ana", None), ("u2", "Bo", None), ("u3", "Cy", None)]
    assert issue_title(issue="risk", kind="directory_config", root_kind="app_state", root_name="x", app="slack",
                       group="", short="Admin without exception", members=many)[0] == "Admin without exception"
    items = [("config:a", "rule A", None), ("config:b", "rule B", None)]
    assert issue_title(issue="risk", kind="directory_config", root_kind="rule", root_name="x", app="idp", group="",
                       short="Invalid rule", members=items)[0] == "Invalid rule"
    single_config = [("config:a", "app Slack", None)]
    assert issue_title(issue="risk", kind="directory_config", root_kind="app_config", root_name="Deactivate off",
                       app="slack", group="", short="Deactivate off", members=single_config)[0] == "Deactivate off"
    assert issue_title(issue="break", kind="connector_stale", root_kind="connector_stale", root_name="Read",
                       app="slack", group="", short=None, members=[("connector:slack", "Slack", None)])[0] == "No successful read"


def test_every_check_has_a_short_name():
    checks = [t for t in catalog().values() if t.kind == "type"]
    assert checks and all(t.short and len(t.short) <= 40 for t in checks)


def test_one_person_with_two_items_is_one_user():
    """issue_title returns generic, count-free, resource-free copy."""
    members = [("u-mo", "Mo Ver", "in Google Workspace; eng-platform"),
               ("u-mo", "Mo Ver", "in Google Workspace through eng-platform; eng-all")]
    title, line = issue_title(issue="risk", kind="directory_config", root_kind="app_state", root_name="Added in the app",
                              app="workspace", group="", short="Added in the app", members=members,
                              description="Users added directly in the app outside the identity provider.")
    assert title == "Added in the app"
    assert line == "Users added directly in the app outside the identity provider."
    assert "Mo Ver" not in line and "eng-platform" not in line and "1 user" not in line
