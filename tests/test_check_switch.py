"""M9: Settings > Checks: groups, and a check that is off reports nothing."""

from __future__ import annotations

from sqlalchemy import select

from muster.db import get_session_factory
from muster.models import AuditEvent, Finding, Risk


def _open_of(type_id: str) -> int:
    with get_session_factory()() as session:
        return len(session.execute(select(Finding).join(Risk, Risk.id == Finding.risk_id).where(
            Risk.type_id == type_id, Finding.status == "open")).all())


def test_each_check_has_a_group(client):
    body = client.get("/api/v1/finding-types").json()
    ids = {g["id"] for g in body["groups"]}
    assert ids == {"rules", "people", "apps", "limits"}
    assert all(t["group"] in ids for t in body["types"])
    assert all(t["enabled"] is True for t in body["types"])
    by_id = {t["id"]: t for t in client.get("/api/v1/finding-types", params={"all": "true"}).json()["types"]}
    assert by_id["rule_capacity"]["group"] == "limits"
    assert by_id["group_self_join"]["group"] == "rules"


def test_a_check_that_is_off_closes_its_issues(client):
    with get_session_factory()() as session:
        type_id = session.scalars(select(Risk.type_id).join(Finding, Finding.risk_id == Risk.id)
                                  .where(Finding.status == "open", Risk.type_id.is_not(None))).first()
    assert type_id and _open_of(type_id) > 0
    assert client.put(f"/api/v1/finding-types/{type_id}/enabled", json={"enabled": False}).status_code == 200
    assert client.post("/api/v1/reconcile").status_code in (200, 202)
    assert _open_of(type_id) == 0
    listed = {t["id"]: t for t in client.get("/api/v1/finding-types", params={"all": "true"}).json()["types"]}
    assert listed[type_id]["enabled"] is False
    # On again: the next check reports it again.
    assert client.put(f"/api/v1/finding-types/{type_id}/enabled", json={"enabled": True}).status_code == 200
    client.post("/api/v1/reconcile")
    assert _open_of(type_id) > 0
    with get_session_factory()() as session:
        actions = [e.action for e in session.scalars(select(AuditEvent).where(AuditEvent.target_id == type_id))]
    assert "check.off" in actions and "check.on" in actions


def test_an_access_kind_cannot_be_turned_off(client):
    assert client.put("/api/v1/finding-types/stuck/enabled", json={"enabled": False}).status_code == 404
