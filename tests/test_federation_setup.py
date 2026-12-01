"""C2: the federation configuration chain (pool, providers, exact group name, 400 groups)."""

from __future__ import annotations

import dataclasses

import httpx

from muster.connectors.base import Person
from muster.connectors.gcp import (
    FederationSetup,
    GcpConnector,
    GcpPlugin,
    pool_verdict,
    remedy,
)
from muster.connectors.plugin import DIRECTORY, RemedyContext, TestReadContext, builtin_plugins, instantiate
from muster.spec import GrantTarget

MEMBER = "principalSet://iam.googleapis.com/locations/global/workforcePools/bw-test/group/{group}"
# The shapes the live pool bw-test returned (2026-11-17).
GROUPS = {"name": "locations/global/workforcePools/bw-test/providers/okta-oidc", "state": "ACTIVE",
          "attributeMapping": {"google.subject": "assertion.sub", "google.groups": "assertion.groups"}}
NO_GROUPS = {"name": "locations/global/workforcePools/bw-test/providers/no-groups", "state": "ACTIVE",
             "attributeMapping": {"google.subject": "assertion.sub"},
             "attributeCondition": "assertion.email.endsWith('@acme.test')"}
POOL = {"name": "locations/global/workforcePools/bw-test", "parent": "organizations/9",
        "state": "ACTIVE", "sessionDuration": "3600s"}
ANA = Person("u1", "Ana", "ana@acme.test", "active", {})


def test_the_pool_verdict():
    status, detail, note = pool_verdict("bw-test", [GROUPS, NO_GROUPS], POOL, "eng-platform")
    assert status == "ok"
    assert detail == "Pool bw-test · provider okta-oidc maps google.groups from assertion.groups"
    assert "Provider no-groups does not map google.groups" in note
    assert "has the condition assertion.email.endsWith('@acme.test')" in note
    assert pool_verdict("bw-test", [NO_GROUPS], POOL, "g")[0] == "drift"
    assert "no active provider" in pool_verdict("bw-test", [dict(GROUPS, disabled=True)], None, "g")[1]
    assert "disabled" in pool_verdict("bw-test", [GROUPS], dict(POOL, disabled=True), "g")[1]
    assert "deleted" in pool_verdict("bw-test", [GROUPS], dict(POOL, state="DELETED"), "g")[1]
    # A SAML attribute is plain; a CEL expression gets a note.
    saml = dict(GROUPS, attributeMapping={"google.groups": "assertion.attributes['groups']"})
    assert pool_verdict("bw-test", [saml], None, "g")[2] is None
    cel = dict(GROUPS, attributeMapping={"google.groups": "assertion.groups.map(g, g.lower())"})
    assert "expression" in pool_verdict("bw-test", [cel], None, "Eng")[2]


class _Groups:
    def group_email(self, group):
        return f"{group}@acme.test"


class _Directory:
    def __init__(self, count):
        self.count, self.calls = count, 0

    def groups_of(self, person):
        self.calls += 1
        return [f"g{i}" for i in range(self.count)]


def _plugin(providers, binding_group="eng-platform", organization="", directory=None, seen=None, clock=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.method, request.url.path, dict(request.url.params)))
        path = request.url.path
        if path.endswith(":getIamPolicy"):
            return httpx.Response(200, json={"bindings": [
                {"role": "roles/viewer", "members": [MEMBER.format(group=binding_group)]}]})
        if path.endswith("/providers"):
            return providers if isinstance(providers, httpx.Response) else httpx.Response(
                200, json={"workforcePoolProviders": providers})
        if path == "/v1/locations/global/workforcePools":
            return httpx.Response(200, json={"workforcePools": [POOL]})
        raise AssertionError(path)
    connector = GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler)))
    setup = FederationSetup(connector, organization, directory, clock=clock)
    return GcpPlugin(connector, _Groups(), federation=setup)


TARGET = GrantTarget(app="gcp", group="eng-platform", path="federation", binding="roles/viewer",
                     scope="projects/p1")


def _stages(plugin, target=TARGET):
    return {s.kind: s for s in plugin.observe(target, ANA).stages}


