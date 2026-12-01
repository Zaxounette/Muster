"""Focused regression tests for Worker 3 (domain, spec/CEL, IAM/JML, connectors)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from muster.changes import store_events
from muster.config import settings
from muster.connectors import http as vhttp
from muster.connectors.base import Observation, Person, PushMapping, Stage
from muster.connectors.gcp.client import GcpConnector
from muster.connectors.gcp.plugin import GcpPlugin
from muster.connectors.http import RetryTransport
from muster.connectors.okta.client import OktaConnector
from muster.connectors.plugin import (
    AppAssignment,
    AppAssignments,
    ChangeEvent,
    ConfigAuditContext,
    ConfigIssue,
)
from muster.connectors.slack.client import SlackConnector
from muster.connectors.workspace.client import WorkspaceConnector
from muster.evaluate import (
    GrantResult,
    HopResult,
    config_results,
    evaluate,
    find_target,
    grant_id,
    parse_grant_id,
)
from muster.identity import (
    admin_issues,
    join_issues,
    rehire_inherited_access_issues,
    unprovisioned_issues,
)
from muster.leavers import _key as leaver_access_key
from muster.leavers import collect_leavers
from muster.models import Base, DirectoryAccount, utcnow
from muster.pushfail import (
    active_person_push_failures,
    active_push_failures,
    apply_push_failures,
)
from muster.spec import Baseline, GrantTarget, Spec, SpecError, evaluate_when, parse_spec, when_attributes
from muster.spec_baselines import conditions_of
from muster.specdiff import diff_specs

# -- Task 1: Slack SCIM & GCP HTTP retries ------------------------------------


def test_slack_scim_group_members_resolves_user_ids() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/scim/v2/Groups":
            return httpx.Response(200, json={"Resources": [{"id": "G1", "displayName": "eng-platform"}]})
        if request.url.path == "/scim/v2/Groups/G1":
            return httpx.Response(200, json={
                "id": "G1",
                "displayName": "eng-platform",
                "members": [
                    {"value": "U01234567", "display": "Alice Smith"},
                    {"value": "U09999999", "display": "bob@acme.test"},
                    {"value": "carol@acme.test"},
                ],
            })
        if request.url.path == "/scim/v2/Users/U01234567":
            return httpx.Response(200, json={
                "id": "U01234567",
                "userName": "alice",
                "emails": [{"value": "Alice@Acme.Test", "primary": True}],
            })
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    slack = SlackConnector(token="", scim_token="scim-tok", client=client)
    members = slack.group_members("eng-platform")
    assert members == {"alice@acme.test", "bob@acme.test", "carol@acme.test"}
    # Second call uses cached SCIM user email lookup.
    assert slack.group_members("eng-platform") == members
    assert calls.count("/scim/v2/Users/U01234567") == 1


def test_gcp_connector_enables_post_retries() -> None:
    gcp = GcpConnector(token=lambda: "tok")
    transport = gcp._client._transport
    assert isinstance(transport, RetryTransport)
    assert {"GET", "HEAD", "POST"} <= transport.methods


# -- Task 2: Spec, CEL, specdiff, spec_baselines, grant_id --------------------


def test_cel_or_short_circuits_missing_optional_attribute() -> None:
    expr = 'department == "Engineering" || contractor_project == "Alpha"'
    assert evaluate_when(expr, {"department": "Engineering"}) is True
    assert evaluate_when(expr, {"contractor_project": "Alpha"}) is True
    assert evaluate_when(expr, {"department": "Sales"}) is False
    assert evaluate_when(expr, {}) is False
    # Fail-closed preserved for single/negated missing attributes.
    assert evaluate_when('department == "Engineering"', {}) is False
    assert evaluate_when('!(department == "Engineering")', {}) is False
    assert evaluate_when('department != "Sales"', {"department": None}) is False


def test_cel_comprehension_loop_var_not_treated_as_missing_attribute() -> None:
    expr = 'groups.exists(g, g == "eng")'
    assert when_attributes(expr) == {"groups"}
    assert evaluate_when(expr, {"groups": ["eng", "ops"]}) is True
    assert evaluate_when(expr, {"groups": ["sales"]}) is False
    assert evaluate_when(expr, {}) is False


def test_conditions_of_supports_cel_operators() -> None:
    assert conditions_of('department == "Support" && jobLevel in ["L1", "L2"]') == [
        {"attribute": "department", "op": "is", "value": "Support"},
        {"attribute": "jobLevel", "op": "is_one_of", "value": ["L1", "L2"]},
    ]
    assert conditions_of('!(region in ["EMEA", "APAC"])') == [
        {"attribute": "region", "op": "is_not_one_of", "value": ["EMEA", "APAC"]},
    ]
    assert conditions_of('department == "Eng" || department == "Ops"') == [
        {"attribute": "department", "op": "is_one_of", "value": ["Eng", "Ops"]},
    ]
    # Operators inside string literals are preserved verbatim.
    assert conditions_of('department == "R&D && Ops!"') == [
        {"attribute": "department", "op": "is", "value": "R&D && Ops!"},
    ]


def test_match_people_returns_sanitized_error(client) -> None:
    resp = client.post("/api/v1/baselines/match", json={"when": "department ==="})
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is False
    assert body["error"]
    assert "Traceback" not in body["error"]
    assert "INVALID_ARGUMENT" not in body["error"]


def test_parse_spec_rejects_duplicate_ids_and_unknown_keys() -> None:
    valid = {
        "tenant": "acme",
        "baselines": [{
            "id": "eng",
            "when": 'department == "Eng"',
            "grant": [{
                "app": "gcp", "group": "eng", "path": "federation",
                "binding": "roles/viewer", "scope": "projects/p", "pool": "wf",
                "principal_group": "eng", "expected_ou": "/Eng",
            }],
        }],
    }
    spec = parse_spec(valid)
    assert spec.baselines[0].id == "eng"

    with pytest.raises(SpecError, match="duplicate baseline id"):
        parse_spec({
            "tenant": "acme",
            "baselines": [valid["baselines"][0], valid["baselines"][0]],
        })

    with pytest.raises(SpecError, match="unknown spec key"):
        parse_spec({**valid, "unexpected_top": 1})

    with pytest.raises(SpecError, match="unknown key"):
        parse_spec({
            "tenant": "acme",
            "baselines": [{**valid["baselines"][0], "bogus": True}],
        })

    with pytest.raises(SpecError, match="unknown grant key"):
        parse_spec({
            "tenant": "acme",
            "baselines": [{
                "id": "eng",
                "when": 'department == "Eng"',
                "grant": [{"app": "workspace", "group": "eng", "unknown_field": "x"}],
            }],
        })


def test_specdiff_and_leavers_detect_binding_and_scope_changes() -> None:
    viewer = GrantTarget(app="gcp", group="eng", path="group", binding="roles/viewer", scope="projects/p1")
    owner = GrantTarget(app="gcp", group="eng", path="group", binding="roles/owner", scope="projects/p1")
    s1 = Spec(tenant="acme", sla_minutes=60, baselines=(Baseline("eng", 'dept == "Eng"', (viewer,)),), raw={})
    s2 = Spec(tenant="acme", sla_minutes=60, baselines=(Baseline("eng", 'dept == "Eng"', (owner,)),), raw={})
    people = [Person(id="u1", name="Alice", email="alice@acme.test", status="active", attributes={"dept": "Eng"})]
    diff = diff_specs(s1, s2, people)
    assert diff["summary"]["gains"] == 1
    assert diff["summary"]["losses"] == 1
    assert leaver_access_key(grant_id("acme", s1.baselines[0], viewer, "u1"), s1) != \
        leaver_access_key(grant_id("acme", s2.baselines[0], owner, "u1"), s2)


def test_grant_id_escapes_colons_in_segments() -> None:
    t = GrantTarget(app="workspace", group="team:eng", path="auto")
    b = Baseline(id="eng", when="true", grants=(t,))
    gid = grant_id("acme", b, t, "user:123")
    assert "%3A" in gid
    parsed = parse_grant_id(gid)
    assert parsed == ("eng", "workspace", "auto", "team:eng", "", "user:123")
    assert find_target(b.grants, gid) is t


# -- Task 3: IAM / JML correctness & connector scaling ------------------------


def test_identity_normalizes_mixed_case_idp_emails() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    class _World:
        def app_assignments(self, app: str) -> AppAssignments:
            return AppAssignments(
                app=app,
                users=(AppAssignment(user_id="u1", email="ALICE@ACME.TEST", status="PROVISIONED"),),
            )

    with Session(engine) as session:
        session.add_all([
            DirectoryAccount(
                id="idp:1", tenant="acme", source="okta", app="idp",
                external_id="u1", email="Alice@Acme.Test", name="Alice Smith", status="active",
            ),
            DirectoryAccount(
                id="ws:1", tenant="acme", source="workspace", app="workspace",
                external_id="g1", email="alice@acme.test", name="Alice Smith", status="active",
                privilege="Super Admin",
            ),
        ])
        session.commit()
        joins = join_issues(session, "acme")
        assert not [i for _, i in joins if i.code == "email_mismatch"]
        admins = admin_issues(session, "acme")
        assert len(admins) == 1 and admins[0][1].people == ("u1",)
        unprov, _, _ = unprovisioned_issues(session, "acme", _World())
        assert unprov == []


def test_still_active_statuses_not_misclassified_as_leavers() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC).replace(tzinfo=None)
    people = [
        Person(id="u-lock", name="Locked", email="lock@acme.test", status="locked_out", attributes={"dept": "Eng"}),
        Person(id="u-stage", name="Staged", email="stage@acme.test", status="staged", attributes={"dept": "Eng"}),
        Person(id="u-prov", name="Prov", email="prov@acme.test", status="provisioned", attributes={"dept": "Eng"}),
        Person(id="u-left", name="Left", email="left@acme.test", status="deprovisioned",
               status_changed=now - timedelta(hours=1), attributes={"dept": "Eng"}),
    ]
    spec = Spec(
        tenant="acme", sla_minutes=60, raw={},
        baselines=(Baseline("eng", 'dept == "Eng"', (GrantTarget(app="workspace", group="eng"),)),),
    )

    class _World:
        def people(self) -> list[Person]:
            return people

        def idp_group(self, group: str) -> set[str]:
            return {"u-lock", "u-stage", "u-prov"}

        def rule_status(self, baseline_id: str, group: str | None = None) -> str:
            return "active"

        def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
            return PushMapping("ok", "healthy", "read")

        def observe(self, target: GrantTarget, person_id: str) -> Observation:
            return Observation(stages=(Stage("app_state", "App", "ok", "present", "read"),), expected="x", actual="y")

    with Session(engine) as session:
        leavers = collect_leavers(session, spec, _World(), now)  # type: ignore[arg-type]
    assert [lv.person.id for lv in leavers] == ["u-left"]
    results = evaluate(spec, _World())  # type: ignore[arg-type]
    assert {r.person_id for r in results} == {"u-lock", "u-stage", "u-prov"}


def test_rehire_checks_matched_baselines_and_skips_bulk_migration() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)
    old = (now - timedelta(days=120)).isoformat().replace("+00:00", "Z")
    rehire_day = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
    mig_day = (now - timedelta(days=30)).isoformat().replace("+00:00", "Z")

    spec = Spec(
        tenant="acme", sla_minutes=60, raw={},
        baselines=(
            Baseline("eng", 'department == "Eng"', (GrantTarget(app="workspace", group="eng-platform"),)),
            Baseline("sales", 'department == "Sales"', (GrantTarget(app="workspace", group="sales-team"),)),
        ),
    )

    with Session(engine) as session:
        # 5 bulk-migrated users created on the same day + 1 actual rehire created 2 days ago.
        for i in range(5):
            session.add(DirectoryAccount(
                id=f"idp:mig-{i}", tenant="acme", source="okta", app="idp",
                external_id=f"u-mig-{i}", email=f"mig{i}@acme.test", name=f"Mig {i}", status="active",
                raw=json.dumps({"id": f"u-mig-{i}", "created": mig_day, "profile": {"department": "Sales"}}),
            ))
            session.add(DirectoryAccount(
                id=f"ws:mig-{i}", tenant="acme", source="workspace", app="workspace",
                external_id=f"g-mig-{i}", email=f"mig{i}@acme.test", name=f"Mig {i}", status="active",
                raw=json.dumps({"primaryEmail": f"mig{i}@acme.test", "creationTime": old}),
                groups=json.dumps(["eng-platform@acme.test"]),
            ))
        # Rehired into Sales, still holding eng-platform (another baseline's group!).
        session.add(DirectoryAccount(
            id="idp:rehire", tenant="acme", source="okta", app="idp",
            external_id="u-rehire", email="rehire@acme.test", name="Rehire", status="active",
            raw=json.dumps({"id": "u-rehire", "created": rehire_day, "profile": {"department": "Sales"}}),
        ))
        session.add(DirectoryAccount(
            id="ws:rehire", tenant="acme", source="workspace", app="workspace",
            external_id="g-rehire", email="rehire@acme.test", name="Rehire", status="active",
            raw=json.dumps({"primaryEmail": "rehire@acme.test", "creationTime": old}),
            groups=json.dumps(["sales-team@acme.test", "eng-platform@acme.test"]),
        ))
        session.commit()
        issues = rehire_inherited_access_issues(session, "acme", spec)

    assert len(issues) == 1
    assert issues[0][1].subject == "workspace account rehire@acme.test"
    assert "eng-platform@acme.test" in (issues[0][1].item or "")
    assert "sales-team@acme.test" not in (issues[0][1].item or "")


def test_push_failures_scoped_by_app() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = utcnow()

    def _grant(app: str, email: str, group: str) -> GrantResult:
        hops = (
            HopResult("idp_group", "IdP group", "ok", "present", "read"),
            HopResult("push", "Push channel", "ok", "healthy", "read"),
            HopResult("app_state", "App state", "drift", "missing", "read"),
        )
        return GrantResult(
            id=f"t:{app}:{email}:{group}", baseline_id="b", person_id="u1", person_name="Ana",
            person_email=email, app=app, group=group, chain="c", result="drifted", phase=None,
            region=None, verification="verified_at_app", expected="x", actual="y", age_minutes=5, hops=hops,
        )

    with Session(engine) as session:
        store_events(session, "t", "okta", [
            # Slack group push failure should NOT blame Workspace.
            ChangeEvent(
                external_id="e1", occurred_at=now - timedelta(minutes=20), actor="system",
                action="application.provision.group_push.mapping.update.or.delete.failed",
                summary="Slack push failed", groups=("eng-platform",), people=(), outcome="FAILURE",
                raw=json.dumps({"target": [{"type": "AppInstance", "displayName": "Slack", "alternateId": "slack"}]}),
                signal="push_failed",
            ),
            # Workspace person failure followed by Slack person success must NOT clear Workspace failure.
            ChangeEvent(
                external_id="e2", occurred_at=now - timedelta(minutes=15), actor="system",
                action="application.provision.user.push",
                summary="Workspace user failed", groups=(), people=("ana@acme.test",), outcome="FAILURE",
                raw=json.dumps({"target": [{"type": "AppInstance", "displayName": "Google Workspace"}]}),
                signal="push_failed_person",
            ),
            ChangeEvent(
                external_id="e3", occurred_at=now - timedelta(minutes=5), actor="system",
                action="application.provision.user.sync",
                summary="Slack user succeeded", groups=(), people=("ana@acme.test",), outcome="SUCCESS",
                raw=json.dumps({"target": [{"type": "AppInstance", "displayName": "Slack"}]}),
                signal="push_succeeded_person",
            ),
        ])
        session.commit()
        group_fails = active_push_failures(session, "t", now)
        person_fails = active_person_push_failures(session, "t", now)

    assert "slack:eng-platform" in group_fails
    assert ("ana@acme.test", "workspace:*") in person_fails

    slack_g, ws_g, gcp_g = apply_push_failures(
        [_grant("slack", "bo@acme.test", "eng-platform"),
         _grant("workspace", "bo@acme.test", "eng-platform"),
         _grant("gcp", "bo@acme.test", "eng-platform")],
        group_fails, {},
    )
    assert next(h for h in slack_g.hops if h.kind == "push").status == "drift"
    assert next(h for h in ws_g.hops if h.kind == "push").status == "ok"
    assert next(h for h in gcp_g.hops if h.kind == "push").status == "ok"


def test_config_results_does_not_expand_tenant_wide_issue_to_n_users() -> None:
    spec = Spec(tenant="acme", sla_minutes=60, baselines=(), raw={})
    people = [
        Person(id=f"u{i}", name=f"User {i}", email=f"u{i}@acme.test", status="active", attributes={})
        for i in range(10)
    ]

    class _World:
        def people(self) -> list[Person]:
            return people

        def idp_group(self, group: str) -> set[str]:
            return set()

    issue = ConfigIssue(code="unknown_inbound_idp", subject="Legacy SAML IdP", item="active SAML2 IdP")
    rows = config_results(spec, _World(), [("okta", issue)])  # type: ignore[arg-type]
    assert len(rows) == 1
    assert rows[0].person_name == "Legacy SAML IdP"


def test_okta_import_descending_caches_and_inbound_idp_allowlist() -> None:
    requests_seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append((request.url.path, str(request.url.query)))
        if request.url.path == "/api/v1/logs":
            assert "sortOrder=DESCENDING" in str(request.url.query)
            return httpx.Response(200, json=[])
        if request.url.path == "/api/v1/groups":
            return httpx.Response(200, json=[{"id": "g1", "profile": {"name": "eng"}}])
        if request.url.path == "/api/v1/apps/0oa1/users":
            return httpx.Response(200, json=[{"id": "u1", "status": "PROVISIONED", "credentials": {"userName": "a@b.c"}}])
        if request.url.path == "/api/v1/idps":
            return httpx.Response(200, json=[
                {"id": "idp-allowed", "name": "Corporate ADFS", "type": "SAML2", "status": "ACTIVE"},
                {"id": "idp-rogue", "name": "Unknown OIDC", "type": "OIDC", "status": "ACTIVE"},
            ])
        return httpx.Response(200, json=[])

    okta = OktaConnector(
        "https://acme.okta.com", "tok", push_apps="workspace=0oa1",
        inbound_idp_allowlist="idp-allowed",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    okta._import_events(datetime.now(UTC).replace(tzinfo=None))
    assert okta._group_id("eng") == "g1"
    assert okta._group_id("eng") == "g1"
    assert sum(1 for p, _ in requests_seen if p == "/api/v1/groups") == 1
    assert okta.app_assignments("workspace") is not None
    assert okta.app_assignments("workspace") is not None
    assert sum(1 for p, _ in requests_seen if p == "/api/v1/apps/0oa1/users") == 1
    idp_issues = okta._inbound_idp_issues()
    assert [i.subject for i in idp_issues] == ["Unknown OIDC"]


def test_workspace_caches_list_users_clears_404_and_isolates_errors() -> None:
    calls: dict[str, int] = {"users": 0, "members": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users"):
            calls["users"] += 1
            return httpx.Response(200, json={"users": [{"primaryEmail": "a@acme.test", "isAdmin": False}]})
        if request.url.path.endswith("/members"):
            calls["members"] += 1
            if calls["members"] == 1:
                return httpx.Response(404, json={"error": {"code": 404}})
            return httpx.Response(200, json={"members": [{"email": "a@acme.test", "type": "USER", "role": "MEMBER"}]})
        return httpx.Response(500, json={"error": "boom"})

    ws = WorkspaceConnector(token=lambda: "tok", domain="acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert len(ws.list_users()) == 1
    assert len(ws.list_users()) == 1
    assert calls["users"] == 1

    # 404 then 200 clears _last_404.
    assert ws.group_members("eng") == set()
    assert ("eng", False) in ws._last_404
    assert ws.group_members("eng") == {"a@acme.test"}
    assert ("eng", False) not in ws._last_404

    # Error isolation: one failing section records ConfigUnread without aborting config_issues.
    ws._admin_and_fallback_issues = lambda ctx, u: (_ for _ in ()).throw(httpx.ConnectError("boom"))  # type: ignore[method-assign]
    ws.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    assert any(u.what == "Workspace admins and 2SV" for u in ws.config_unread())


def test_gcp_plugin_caches_bindings_and_warns_on_max_projects(caplog) -> None:
    calls = {"bindings": 0, "members": 0}

    class _FakeGcp:
        def bindings_for(self, scope: str, role: str) -> list[dict[str, Any]]:
            calls["bindings"] += 1
            return [{"role": role, "members": ["group:eng@acme.test"]}]

        def service_account_keys(self, project: str) -> list[dict[str, Any]]:
            return []

        def key_creators(self, project: str) -> dict[str, str]:
            return {}

        def service_accounts(self, project: str) -> list[dict[str, Any]]:
            return []

        def bigquery_datasets(self, project: str) -> list[dict[str, Any]]:
            return []

        def hmac_keys(self, project: str) -> list[dict[str, Any]]:
            return []

        def compute_project_metadata(self, project: str) -> dict[str, Any]:
            return {}

        def storage_buckets(self, project: str) -> list[dict[str, Any]]:
            return []

        def workload_identity_pools(self, project: str) -> list[dict[str, Any]]:
            return []

    class _FakeGroups:
        def group_email(self, group: str) -> str:
            return f"{group}@acme.test"

        def group_members(self, group: str) -> set[str]:
            calls["members"] += 1
            return {"alice@acme.test", "bob@acme.test"}

    plugin = GcpPlugin(_FakeGcp(), _FakeGroups())  # type: ignore[arg-type]
    target = GrantTarget(app="gcp", group="eng", path="group", binding="roles/viewer", scope="projects/p1")
    plugin.observe(target, Person("u1", "Alice", "alice@acme.test", "active", {}))
    plugin.observe(target, Person("u2", "Bob", "bob@acme.test", "active", {}))
    assert calls["bindings"] == 1
    assert calls["members"] == 1

    scopes = tuple(f"projects/p-{i:02d}" for i in range(12))
    with caplog.at_level(logging.WARNING, logger="muster.connectors.gcp"):
        plugin.config_issues(ConfigAuditContext(
            attributes=frozenset(), groups=frozenset(), scopes=scopes, active_emails=frozenset({"alice@acme.test"}),
        ))
    assert any("MAX_PROJECTS" in r.message for r in caplog.records)
    assert any(u.what == "GCP project limit" for u in plugin.config_unread())


def test_http_pauses_scoped_by_vendor_and_bucket(monkeypatch) -> None:
    monkeypatch.setattr(settings, "vendor_budgets", "testv=0")
    vhttp.reset_state()
    now = [1000.0]
    wall = [1_800_000_000.0]
    slept: list[float] = []

    def sleep(s: float) -> None:
        slept.append(round(s, 3))
        now[0] += s
        wall[0] += s

    near = {
        "x-rate-limit-limit": "100",
        "x-rate-limit-remaining": "5",
        "x-rate-limit-reset": str(int(wall[0] + 10)),
    }
    responses = [httpx.Response(200, headers=near), httpx.Response(200), httpx.Response(200)]

    def handler(request: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    transport = RetryTransport(
        httpx.MockTransport(handler), "testv", sleep=sleep,
        clock=lambda: now[0], wall=lambda: wall[0], rand=lambda: 0.0,
    )
    c = httpx.Client(transport=transport)
    c.get("https://acme.okta.com/api/v1/logs")
    # Unrelated endpoint (/api/v1/users) must NOT be paused!
    c.get("https://acme.okta.com/api/v1/users")
    assert slept == []
    # Same bucket (/api/v1/logs) IS paused.
    c.get("https://acme.okta.com/api/v1/logs")
    assert slept == [10.0]
    vhttp.reset_state()
