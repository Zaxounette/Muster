"""C1: effective access on the Google-group path (Policy Troubleshooter)."""

from __future__ import annotations

import json

import httpx

from muster.connectors.base import Person
from muster.connectors.gcp import (
    CallBudget,
    EffectiveAccess,
    GcpConnector,
    GcpPlugin,
    full_resource_name,
    pick_permission,
    remedy,
)
from muster.connectors.plugin import RemedyContext, TestReadContext
from muster.evaluate import HopResult, _verification
from muster.spec import GrantTarget

TARGET = GrantTarget(app="gcp", group="eng-platform", binding="roles/viewer", scope="projects/p1")
ANA = Person(id="u1", email="Ana@acme.test", name="Ana", status="active", attributes={})


def _connector(answer, seen=None) -> GcpConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.method, request.url.host, request.url.path,
                         json.loads(request.content) if request.content else None))
        if request.url.path == "/v1/projects/p1:getIamPolicy":
            return httpx.Response(200, json={"bindings": [
                {"role": "roles/viewer", "members": ["group:eng-platform@acme.test"]}]})
        if request.url.path == "/v1/roles/viewer":
            return httpx.Response(200, json={"includedPermissions": ["compute.instances.list",
                                                                     "resourcemanager.projects.get"]})
        if request.url.path == "/v3/iam:troubleshoot":
            return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)
        raise AssertionError(request.url)
    return GcpConnector(lambda: "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))


class _Groups:
    def group_email(self, group):
        return f"{group}@acme.test"


class _Expansion:
    def expand_members(self, group):
        return {"ana@acme.test"}


def _observe(answer, seen=None):
    connector = _connector(answer, seen)
    plugin = GcpPlugin(connector, _Groups(), _Expansion(), EffectiveAccess(connector))
    return plugin.observe(TARGET, ANA)


def test_names_and_permission():
    assert full_resource_name("projects/p1") == "//cloudresourcemanager.googleapis.com/projects/p1"
    assert full_resource_name("folders/12") == "//cloudresourcemanager.googleapis.com/folders/12"
    assert full_resource_name("projects/p1/x") is None and full_resource_name("") is None
    assert pick_permission("projects/p1", ["b.x", "resourcemanager.projects.get"]) == "resourcemanager.projects.get"
    assert pick_permission("folders/1", ["z.y", "b.x"]) == "b.x"
    assert pick_permission("projects/p1", []) is None


P1 = "//cloudresourcemanager.googleapis.com/projects/p1"
ORG = "//cloudresourcemanager.googleapis.com/organizations/9"


def _binding(role, state, members=None, condition=None):
    out = {"role": role, "combinedMembership": {"membership": state},
           "memberships": {m: {"membership": s} for m, s in (members or {}).items()}}
    if condition:
        out["condition"] = condition
    return out


def _answer(*policies, overall="CAN_ACCESS", allow="ALLOW_ACCESS_STATE_GRANTED"):
    return {"overallAccessState": overall, "allowPolicyExplanation": {
        "allowAccessState": allow,
        "explainedPolicies": [{"fullResourceName": r, "bindingExplanations": b} for r, b in policies]}}


HELD = _answer((P1, [_binding("roles/viewer", "MEMBERSHIP_MATCHED",
                              {"group:eng-platform@acme.test": "MEMBERSHIP_MATCHED",
                               "user:bo@acme.test": "MEMBERSHIP_NOT_MATCHED"})]))


def test_a_matched_binding_of_the_role_is_ok_and_the_call_is_a_read():
    seen: list = []
    step = _observe(HELD, seen).stages[-1]
    assert (step.kind, step.status) == ("effective_access", "ok")
    assert step.detail == ("Google says the person holds roles/viewer on projects/p1"
                           " · through group:eng-platform@acme.test")
    call = [s for s in seen if s[2] == "/v3/iam:troubleshoot"][0]
    assert call[0] == "POST" and call[1] == "policytroubleshooter.googleapis.com"
    assert call[3] == {"accessTuple": {"principal": "ana@acme.test", "fullResourceName": P1,
                                       "permission": "resourcemanager.projects.get"}}
    # Every other call is a GET or Resource Manager's getIamPolicy (a read).
    assert all(s[0] == "GET" or s[2].endswith(":getIamPolicy") for s in seen if s is not call)
    assert '"role": "roles/viewer"' in (step.raw or "")


def test_the_role_decides_not_the_permission():
    # Held on a parent: ok, and the detail says where.
    parent = _observe(_answer((P1, []), (ORG, [_binding("roles/viewer", "MEMBERSHIP_MATCHED")]))).stages[-1]
    assert parent.status == "ok" and "from organizations/9" in parent.detail
    # A deny on the asked permission does not matter at role level.
    denied = dict(HELD, overallAccessState="CANNOT_ACCESS",
                  denyPolicyExplanation={"denyAccessState": "DENY_ACCESS_STATE_DENIED"})
    assert _observe(denied).stages[-1].status == "ok"
    # Another role that matches does not count.
    other = _answer((P1, [_binding("roles/owner", "MEMBERSHIP_MATCHED"),
                          _binding("roles/viewer", "MEMBERSHIP_NOT_MATCHED")]))
    step = _observe(other).stages[-1]
    assert (step.kind, step.status) == ("effective_access", "drift")
    assert step.detail == "Google says the person does not hold roles/viewer on projects/p1"


def test_unknown_answers_and_errors_never_decide_the_result():
    cases = [
        (_answer((P1, [_binding("roles/viewer", "MEMBERSHIP_UNKNOWN_INFO")])), "missing_scope"),
        (_answer((P1, []), ("", [])), "missing_scope"),  # a policy the caller cannot read
        (_answer((P1, []), allow="ALLOW_ACCESS_STATE_UNKNOWN_INFO"), "missing_scope"),
        (_answer((P1, [_binding("roles/viewer", "MEMBERSHIP_MATCHED", condition={"expression": "x"})])),
         "conditional_binding"),
        (httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED"}}), "read_failed"),
        (httpx.Response(429, json={}), "read_failed"),
    ]
    for answer, limit in cases:
        step = _observe(answer).stages[-1]
        assert (step.kind, step.status, step.proof_limit) == ("evidence", "unk", limit), answer
    assert "Policy Troubleshooter API" in (_observe(httpx.Response(403)).stages[-1].note or "")


def test_the_budget_stops_calls_and_the_role_is_read_once():
    seen: list = []
    clock = [0.0]
    connector = _connector(HELD, seen)
    effective = EffectiveAccess(connector, CallBudget(2, clock=lambda: clock[0]))
    states = [effective.stage("a@acme.test", "projects/p1", "roles/viewer").kind for _ in range(3)]
    assert states == ["effective_access", "effective_access", "evidence"]
    assert sum(1 for s in seen if s[2] == "/v1/roles/viewer") == 1
    clock[0] = 61.0
    assert effective.stage("a@acme.test", "projects/p1", "roles/viewer").kind == "effective_access"


def test_off_by_default_and_said_in_the_test_read():
    connector = _connector(HELD)
    off = GcpPlugin(connector, _Groups(), _Expansion())
    assert all(s.kind != "effective_access" for s in off.observe(TARGET, ANA).stages)
    context = TestReadContext()
    check = [c for c in off.test_read(context).checks if c.capability == "effective_access"][0]
    assert check.state == "unavailable" and "gcp_effective_access" in check.detail
    on = GcpPlugin(connector, _Groups(), _Expansion(), EffectiveAccess(connector))
    assert [c for c in on.test_read(context).checks if c.capability == "effective_access"][0].state == "ok"


def test_the_step_proves_at_the_app_and_has_a_remedy():
    hops = [HopResult("google_group", "Google group", "ok", "", ""),
            HopResult("iam_binding", "IAM binding", "ok", "", ""),
            HopResult("effective_access", "Effective access", "ok", "", "")]
    assert _verification("conformant", hops) == "verified_at_app"
    assert _verification("conformant", hops[:2]) == "config_and_logs"
    fix = remedy(RemedyContext(hop_kind="effective_access", app="gcp", group="eng-platform", baseline_id="eng"))
    assert fix and "troubleshooter" in (fix.console_url or "")


def test_a_page_id_that_is_not_a_file_name_gets_the_dashboard(tmp_path, monkeypatch):
    """Windows refuses ':' in a file name; a grant page URL must still get index.html."""
    import asyncio

    from starlette.staticfiles import StaticFiles

    from muster.main import DashboardFiles

    (tmp_path / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    files = DashboardFiles(directory=tmp_path, html=True)
    real = StaticFiles.lookup_path

    def lookup(self, path):
        if ":" in path:
            raise OSError(123, "bad file name")
        return real(self, path)

    monkeypatch.setattr(StaticFiles, "lookup_path", lookup)
    scope = {"type": "http", "method": "GET", "headers": []}
    response = asyncio.run(files.get_response("baseline/grants/7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:x:u-1", scope))
    assert response.status_code == 200
