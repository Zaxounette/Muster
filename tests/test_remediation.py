"""S3: audit trail on evidence (user decision, 2026-11-16; v0.61.0)."""

from __future__ import annotations

from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import Finding, RemediationLink
from muster.service import reconcile


def _push_group(client) -> dict:
    client.post("/api/v1/reconcile")
    return next(g for g in client.get("/api/v1/finding-groups").json()["groups"]
                if g["kind"] == "systemic" and g["root"]["kind"] == "push")


def _clear_links() -> None:
    db = get_session_factory()()
    try:
        for row in db.scalars(select(RemediationLink)):
            db.delete(row)
        db.commit()
    finally:
        db.close()


def test_a_root_cause_carries_its_ticket_links(client):
    _clear_links()
    group = _push_group(client)
    gid = group["id"]
    assert client.post(f"/api/v1/finding-groups/{gid}/links",
                       json={"url": "http://jira.example.com/browse/IT-42"}).status_code == 422  # https only
    assert client.post(f"/api/v1/finding-groups/{gid}/links",
                       json={"url": "javascript:alert(1)//aaaa"}).status_code == 422
    made = client.post(f"/api/v1/finding-groups/{gid}/links",
                       json={"url": "https://jira.example.com/browse/IT-42", "label": "IT-42"})
    assert made.status_code == 201, made.text
    assert client.post(f"/api/v1/finding-groups/{gid}/links",
                       json={"url": "https://jira.example.com/browse/IT-42"}).status_code == 409
    nolabel = client.post(f"/api/v1/finding-groups/{gid}/links",
                          json={"url": "https://acme.slack.com/archives/C1/p123"}).json()
    assert nolabel["label"] == "acme.slack.com"  # the host when no label

    detail = client.get(f"/api/v1/finding-groups/{gid}").json()
    assert [link["label"] for link in detail["links"]] == ["IT-42", "acme.slack.com"]

    assert client.delete(f"/api/v1/finding-groups/{gid}/links/{made.json()['id']}").status_code == 204
    assert [link["label"] for link in client.get(f"/api/v1/finding-groups/{gid}").json()["links"]] == ["acme.slack.com"]
    assert client.post("/api/v1/finding-groups/rc-nope/links",
                       json={"url": "https://jira.example.com/browse/IT-1"}).status_code == 404
    _clear_links()


def test_closed_at_is_set_on_close_and_cleared_on_open():
    class InesRemoved(DemoDataWorld):
        def idp_group(self, group: str) -> set[str]:
            return super().idp_group(group) - ({"u-ines"} if group == "people-ops" else set())

    def ines() -> Finding:
        return next(f for f in session.scalars(select(Finding).where(Finding.type_id == "unexplained_member")))

    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        assert ines().status == "open" and ines().closed_at is None
        reconcile(session, get_spec(), InesRemoved())
        assert ines().status == "closed" and ines().closed_at is not None
        reconcile(session, get_spec(), DemoDataWorld())
        assert ines().status == "open" and ines().closed_at is None
    finally:
        session.close()
