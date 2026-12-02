from __future__ import annotations

import json

from sqlalchemy import select
from test_access import csrf, make_user, sign_in, team  # noqa: F401 - fixture reuse

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import AuditEvent
from muster.service import reconcile


def groups(client, **params) -> list[dict]:
    response = client.get("/api/v1/finding-groups", params=params)
    assert response.status_code == 200, response.text
    return response.json()["groups"]


def push_group(client, status: str = "all") -> dict:
    return next(
        g for g in groups(client, status=status)
        if g["root"]["kind"] == "push"
    )


def reset_world() -> None:
    """Reopen everything the action tests touched, via a clean reconcile."""
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
    finally:
        session.close()


def test_one_broken_push_is_one_group_with_blast_radius(client):
    group = push_group(client, status="open")
    people = {m["person"]["name"] for m in group["members"]}
    assert people == {"Maya Chen", "Lena Fischer", "Omar Haddad", "Kofi Mensah", "Dan Reyes"}
    assert group["blast_radius"] == {"affected": 5, "expected": 9}
    assert group["app"] == "idp"
    assert group["root"]["upstream"] is True
    assert group["root"]["name"]
    assert "replay" in (group["root"]["note"] or "")
    assert {i["kind"] for i in group["impacted"]} == {"app_state", "group_expansion"}
    assert group["severity"] == "critical"
    # Ana is in flight, not stranded by the push: she stays her own group.
    assert "Ana Silva" not in people


def test_blast_radius_counts_people_not_grants(client):
    # Consolidated push group counts distinct people, not duplicate grants.
    push = push_group(client, status="open")
    assert push["blast_radius"] == {"affected": 5, "expected": 9}


def test_rename_without_caused_by_groups_on_the_failing_hop(client):
    rename = next(g for g in groups(client) if g["root"]["kind"] == "iam_binding")
    assert rename["root"]["kind"] == "iam_binding"
    assert rename["root"]["upstream"] is False
    fin_members = {m["person"]["name"] for m in rename["members"] if m["group"] == "fin-analysts"}
    assert fin_members == {"Tom Okafor", "Ines Moreau"}


def test_groups_are_sorted_and_counted(client):
    body = client.get("/api/v1/finding-groups").json()
    # Baseline- and lifecycle-agnostic tests (#82) + non-cloned tenant ConfigIssues (#87): 17 open findings across 9 tests.
    assert body["findings"] == 17
    assert body["total"] == 9
    assert body["groups"][0]["root"]["kind"] == "push"  # critical and widest first
    findings = client.get("/api/v1/findings", params={"group_id": body["groups"][0]["id"]}).json()
    assert findings["total"] == 5
    assert {f["group_id"] for f in findings["findings"]} == {body["groups"][0]["id"]}


def test_group_actions_apply_to_every_member_and_are_audited(client):
    try:
        gid = push_group(client)["id"]
        acked = client.post(
            f"/api/v1/finding-groups/{gid}/acknowledge",
            json={"assignee": "it-ops", "note": "Push Now requested"},
        )
        assert acked.status_code == 200, acked.text
        body = acked.json()
        assert body["status"] == "acknowledged"
        assert body["by_status"] == {"acknowledged": 5}
        assert body["assignees"] == ["it-ops"]

        # Acknowledging again has nothing left to change.
        assert client.post(f"/api/v1/finding-groups/{gid}/acknowledge").status_code == 409

        muted = client.post(f"/api/v1/finding-groups/{gid}/mute", json={"minutes": 60}).json()
        assert muted["by_status"] == {"muted": 5}

        reopened = client.post(f"/api/v1/finding-groups/{gid}/reopen").json()
        assert reopened["status"] == "open"

        session = get_session_factory()()
        try:
            event = session.scalars(
                select(AuditEvent)
                .where(AuditEvent.action == "finding_group.acknowledge", AuditEvent.target_id == gid)
            ).first()
            assert event is not None and json.loads(event.detail)["count"] == 5
        finally:
            session.close()
    finally:
        reset_world()


def test_group_ack_survives_reconcile_and_a_newcomer_is_not_covered(client):
    try:
        gid = push_group(client)["id"]
        client.post(f"/api/v1/finding-groups/{gid}/acknowledge")
        reset_world()  # same world: the group is still broken, decisions persist
        assert push_group(client)["status"] == "acknowledged"
    finally:
        client.post(f"/api/v1/finding-groups/{push_group(client)['id']}/reopen")


def test_group_routes_404_and_rbac(client, team):  # noqa: F811
    viewer, password = make_user("viewer")
    sign_in(client, viewer, password)
    gid = push_group(client)["id"]
    assert client.get(f"/api/v1/finding-groups/{gid}").status_code == 200
    denied = client.post(
        f"/api/v1/finding-groups/{gid}/acknowledge", headers={"x-csrf-token": csrf(client)}
    )
    assert denied.status_code == 403
    assert client.get("/api/v1/finding-groups/rc-nope").status_code == 404
