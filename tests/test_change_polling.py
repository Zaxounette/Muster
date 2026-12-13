"""A3: the System Log as a polling change feed, and rechecks after a change."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import delete

from muster.changes import RECHECK_AFTER, ingest_changes, recheck_apps
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ChangeEvent
from muster.db import get_session_factory
from muster.models import ChangeEventRow, Grant, Watermark, utcnow

ITEM = {
    "uuid": "a3-0001", "published": "2026-11-17T09:58:00.000Z",
    "eventType": "group.user_membership.remove", "displayMessage": "Remove user from group membership",
    "actor": {"alternateId": "okta-admin@acme.test"}, "outcome": {"result": "SUCCESS"},
    "target": [{"type": "User", "alternateId": "nyota.uhura@acme.test"},
               {"type": "UserGroup", "displayName": "app-support-l1"}],
}
BASE = "https://acme.okta.com"


def _okta(handler) -> OktaConnector:
    return OktaConnector(BASE, "token", client=httpx.Client(transport=httpx.MockTransport(handler)))


def _next(after: str) -> dict:
    return {"Link": f'<{BASE}/api/v1/logs?after={after}&sortOrder=ASCENDING>; rel="next"'}


def test_okta_polls_with_since_and_keeps_the_next_link():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(200, json=[ITEM], headers=_next("p2"))
        return httpx.Response(200, json=[], headers=_next("p3"))  # Okta: a next link also when empty

    events, cursor = _okta(handler).poll(None, datetime(2026, 11, 17, 9))
    assert len(events) == 1 and len(seen) == 2
    first = seen[0].url.params
    assert first["since"] == "2026-11-17T09:00:00Z" and "until" not in first
    assert first["sortOrder"] == "ASCENDING"
    assert seen[1].url.params["after"] == "p2"
    assert cursor == "/api/v1/logs?after=p3&sortOrder=ASCENDING"


def test_okta_poll_follows_the_cursor_and_restarts_when_refused():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.params.get("after") == "old":
            return httpx.Response(400, json={"errorCode": "E0000001"})
        return httpx.Response(200, json=[], headers=_next("fresh"))

    events, cursor = _okta(handler).poll("/api/v1/logs?after=old", datetime(2026, 11, 17, 9))
    assert events == [] and cursor == "/api/v1/logs?after=fresh&sortOrder=ASCENDING"
    assert seen[0].url.params["after"] == "old" and seen[1].url.params["since"] == "2026-11-17T09:00:00Z"


def test_okta_poll_never_follows_another_host():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[ITEM], headers={"Link": '<https://evil.example/api/v1/logs?x=1>; rel="next"'})

    okta = _okta(handler)
    events, cursor = okta.poll("https://evil.example/api/v1/logs", datetime(2026, 11, 17, 9))
    assert len(seen) == 1 and seen[0].url.host == "acme.okta.com"
    assert len(events) == 1 and cursor is None


class _Polling:
    def __init__(self, events, cursor="/api/v1/logs?after=c1"):
        self.events, self.cursor, self.calls = events, cursor, []

    def poll(self, cursor, since):
        self.calls.append((cursor, since))
        return self.events, self.cursor


class _World:
    def __init__(self, source):
        self.source = source

    def change_sources(self):
        return [("okta", self.source)]


@pytest.fixture()
def session():
    s = get_session_factory()()
    yield s
    s.rollback()
    s.execute(delete(ChangeEventRow).where(ChangeEventRow.tenant == "a3"))
    s.execute(delete(Grant).where(Grant.tenant == "a3"))
    s.execute(delete(Watermark).where(Watermark.key.like("changes:%")))
    s.commit()
    s.close()


def test_ingest_keeps_the_cursor_and_the_latest_event_time(session):
    when = utcnow() - timedelta(hours=1)
    source = _Polling([ChangeEvent(external_id="e1", occurred_at=when, actor="a", action="x", summary="s")])
    assert ingest_changes(session, _World(source), "a3") == {"okta": 1}
    mark = json.loads(session.get(Watermark, "changes:okta").cursor)
    assert mark == {"at": when.isoformat(), "next": "/api/v1/logs?after=c1"}
    source.events = []
    ingest_changes(session, _World(source), "a3")
    assert source.calls[1] == ("/api/v1/logs?after=c1", when)


def _event(session, occurred: datetime, ingested: datetime, group: str = "app-support-l1") -> None:
    session.add(ChangeEventRow(id=f"ce-a3-{occurred.timestamp()}-{group}", tenant="a3", source="okta",
                               external_id="x", occurred_at=occurred, action="group.user_membership.remove",
                               groups=json.dumps([group]), people="[]", ingested_at=ingested))


def _grant(session, app: str, group: str) -> None:
    session.add(Grant(id=f"a3:{app}:{group}", tenant="a3", baseline_id="b", app=app, group_name=group,
                      person_id="u-1", person_name="One", person_email="one@acme.test", chain="c",
                      result="conformant", expected="member", actual="member"))


def test_recheck_is_due_after_each_delay_once(session):
    now = utcnow()
    _grant(session, "workspace", "app-support-l1")
    _grant(session, "slack", "sales-emea")
    _event(session, now - timedelta(minutes=6), now - timedelta(minutes=6))
    session.flush()
    # The 5-minute recheck fell between the last pass (4 minutes ago) and now.
    assert recheck_apps(session, "a3", now - timedelta(minutes=4), now) == {"workspace"}
    # A pass 30 seconds ago already did it; the 15-minute one is not due yet.
    assert recheck_apps(session, "a3", now - timedelta(seconds=30), now) == set()
    assert recheck_apps(session, "a3", now - timedelta(seconds=30), now + timedelta(minutes=10)) == {"workspace"}
    assert recheck_apps(session, "a3", None, now) == set()


def test_a_late_change_is_due_at_once(session):
    now = utcnow()
    _grant(session, "slack", "sales-emea")
    # It happened 2 hours ago, but the feed returned it only now.
    _event(session, now - timedelta(hours=2), now, group="sales-emea")
    session.flush()
    assert recheck_apps(session, "a3", now - timedelta(minutes=5), now) == {"slack"}
    assert RECHECK_AFTER[-1] == timedelta(minutes=60)


def test_a_fast_pass_also_checks_an_app_that_a_change_touched():
    from sqlalchemy import select

    from muster.api import get_spec
    from muster.connectors import DemoDataWorld
    from muster.service import reconcile

    s = get_session_factory()()
    try:
        spec = get_spec()
        reconcile(s, spec, DemoDataWorld())
        now = utcnow()
        mark = s.get(Watermark, "reconcile:fast")
        if mark is None:
            s.add(Watermark(key="reconcile:fast", cursor=(now - timedelta(minutes=4)).isoformat()))
        else:
            mark.cursor = (now - timedelta(minutes=4)).isoformat()
        # A change to eng-platform 6 minutes ago: GCP is in the medium tier, not the fast one.
        s.add(ChangeEventRow(id="ce-a3-gcp", tenant=spec.tenant, source="okta", external_id="gcp",
                             occurred_at=now - timedelta(minutes=6), action="group.user_membership.add",
                             groups=json.dumps(["eng-platform"]), people="[]",
                             ingested_at=now - timedelta(minutes=6)))
        s.commit()
        summary = reconcile(s, spec, DemoDataWorld(), scope="fast")
        apps = set(s.scalars(select(Grant.app).where(Grant.tenant == spec.tenant,
                                                     Grant.last_run_id == summary.run_id)))
        assert "gcp" in apps and "workspace" in apps
    finally:
        s.rollback()
        s.execute(delete(ChangeEventRow).where(ChangeEventRow.id == "ce-a3-gcp"))
        s.commit()
        s.close()