def test_the_setup_step_reads_the_pool_named_in_the_binding():
    seen: list = []
    stages = _stages(_plugin([GROUPS, NO_GROUPS], organization="9", seen=seen))
    step = stages["federation_config"]
    assert step.status == "ok" and "okta-oidc maps google.groups" in step.detail
    assert '"sessionDuration"' in (step.raw or "")
    assert ("GET", "/v1/locations/global/workforcePools/bw-test/providers") in [(m, p) for m, p, _ in seen]
    assert any(q.get("parent") == "organizations/9" for _, p, q in seen if p.endswith("workforcePools"))
    assert stages["iam_binding"].status == "ok"
    # Every call is a read.
    assert all(m == "GET" or p.endswith(":getIamPolicy") for m, p, _ in seen)


def test_a_broken_chain_is_drift_and_a_failed_read_is_not():
    assert _stages(_plugin([NO_GROUPS]))["federation_config"].status == "drift"
    gone = _stages(_plugin(httpx.Response(404, json={})))["federation_config"]
    assert gone.status == "drift" and gone.detail == "Pool bw-test does not exist"
    denied = [s for s in _plugin(httpx.Response(403, json={})).observe(TARGET, ANA).stages
              if s.name == "Federation setup"][0]
    assert denied.kind == "evidence"
    assert denied.status == "unk" and denied.proof_limit == "read_failed"
    assert "roles/iam.securityReviewer" in (denied.note or "")


def test_the_group_name_must_match_exactly():
    stages = _stages(_plugin([GROUPS], binding_group="Eng-Platform"))
    binding = stages["iam_binding"]
    assert binding.status == "warn" and "upper and lower case" in binding.detail
    assert "make the names the same" in (binding.note or "")
    # The pool is still found and read.
    assert stages["federation_config"].status == "ok"


def test_no_pool_known_is_a_note():
    stages = _stages(_plugin([GROUPS], binding_group="other"))
    assert stages["iam_binding"].status == "drift"
    note = [s for s in _plugin([GROUPS], binding_group="other").observe(TARGET, ANA).stages
            if s.name == "Federation setup"][0]
    assert note.kind == "evidence" and "no pool" in note.detail


def test_more_than_400_groups_is_a_warning_kept_10_minutes():
    directory = _Directory(401)
    clock = [0.0]
    plugin = _plugin([GROUPS], directory=directory, clock=lambda: clock[0])
    stages = plugin.observe(TARGET, ANA).stages
    limit = [s for s in stages if s.name == "Group limit"][0]
    assert limit.kind == "evidence" and limit.status == "warn" and "401 groups" in limit.detail
    plugin.observe(TARGET, ANA)
    assert directory.calls == 1
    assert not [s for s in _plugin([GROUPS], directory=_Directory(400)).observe(TARGET, ANA).stages
                if s.name == "Group limit"]


def test_a_leaver_step_says_how_long_a_session_lasts():
    target = GrantTarget(app="gcp", group="eng-platform", path="federation", binding="roles/viewer",
                         scope="projects/p1", pool="bw-test")
    stages = _plugin([GROUPS], organization="9").observe_exit(target, ANA).stages
    assert "at most 1 hour (the pool's session length)" in stages[1].detail
    assert "until it expires" in _plugin([GROUPS]).observe_exit(target, ANA).stages[1].detail


def test_test_read_remedy_and_directory_order():
    check = [c for c in _plugin([GROUPS], organization="9").test_read(TestReadContext()).checks
             if c.capability == "federation_config"][0]
    assert check.state == "ok" and "1 workforce pool" in check.detail
    fix = remedy(RemedyContext(hop_kind="federation_config", app="gcp", group="g", baseline_id="b"))
    assert fix and "workforce-identity-pools" in (fix.console_url or "")
    # Directory plugins are built first, so the GCP plugin gets the directory.
    plugins = builtin_plugins()
    directory_only = dataclasses.replace(plugins["demo_data"], provides=frozenset({DIRECTORY, "group_directory"}))
    built = instantiate([plugins["gcp"], directory_only], _Settings())
    assert built["gcp"]._federation._directory is built["demo_data"]


class _Settings:
    google_service_account_file = ""
    google_service_account_json = ('{"client_email": "sa@p.iam.gserviceaccount.com", '
                                   '"token_uri": "https://oauth2.googleapis.com/token", "private_key": "k"}')
    gcp_effective_access = False
    google_organization = ""
