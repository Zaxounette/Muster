"""D3: a federation binding names the Workforce Identity pool's group."""

from __future__ import annotations

import httpx
import yaml

from muster.connectors.base import Person
from muster.connectors.gcp import GcpConnector, GcpPlugin, federation_member_matches
from muster.spec import GrantTarget, parse_spec

POOL = "principalSet://iam.googleapis.com/locations/global/workforcePools/{pool}/group/{group}"


def test_the_member_forms_that_count():
    target = GrantTarget(app="gcp", group="eng-platform", path="federation", pool="acme-pool")
    yes = POOL.format(pool="acme-pool", group="eng-platform")
    assert federation_member_matches(yes, target, "eng-platform@acme.test")
    # The prefix and the pool ignore case; the group value must match exactly (C2).
    assert federation_member_matches(yes.replace("iam.googleapis.com", "IAM.googleapis.com")
                                     .replace("acme-pool", "ACME-POOL"), target, "")
    other_case = POOL.format(pool="acme-pool", group="Eng-Platform")
    assert not federation_member_matches(other_case, target, "")
    assert federation_member_matches(other_case, target, "", exact=False)
    assert not federation_member_matches(POOL.format(pool="other-pool", group="eng-platform"), target, "")
    assert not federation_member_matches(POOL.format(pool="acme-pool", group="eng"), target, "")
    assert federation_member_matches("group:eng-platform@acme.test", target, "eng-platform@acme.test")  # as before
    # No pool in the spec: the group in any pool.
    loose = GrantTarget(app="gcp", group="eng-platform", path="federation")
    assert federation_member_matches(POOL.format(pool="other-pool", group="eng-platform"), loose, "")
    # The pool maps another value from the IdP (for example a group id).
    mapped = GrantTarget(app="gcp", group="eng-platform", path="federation", pool="acme-pool",
                         principal_group="00g1a2b3")
    assert federation_member_matches(POOL.format(pool="acme-pool", group="00g1a2b3"), mapped, "")
    assert not federation_member_matches(yes, mapped, "")
    # An attribute principal set is not this group.
    assert not federation_member_matches(
        "principalSet://iam.googleapis.com/locations/global/workforcePools/acme-pool/attribute.department/eng",
        loose, "")


def test_the_federation_step_reads_the_pool_binding():
    member = POOL.format(pool="acme-pool", group="eng-platform")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"bindings": [
            {"role": "roles/viewer", "members": [member]},
            {"role": "roles/editor", "members": [member], "condition": {"title": "temporary"}},
        ]})

    class Groups:
        def group_email(self, group: str) -> str:
            return f"{group}@acme.test"

        def group_members(self, group: str) -> set[str]:
            return set()

    gcp = GcpPlugin(GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler))), Groups())
    person = Person("u1", "Ana", "ana@acme.test", "active", {})
    viewer = GrantTarget(app="gcp", group="eng-platform", path="federation", binding="roles/viewer",
                         scope="projects/p1", pool="acme-pool")
    assert gcp.observe(viewer, person).actual == "resolves"
    # A conditional binding is not proof (as for the group path).
    editor = GrantTarget(app="gcp", group="eng-platform", path="federation", binding="roles/editor",
                         scope="projects/p1", pool="acme-pool")
    assert gcp.observe(editor, person).actual == "missing"


def test_the_spec_keeps_pool_and_principal_group():
    spec = parse_spec(yaml.safe_load("""
tenant: acme
sla_minutes: 60
baselines:
  - id: eng
    when: 'department == "Eng"'
    grant:
      - {app: gcp, path: federation, group: eng-platform, binding: roles/viewer, scope: projects/p1,
         pool: acme-pool, principal_group: 00g1}
"""))
    target = spec.baselines[0].grants[0]
    assert (target.pool, target.principal_group) == ("acme-pool", "00g1")
