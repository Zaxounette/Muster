"""Regression tests for #121 (filter predicate injection & unencoded URL path segments)
and #123 (GCP direct-binding leaver/mover evasion & Workspace nested external group bypass).
"""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from muster.connectors.base import Observation, Person, PushMapping
from muster.connectors.gcp import EffectiveAccess, GcpConnector, GcpPlugin
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext, TestReadContext
from muster.connectors.workspace import WorkspaceConnector
from muster.evaluate import MoverInput, evaluate_revocations
from muster.spec import Baseline, GrantTarget, Spec, SpecError, parse_spec

# ---------------------------------------------------------------------------
# #121: Filter predicate escaping, URL path encoding, and spec field validation
# ---------------------------------------------------------------------------


def test_okta_test_read_escapes_group_filter_and_encodes_app_id() -> None:
    seen_paths: list[str] = []
    seen_searches: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.raw_path.decode())
        if "search" in request.url.params:
            seen_searches.append(request.url.params["search"])
        if request.url.path.startswith("/api/v1/apps/"):
            return httpx.Response(200, json={"id": "a", "label": "App", "status": "ACTIVE", "features": ["GROUP_PUSH"]})
        return httpx.Response(200, json=[])

    okta = OktaConnector(
        "https://acme.okta.test",
        "tok",
        push_app_id="app/../../evil?x=1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    okta.test_read(TestReadContext(groups=('eng" or id pr or "x',)))
    assert any('\\"' in s for s in seen_searches)
    assert any("/api/v1/apps/app%2F..%2F..%2Fevil%3Fx%3D1" in p for p in seen_paths)


def test_workspace_and_gcp_encode_path_segments_and_escape_filters() -> None:
    ws_paths: list[str] = []

    def ws_handler(request: httpx.Request) -> httpx.Response:
        ws_paths.append(request.url.raw_path.decode())
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(ws_handler)))
    ws.group_members("eng/../../other?x=1")
    assert "/admin/directory/v1/groups/eng%2F..%2F..%2Fother%3Fx%3D1@acme.test/members" in ws_paths[0]

    gcp_paths: list[str] = []
    gcp_filters: list[str] = []

    def gcp_handler(request: httpx.Request) -> httpx.Response:
        gcp_paths.append(request.url.raw_path.decode())
        if request.url.path.endswith("/entries:list"):
            import json

            gcp_filters.append(json.loads(request.content.decode())["filter"])
            return httpx.Response(200, json={"entries": []})
        return httpx.Response(200, json={"workforcePoolProviders": []})

    gcp = GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(gcp_handler)))
    gcp.pool_providers("pool/../other?x=1")
    assert "/v1/locations/global/workforcePools/pool%2F..%2Fother%3Fx%3D1/providers" in gcp_paths[0]

    gcp.key_creators('proj" OR logName="other')
    assert '\\"' in gcp_filters[0]


def test_spec_rejects_path_traversal_or_query_chars_in_structured_fields() -> None:
    bad_base = {
        "tenant": "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e",
        "sla_minutes": 60,
        "baselines": [{"id": "b1", "when": 'dept == "eng"', "grant": [{"app": "gcp", "group": "eng", "scope": "projects/p1/../p2"}]}],
    }
    with pytest.raises(SpecError):
        parse_spec(bad_base)

    bad_pool = {
        "tenant": "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e",
        "sla_minutes": 60,
        "baselines": [{"id": "b1", "when": 'dept == "eng"', "grant": [{"app": "gcp", "group": "eng", "path": "federation", "pool": "p1?x=1"}]}],
    }
    with pytest.raises(SpecError):
        parse_spec(bad_pool)


# ---------------------------------------------------------------------------
# #123: GCP direct-binding leaver/mover evasion & Workspace nested external groups
# ---------------------------------------------------------------------------


