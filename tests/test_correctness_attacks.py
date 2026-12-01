"""Security review Q10 (#9, area 8): correctness attacks.

Tests that a vendor-side attacker or misconfiguration cannot trick Muster into
reporting a false pass (``conformant`` when access is broken, or exit ``ok``
when access remains).
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from muster.changes import store_events, touches
from muster.connectors.base import ConnectorError, Observation, Person, PushMapping
from muster.connectors.gcp import GcpConnector, GcpPlugin, federation_member_matches, role_holding
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ChangeEvent
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.connectors.workspace import NEST_DEPTH, WorkspaceConnector, WorkspacePlugin
from muster.evaluate import LeaverInput, MoverInput, evaluate, evaluate_exits, evaluate_revocations
from muster.models import Base, ChangeEventRow
from muster.spec import Baseline, GrantTarget, Spec, evaluate_when


def _person(pid: str = "u1", email: str = "ana@acme.test", status: str = "active",
            attrs: dict[str, object] | None = None) -> Person:
    return Person(id=pid, name="Ana", email=email, status=status, attributes=attrs or {"dept": "eng"})


# ---------------------------------------------------------------------------
# Finding 1: Empty / missing email matching bots or list endpoints
# ---------------------------------------------------------------------------


def test_slack_empty_email_does_not_match_bot_or_pass_exit() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return httpx.Response(200, json={
                "ok": True,
                "members": [
                    {"id": "B1", "is_bot": True, "deleted": False, "profile": {}},
                    {"id": "U1", "deleted": False, "profile": {"email": "ana@acme.test"}},
                ],
            })
        raise AssertionError(request.url.path)

    connector = SlackConnector("xoxb-test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = SlackPlugin(connector)
    assert connector.find_user("") is None
    assert connector.find_user("   ") is None

    no_email = _person(email="")
    target = GrantTarget(app="slack", group="eng", path="seat")
    obs = plugin.observe(target, no_email)
    assert obs.stages[0].status == "unk"

    exit_obs = plugin.observe_exit(target, no_email)
    assert exit_obs.stages[0].status == "unk"
    assert exit_obs.actual != "removed"


def test_workspace_empty_email_does_not_hit_users_list_and_return_active() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/admin/directory/v1/users/":
            # Google Directory /users/ lists all users with HTTP 200 (no archived/suspended keys).
            return httpx.Response(200, json={"users": [{"primaryEmail": "other@acme.test"}]})
        if request.url.path.endswith("/members"):
            return httpx.Response(200, json={"members": []})
        raise AssertionError(request.url.path)

    connector = WorkspaceConnector(
        lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    plugin = WorkspacePlugin(connector)
    with pytest.raises(ConnectorError):
        connector.user_state("")

    no_email = _person(email="")
    target = GrantTarget(app="workspace", group="eng", role="member")
    obs = plugin.observe(target, no_email)
    assert obs.stages[0].status == "unk"

    exit_obs = plugin.observe_exit(target, no_email)
    assert exit_obs.stages[0].status == "unk"
    assert exit_obs.actual != "removed"


# ---------------------------------------------------------------------------
# Finding 2: Truncated pagination silently treated as complete
# ---------------------------------------------------------------------------


def test_workspace_truncated_pagination_raises_connector_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "a@acme.test"}], "nextPageToken": "more"})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [{"email": "g@acme.test"}], "nextPageToken": "more"})
        if path.endswith("/admin"):
            return httpx.Response(200, json={"items": [], "nextPageToken": "more"})
        if path.endswith("/entries:list"):
            return httpx.Response(200, json={"entries": [], "nextPageToken": "more"})
        raise AssertionError(path)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    connector = WorkspaceConnector(
        lambda: "t", "acme.test", client=client, reports_token=lambda: "r",
        logging_token=lambda: "l", audit_organization="123", logging_client=client,
    )
    with pytest.raises(ConnectorError):
        connector.list_users()
    with pytest.raises(ConnectorError):
        connector.list_groups()
    with pytest.raises(ConnectorError):
        connector.changes(datetime(2026, 1, 1), datetime(2026, 1, 2))

    reports_only = WorkspaceConnector(
        lambda: "t", "acme.test", client=client, reports_token=lambda: "r",
    )
    with pytest.raises(ConnectorError):
        reports_only.changes(datetime(2026, 1, 1), datetime(2026, 1, 2))


def test_gcp_truncated_pagination_raises_connector_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"workforcePools": [{"name": "p1"}], "nextPageToken": "more"})

    connector = GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(ConnectorError):
        connector.workforce_pools("123")


def test_okta_truncated_changes_raises_connector_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"uuid": "e1", "published": "2026-01-01T00:00:00Z", "eventType": "group.user_membership.add"}],
            headers={"Link": '<https://acme.okta.com/api/v1/logs?after=next>; rel="next"'},
        )

    connector = OktaConnector("https://acme.okta.com", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(ConnectorError):
        connector.changes(datetime(2026, 1, 1), datetime(2026, 1, 2))


# ---------------------------------------------------------------------------
# Finding 3: Workspace nested group depth limit false-passes mover checks
# ---------------------------------------------------------------------------


def test_workspace_depth_limit_does_not_false_pass_mover() -> None:
    chain: dict[str, list[dict[str, str]]] = {
        f"g{i}@acme.test": [{"email": f"g{i + 1}@acme.test", "type": "GROUP", "role": "MEMBER"}]
        for i in range(NEST_DEPTH + 2)
    }
    chain[f"g{NEST_DEPTH + 2}@acme.test"] = [{"email": "ana@acme.test", "type": "USER", "role": "MEMBER"}]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/members"):
            key = path.split("/groups/")[1].split("/")[0]
            return httpx.Response(200, json={"members": chain.get(key, [])})
        if "/users/" in path:
            return httpx.Response(200, json={"primaryEmail": "ana@acme.test", "suspended": False})
        raise AssertionError(path)

    connector = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = WorkspacePlugin(connector)
    target = GrantTarget(app="workspace", group="g0", role="member")
    ana = _person()

    class _MoverWorld:
        def supported_apps(self) -> set[str]:
            return {"workspace"}

        def people(self) -> list[Person]:
            return [ana]

        def idp_group(self, group: str) -> set[str]:
            return set()  # removed from IdP group, still in nested Workspace group at depth > 10

        def push_mapping(self, group: str, app: str | None = None):
            return PushMapping("ok", "ok", "ok")

        def rule_status(self, baseline_id: str, group: str | None = None) -> str:
            return "active"

        def observe(self, t: GrantTarget, person_id: str) -> Observation:
            return plugin.observe(t, ana)

    spec = Spec(
        tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e",
        sla_minutes=60,
        baselines=(Baseline(id="b1", when='dept == "eng"', grants=(target,)),),
        raw={},
    )
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC).replace(tzinfo=None)
    results = evaluate_revocations(spec, _MoverWorld(), [
        MoverInput(person=ana, baseline_id="b1", old_when='dept == "eng"', target=target, since=now),
    ], now)
    assert len(results) == 1
    assert results[0].result == "unverifiable"


# ---------------------------------------------------------------------------
# Finding 4: Change correlation Unicode / IDNA / case mismatch
# ---------------------------------------------------------------------------


def test_changes_touches_matches_unicode_and_idna_groups() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)
    now = datetime(2026, 1, 1, 12, 0)
    with SessionLocal() as session:
        store_events(session, "acme", "okta", [
            ChangeEvent(
                external_id="ev1",
                occurred_at=now,
                actor="admin@acme.test",
                action="group.user_membership.add",
                summary="added",
                groups=("Cafe\u0301@xn--bcher-kva.example",),
                people=(),
            ),
        ])
        session.commit()
        row = session.get(ChangeEventRow, session.query(ChangeEventRow).first().id)
        assert row is not None
        assert touches(row, "cafe\u0301@bücher.example", None)


def test_slack_find_user_group_matches_unicode_nfd_vs_nfc() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={
                "ok": True,
                "usergroups": [{"id": "S1", "handle": "cafe\u0301", "name": "Cafe\u0301", "users": ["U1"]}],
            })
        raise AssertionError(request.url.path)

    connector = SlackConnector("xoxb-test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert connector.find_user_group("café") is not None


# ---------------------------------------------------------------------------
# Finding 5: Dual GCP identities (Google group bound on federation target) on exit
# ---------------------------------------------------------------------------


def test_gcp_federation_exit_checks_dual_workspace_group_binding() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(":getIamPolicy"):
            return httpx.Response(200, json={
                "bindings": [
                    {
                        "role": "roles/viewer",
                        "members": [
                            "principalSet://iam.googleapis.com/locations/global/workforcePools/bw-test/group/eng",
                            "group:eng@acme.test",
                        ],
                    }
                ]
            })
        raise AssertionError(path)

    class _Groups:
        def group_email(self, group: str) -> str:
            return f"{group}@acme.test"

        def group_members(self, group: str) -> set[str]:
            return {"ana@acme.test"}

    connector = GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(connector, _Groups())
    target = GrantTarget(app="gcp", group="eng", path="federation", binding="roles/viewer",
                         scope="projects/p1", pool="bw-test")
    obs = plugin.observe_exit(target, _person(status="suspended"))
    assert any(s.status == "drift" for s in obs.stages)
    assert obs.actual == "access remains"


# ---------------------------------------------------------------------------
# Finding 6: Okta _group_id unescaped filter and unverified limit=1 match
# ---------------------------------------------------------------------------


def test_okta_group_id_escapes_quotes_and_verifies_name() -> None:
    seen_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_params.append(dict(request.url.params))
        return httpx.Response(200, json=[
            {"id": "g-wrong", "profile": {"name": "other-group"}},
            {"id": "g-right", "profile": {"name": 'eng "core"'}},
        ])

    connector = OktaConnector("https://acme.okta.com", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    gid = connector._group_id('eng "core"')
    assert gid == "g-right"
    assert '\\"' in seen_params[0]["search"]


# ---------------------------------------------------------------------------
# Invariant regression tests (already hold)
# ---------------------------------------------------------------------------


def test_invariants_outage_never_passes_and_missing_attr_never_matches() -> None:
    assert not evaluate_when('dept != "sales"', {"dept": None})
    assert not evaluate_when('not (dept == "sales")', {"dept": ""})
    assert not evaluate_when('dept == "eng"', {})

    assert not federation_member_matches(
        "principalSet://iam.googleapis.com/locations/global/workforcePools/p/group/Eng",
        GrantTarget(app="gcp", group="eng", path="federation", pool="p"),
        "eng@acme.test",
        exact=True,
    )
    state, _ = role_holding({
        "allowPolicyExplanation": {
            "explainedPolicies": [{
                "fullResourceName": "//cloudresourcemanager.googleapis.com/projects/p1",
                "bindingExplanations": [{
                    "role": "roles/viewer",
                    "combinedMembership": {"membership": "MEMBERSHIP_MATCHED"},
                    "condition": {"expression": "request.time < timestamp('2027-01-01T00:00:00Z')"},
                }],
            }],
        },
    }, "roles/viewer")
    assert state == "conditional"

    ana = _person(status="suspended")
    target = GrantTarget(app="custom", group="eng")

    class _NoExitWorld:
        def supported_apps(self) -> set[str]:
            return {"custom"}

        def people(self) -> list[Person]:
            return [ana]

        def idp_group(self, group: str) -> set[str]:
            return {"u1"}

        def push_mapping(self, group: str, app: str | None = None):
            return PushMapping("ok", "ok", "ok")

        def rule_status(self, baseline_id: str, group: str | None = None) -> str:
            return "active"

        def observe(self, t: GrantTarget, person_id: str) -> Observation:
            raise RuntimeError("boom")

    spec = Spec(
        tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", sla_minutes=60,
        baselines=(Baseline(id="b1", when='dept == "eng"', grants=(target,)),),
        raw={},
    )
    now = datetime(2026, 1, 1, 12, 0)
    active_ana = _person(status="active")

    class _ErrorWorld(_NoExitWorld):
        def people(self) -> list[Person]:
            return [active_ana]

    res = evaluate(spec, _ErrorWorld())
    assert res[0].result == "unverifiable"

    exits = evaluate_exits(spec, _NoExitWorld(), [
        LeaverInput(person=ana, left_at=now, targets=(("b1", target),)),
    ], now)
    assert exits[0].result == "unverifiable"
