"""D2: people who hold a target on the app side that no baseline or IdP group explains."""

from __future__ import annotations

from dataclasses import replace

import httpx
from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.db import get_session_factory
from muster.evaluate import downstream_extra_issues
from muster.models import Finding
from muster.service import reconcile
from muster.spec import GrantTarget


def test_only_people_added_in_the_app_are_extra():
    spec, world = get_spec(), DemoDataWorld(leavers=True)
    found = [(pid, issue) for pid, issue in downstream_extra_issues(spec, world)]
    assert [(i.code, i.subject, i.app, i.people) for _, i in found] == [
        ("extra_app_member", "seven.ofnine@acme.test in eng-platform", "workspace", ("u-seven",))]
    assert found[0][0] == "downstream"
    # Without the lifecycle demo the synthetic apps cannot list members: nothing.
    assert downstream_extra_issues(spec, DemoDataWorld()) == []


def test_idp_members_and_leavers_are_left_to_their_own_checks():
    spec = get_spec()
    world = DemoDataWorld(leavers=True)
    target_people = {p.id: p for p in world.people()}
    extra = {"seven.ofnine@acme.test",  # added by hand: extra
             target_people["u-sisko"].email,  # a leaver: the exit checks own it
             "outsider@partner.example"}  # nobody we know: still extra, no person
    world.app_members = lambda target: (  # type: ignore[method-assign]
        extra if (target.app, target.group) == ("workspace", "eng-platform") else None)
    subjects = sorted(i.subject for _, i in downstream_extra_issues(spec, world))
    assert subjects == ["outsider@partner.example in eng-platform", "seven.ofnine@acme.test in eng-platform"]


def test_gcp_lists_people_bound_directly_to_the_role():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"bindings": [
            {"role": "roles/viewer", "members": ["group:eng@acme.test", "user:Bo@acme.test", "serviceAccount:x@p"]},
            {"role": "roles/viewer", "members": ["user:temp@acme.test"], "condition": {"title": "until Friday"}},
            {"role": "roles/editor", "members": ["user:ed@acme.test"]},
        ]})

    gcp = GcpPlugin(GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(handler))), None)
    target = GrantTarget(app="gcp", group="eng", path="group", binding="roles/viewer", scope="projects/p1")
    assert gcp.app_members(target) == {"bo@acme.test"}
    assert gcp.app_members(replace(target, path="federation")) is None


def test_the_row_in_the_synthetic_tenant(client):
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld(leavers=True))
        from muster.models import Risk

        rows = session.execute(select(Finding.type_id, Risk.person_id, Risk.app).join(
            Risk, Risk.id == Finding.risk_id).where(Finding.type_id == "extra_app_member")).all()
        assert rows == [("extra_app_member", "u-seven", "workspace")]
    finally:
        session.close()
        session = get_session_factory()()
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()