def test_gcp_observe_exit_detects_direct_user_binding_on_google_group_path() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(":getIamPolicy"):
            return httpx.Response(200, json={
                "bindings": [{"role": "roles/viewer", "members": ["group:eng@acme.test", "user:ana@acme.test"]}],
            })
        raise AssertionError(request.url.path)

    class _Groups:
        def group_email(self, group: str) -> str:
            return f"{group}@acme.test"

        def group_members(self, group: str) -> set[str]:
            return set()  # removed from Google group, but still bound directly via user:ana@acme.test

    gcp = GcpPlugin(GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler))), _Groups())
    target = GrantTarget(app="gcp", group="eng", binding="roles/viewer", scope="projects/p1")
    leaver = Person("u1", "Ana", "ana@acme.test", "suspended", {})
    obs = gcp.observe_exit(target, leaver)
    assert any(s.status == "drift" for s in obs.stages)
    assert obs.actual == "access remains"


def test_evaluate_revocations_includes_effective_access_for_movers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith(":getIamPolicy"):
            return httpx.Response(200, json={
                "bindings": [{"role": "roles/viewer", "members": ["group:eng@acme.test", "user:ana@acme.test"]}],
            })
        if path.endswith("/roles/viewer"):
            return httpx.Response(200, json={"includedPermissions": ["resourcemanager.projects.get"]})
        if path.endswith(":troubleshoot"):
            return httpx.Response(200, json={
                "allowPolicyExplanation": {
                    "explainedPolicies": [{
                        "fullResourceName": "//cloudresourcemanager.googleapis.com/projects/p1",
                        "bindingExplanations": [{
                            "role": "roles/viewer",
                            "combinedMembership": {"membership": "MEMBERSHIP_MATCHED"},
                            "memberships": {"user:ana@acme.test": {"membership": "MEMBERSHIP_MATCHED"}},
                        }],
                    }],
                },
            })
        raise AssertionError(path)

    class _Groups:
        def group_email(self, group: str) -> str:
            return f"{group}@acme.test"

        def group_members(self, group: str) -> set[str]:
            return set()

    conn = GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler)))
    plugin = GcpPlugin(conn, _Groups(), effective=EffectiveAccess(conn))
    ana = Person("u1", "Ana", "ana@acme.test", "active", {"dept": "sales"})
    target = GrantTarget(app="gcp", group="eng", binding="roles/viewer", scope="projects/p1")

    class _World:
        def supported_apps(self) -> set[str]:
            return {"gcp"}

        def people(self) -> list[Person]:
            return [ana]

        def idp_group(self, group: str) -> set[str]:
            return set()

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
    now = datetime(2026, 1, 1, 12, 0)
    results = evaluate_revocations(spec, _World(), [
        MoverInput(person=ana, baseline_id="b1", old_when='dept == "eng"', target=target, since=now),
    ], now)
    assert len(results) == 1
    assert results[0].result == "drifted"
    assert results[0].actual == "old access remains"


def test_workspace_config_issues_detects_nested_external_users_and_external_groups() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "ana@acme.test"}]})
        if path.endswith("/groups/eng@acme.test/members"):
            return httpx.Response(200, json={
                "members": [
                    {"email": "sub@acme.test", "type": "GROUP", "role": "MEMBER"},
                    {"email": "partner@external.org", "type": "GROUP", "role": "MEMBER"},
                ],
            })
        if path.endswith("/groups/sub@acme.test/members"):
            return httpx.Response(200, json={
                "members": [{"email": "outsider@gmail.com", "type": "USER", "role": "MEMBER"}],
            })
        if path.endswith("/groups/partner@external.org/members"):
            return httpx.Response(404, json={})
        if path.endswith("/groups/eng@acme.test") or "groups:lookup" in path:
            return httpx.Response(404, json={})
        raise AssertionError(path)

    ws = WorkspaceConnector(lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    issues = ws.config_issues(ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng"}),
        grants=frozenset({("workspace", "auto", "eng")}),
        scopes=frozenset(),
    ))
    subjects = {i.subject for i in issues if i.code == "group_external_members"}
    assert "outsider@gmail.com" in subjects
    assert "partner@external.org" in subjects
