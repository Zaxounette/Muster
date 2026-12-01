"""D7: find the Okta group rule by the group it assigns, not by its name."""

from __future__ import annotations

import httpx

from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import rule_status_of


def _okta(rules: list[dict], groups: dict[str, str]) -> tuple[OktaConnector, list[str]]:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        calls.append(f"{request.url.path}?{request.url.query.decode()}")
        if request.url.path == "/api/v1/groups":
            query = str(request.url.params.get("search") or request.url.params.get("q") or "")
            # As Okta answers (live, 2026-11-17): the search field is profile.name; "name" is a 400.
            if request.url.params.get("search") and not query.startswith("profile.name eq "):
                return httpx.Response(400, json={"errorCode": "E0000031"})
            return httpx.Response(200, json=[{"id": gid, "profile": {"name": name}}
                                             for name, gid in groups.items() if f'"{name}"' in query])
        if request.url.path == "/api/v1/groups/rules":
            # The rules search is a keyword: any rule whose name contains it.
            search = request.url.params.get("search")
            found = [r for r in rules if not search or search.lower() in r["name"].lower()]
            return httpx.Response(200, json=found)
        return httpx.Response(404, json={})

    return OktaConnector("https://acme.okta.test", "token",
                         client=httpx.Client(transport=httpx.MockTransport(handler))), calls


def _rule(name: str, status: str, *group_ids: str) -> dict:
    return {"id": f"r-{name}", "name": name, "status": status,
            "actions": {"assignUserToGroups": {"groupIds": list(group_ids)}}}


def test_the_rule_is_the_one_that_fills_the_group():
    rules = [_rule("Sales EMEA birthright", "ACTIVE", "g-sales"),
             _rule("Old ops rule", "INACTIVE", "g-ops"),
             _rule("Ops rule 2", "ACTIVE", "g-ops", "g-other"),
             _rule("eng-oncall", "INACTIVE", "g-eng")]
    okta, calls = _okta(rules, {"sales-emea": "g-sales", "people-ops": "g-ops", "eng": "g-eng"})
    # Names differ from the baseline id: found by the group.
    assert okta.rule_status("support-l1", "sales-emea") == "active"
    # Two rules fill the group: active when one is active.
    assert okta.rule_status("ops", "people-ops") == "active"
    assert okta.rule_status("eng-oncall", "eng") == "inactive"
    # No rule fills the group: the old lookup by name.
    assert okta.rule_status("Old ops rule", "no-such-group") == "inactive"
    assert okta.rule_status("nothing", "no-such-group") == "missing"
    # A keyword hit on another rule is not this rule.
    assert okta.rule_status("Ops rule", "no-such-group") == "missing"
    # The rule list is read once for the pass.
    assert sum(1 for c in calls if c.startswith("/api/v1/groups/rules?limit=")) == 1


def test_a_directory_written_before_d7_still_works():
    assert rule_status_of(lambda baseline_id: f"old:{baseline_id}", "b1", "g1") == "old:b1"
    assert rule_status_of(lambda baseline_id, group=None: f"{baseline_id}:{group}", "b1", "g1") == "b1:g1"
