"""Regression tests for #113 (cross-origin Okta Link/_links & unbounded pagination)
and #115 (Slack duplicate/bot leaver evasion & Okta non-ACTIVE user omission).
"""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from muster.connectors.base import ConnectorError, Person
from muster.connectors.okta import OktaConnector
from muster.connectors.okta_hr import termination_issues
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.connectors.workspace import WorkspaceConnector
from muster.evaluate import unexplained_results
from muster.spec import Baseline, GrantTarget, Spec

# ---------------------------------------------------------------------------
# #113: Cross-origin Okta Link / _links URLs & unbounded pagination
# ---------------------------------------------------------------------------


def test_okta_rejects_off_origin_and_non_https_links() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "acme.okta.test"
        path = request.url.path
        if path == "/api/v1/users":
            return httpx.Response(
                200,
                json=[{"id": "u1", "status": "ACTIVE", "profile": {}}],
                headers={"Link": '<https://evil.example/steal>; rel="next"'},
            )
        if path == "/api/v1/iam/assignees/users":
            return httpx.Response(
                200,
                json={"value": [{"id": "u1"}], "_links": {"next": {"href": "http://acme.okta.test/api/v1/iam/next"}}},
            )
        if path == "/api/v1/logs":
            return httpx.Response(
                200,
                json=[{"uuid": "e1", "published": "2026-01-01T00:00:00Z", "eventType": "group.user_membership.add"}],
                headers={"Link": '<https://evil.example/logs>; rel="next"'},
            )
        if path == "/api/v1/meta/types/user":
            return httpx.Response(
                200,
                json=[{"id": "t1", "default": True, "_links": {"schema": {"href": "https://evil.example/schema"}}}],
            )
        raise AssertionError(path)

    okta = OktaConnector("https://acme.okta.test", "secret-ssws", client=httpx.Client(transport=httpx.MockTransport(handler)))

    with pytest.raises(ConnectorError):
        okta._get_all("/api/v1/users")
    with pytest.raises(ConnectorError):
        okta._iam_list("/api/v1/iam/assignees/users")
    with pytest.raises(ConnectorError):
        okta.changes(datetime(2026, 1, 1), datetime(2026, 1, 2))
    with pytest.raises(ConnectorError):
        okta._import_events(datetime(2026, 1, 2))
    with pytest.raises(ConnectorError):
        okta.attribute_names()


def test_unbounded_pagination_loops_stop_at_max_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    def okta_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"id": "u1"}],
            headers={"Link": '<https://acme.okta.test/api/v1/users?after=loop>; rel="next"'},
        )

    okta = OktaConnector("https://acme.okta.test", "tok", client=httpx.Client(transport=httpx.MockTransport(okta_handler)))
    monkeypatch.setattr(okta, "MAX_PAGES", 3)
    with pytest.raises(ConnectorError):
        okta._get_all("/api/v1/users")

    def ws_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"members": [{"email": "a@acme.test"}], "nextPageToken": "loop"})

    ws = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(ws_handler)))
    monkeypatch.setattr(ws, "MAX_PAGES", 3)
    with pytest.raises(ConnectorError):
        ws.group_members("eng")

    def slack_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "ok": True,
            "members": [{"id": "U1", "profile": {"email": "a@acme.test"}}],
            "response_metadata": {"next_cursor": "loop"},
        })

    slack = SlackConnector("xoxb-test", client=httpx.Client(transport=httpx.MockTransport(slack_handler)))
    monkeypatch.setattr(slack, "MAX_PAGES", 3)
    with pytest.raises(ConnectorError):
        slack.users()


# ---------------------------------------------------------------------------
# #115: Slack duplicate-email / bot evasion & Okta non-ACTIVE omission
# ---------------------------------------------------------------------------


def test_slack_exit_flags_active_account_when_deactivated_or_bot_shares_email() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return httpx.Response(200, json={
                "ok": True,
                "members": [
                    {"id": "B1", "is_bot": True, "deleted": True, "profile": {"email": "ana@acme.test"}},
                    {"id": "U1", "deleted": True, "profile": {"email": "ana@acme.test"}},
                    {"id": "U2", "deleted": False, "profile": {"email": "ana@acme.test"}},
                ],
            })
        raise AssertionError(request.url.path)

    connector = SlackConnector("xoxb-test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = SlackPlugin(connector)
    leaver = Person("p1", "Ana", "ana@acme.test", "deprovisioned", {})
    target = GrantTarget(app="slack", group="eng", path="seat")

    obs = plugin.observe_exit(target, leaver)
    assert obs.stages[0].status == "drift"
    assert obs.actual == "access remains"

    # Active observe() also prefers the active human account over deleted/bot entries.
    active = connector.find_user("ana@acme.test")
    assert active is not None and active["id"] == "U2"


def test_okta_people_includes_non_active_states_and_checks_termination_and_unexplained() -> None:
    seen_filters: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/iam/assignees/users":
            return httpx.Response(200, json=[])
        if path == "/api/v1/users":
            flt = request.url.params.get("filter", "")
            seen_filters.append(flt)
            if "LOCKED_OUT" in flt:
                return httpx.Response(200, json=[{
                    "id": "u-locked",
                    "status": "LOCKED_OUT",
                    "profile": {"firstName": "Bob", "lastName": "Lock", "email": "bob@acme.test", "terminationDate": "2026-01-01"},
                }])
            return httpx.Response(200, json=[])
        raise AssertionError(path)

    okta = OktaConnector("https://acme.okta.test", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    people = okta.people()
    assert any(p.id == "u-locked" and p.status == "locked_out" for p in people)
    assert any("LOCKED_OUT" in f and "RECOVERY" in f and "PASSWORD_EXPIRED" in f for f in seen_filters)

    now = datetime(2026, 1, 10, 12, 0)
    issues = termination_issues(people, "terminationDate", now)
    assert any(i.code == "active_after_termination" and "u-locked" in i.people for i in issues)

    # unexplained_results also catches locked_out / recovery / password_expired users in a baseline group.
    class _World:
        def supported_apps(self) -> set[str]:
            return set()

        def people(self) -> list[Person]:
            return [Person("u-locked", "Bob", "bob@acme.test", "locked_out", {"dept": "sales"})]

        def idp_group(self, group: str) -> set[str]:
            return {"u-locked"}

        def push_mapping(self, group: str, app: str | None = None):
            raise NotImplementedError

        def rule_status(self, baseline_id: str, group: str | None = None) -> str:
            return "active"

        def observe(self, target: GrantTarget, person_id: str):
            raise NotImplementedError

    spec = Spec(
        tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e",
        sla_minutes=60,
        baselines=(Baseline(id="b1", when='dept == "eng"', grants=(GrantTarget(app="slack", group="eng"),)),),
        raw={},
    )
    unexplained = unexplained_results(spec, _World())
    assert len(unexplained) == 1 and unexplained[0].person_id == "u-locked"
