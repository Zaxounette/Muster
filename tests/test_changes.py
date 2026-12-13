from __future__ import annotations

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import delete, select

from muster.api import get_spec
from muster.changes import ingest_changes, touches
from muster.connectors import DemoDataWorld
from muster.connectors.base import ConnectorError
from muster.connectors.demo_data_changes import seed_changes
from muster.connectors.okta import OktaConnector, _okta_event
from muster.connectors.plugin import ChangeEvent
from muster.connectors.workspace import _workspace_events
from muster.db import get_session_factory
from muster.models import ChangeEventRow, Watermark, utcnow
from muster.service import reconcile

MAYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:support-l1:workspace:auto:app-support-l1:u-uhura"
PRIYA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:sales-emea:slack:auto:sales-emea:u-kira"
HANA = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:workspace:auto:eng-platform:u-torres"

OKTA_ITEM = {
    "uuid": "7f0c1a2b-1111-2222-3333-444455556666",
    "published": "2026-11-13T09:58:00.000Z",
    "eventType": "group.user_membership.remove",
    "displayMessage": "Remove user from group membership",
    "actor": {"alternateId": "okta-admin@acme.test", "displayName": "okta-admin"},
    "outcome": {"result": "SUCCESS"},
    "target": [
        {"type": "User", "alternateId": "nyota.uhura@acme.test"},
        {"type": "UserGroup", "displayName": "app-support-l1"},
    ],
}


@pytest.fixture()
def clean_changes():
    yield
    session = get_session_factory()()
    try:
        session.execute(delete(ChangeEventRow))
        session.execute(delete(Watermark).where(Watermark.key.like("changes:%")))
        session.commit()
    finally:
        session.close()


def seeded() -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        seed_changes(session, get_spec(), utcnow())
    finally:
        session.close()


def test_okta_event_parsing_keeps_targets_and_exact_json():
    event = _okta_event(OKTA_ITEM)
    assert event.action == "group.user_membership.remove"
    assert event.groups == ("app-support-l1",) and event.people == ("nyota.uhura@acme.test",)
    assert event.occurred_at == datetime(2026, 11, 13, 9, 58)
    assert json.loads(event.raw)["uuid"] == OKTA_ITEM["uuid"]


def test_okta_change_feed_reads_a_bounded_window():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(200, json=[OKTA_ITEM],
                                  headers={"Link": '<https://acme.okta.com/api/v1/logs?after=x>; rel="next"'})
        return httpx.Response(200, json=[])

    okta = OktaConnector("https://acme.okta.com", "token", client=httpx.Client(transport=httpx.MockTransport(handler)))
    events = okta.changes(datetime(2026, 11, 13, 9), datetime(2026, 11, 13, 10))
    assert len(events) == 1 and len(seen) == 2
    first = seen[0].url.params
    assert first["since"] == "2026-11-13T09:00:00Z" and first["until"] == "2026-11-13T10:00:00Z"
    assert 'eventType sw "group."' in first["filter"]


def test_workspace_activity_parsing_keeps_group_and_user_events():
    activity = {
        "id": {"time": "2026-11-13T05:14:00.000Z", "uniqueQualifier": "-123"},
        "actor": {"email": "admin@acme.test"},
        "events": [
            {"name": "REMOVE_GROUP_MEMBER", "parameters": [
                {"name": "USER_EMAIL", "value": "miles.obrien@acme.test"},
                {"name": "GROUP_EMAIL", "value": "eng-platform@acme.test"}]},
            {"name": "CHANGE_APPLICATION_SETTING", "parameters": [{"name": "SETTING_NAME", "value": "x"}]},
        ],
    }
    events = _workspace_events(activity)
    assert [e.action for e in events] == ["REMOVE_GROUP_MEMBER"]
    assert events[0].people == ("miles.obrien@acme.test",) and events[0].actor == "admin@acme.test"


class _Source:
    def __init__(self, events=None, fail=False):
        self.events = events or []
        self.fail = fail
        self.windows = []

    def changes(self, since, until):
        self.windows.append((since, until))
        if self.fail:
            raise ConnectorError("audit log unavailable")
        return self.events


class _World:
    def __init__(self, source):
        self.source = source

    def change_sources(self):
        return [("okta", self.source)]


def test_ingestion_stores_once_and_keeps_watermark_on_failure(clean_changes):
    event = ChangeEvent(external_id="e1", occurred_at=utcnow() - timedelta(hours=1), actor="a",
                        action="group.user_membership.add", summary="s", groups=("App-Support-L1",))
    session = get_session_factory()()
    try:
        source = _Source([event])
        assert ingest_changes(session, _World(source), "acme") == {"okta": 1}
        assert ingest_changes(session, _World(source), "acme") == {"okta": 0}  # same event again
        session.commit()
        stored = session.scalars(select(ChangeEventRow)).one()
        assert json.loads(stored.groups) == ["app-support-l1"]
        mark = session.get(Watermark, "changes:okta").cursor

        failing = _Source(fail=True)
        assert ingest_changes(session, _World(failing), "acme") == {"okta": -1}
        assert session.get(Watermark, "changes:okta").cursor == mark
        assert failing.windows[0][0] == datetime.fromisoformat(mark)
    finally:
        session.close()


def test_matching_rules():
    row = ChangeEventRow(groups=json.dumps(["app-support-l1"]), people=json.dumps(["nyota.uhura@acme.test"]))
    assert touches(row, "app-support-l1", "nyota.uhura@acme.test")
    assert not touches(row, "app-support-l1", "hikaru.sulu@acme.test")  # someone else's membership
    group_only = ChangeEventRow(groups=json.dumps(["emea-oncall@acme.test"]), people="[]")
    assert touches(group_only, "emea-oncall", "geordi.laforge@acme.test")
    person_only = ChangeEventRow(groups="[]", people=json.dumps(["miles.obrien@acme.test"]))
    assert touches(person_only, "eng-platform", "miles.obrien@acme.test")


def test_grant_shows_raw_responses_and_the_likely_cause(client, clean_changes):
    seeded()
    maya = client.get(f"/api/v1/grants/{MAYA}").json()
    hops = {h["kind"]: h for h in maya["hops"]}
    assert '"profile"' in hops["idp_profile"]["raw"]
    assert "not in the response" in hops["app_state"]["raw"]
    assert '"status": "ACTIVE"' in hops["push"]["raw"]

    likely = [c for c in maya["changes"] if c["likely_cause"]]
    assert likely and likely[0]["action"] == "application.provision.group_push.push_memberships"
    assert likely[0]["outcome"] == "FAILURE" and likely[0]["synthetic"] is True
    assert json.loads(likely[0]["raw"])["eventType"] == likely[0]["action"]

    priya = client.get(f"/api/v1/grants/{PRIYA}").json()
    scim = next(h for h in priya["hops"] if h["kind"] == "scim")
    assert scim["raw"].startswith("HTTP 400 Bad Request")

    hana = client.get(f"/api/v1/grants/{HANA}").json()
    assert not any(c["likely_cause"] for c in hana["changes"])  # healthy: nothing to blame


def test_root_cause_alert_and_pack_carry_the_change(client, clean_changes):
    seeded()
    group = next(g for g in client.get("/api/v1/finding-groups").json()["groups"]
                 if g["root"]["kind"] == "push")
    assert group["likely_cause"]["outcome"] == "FAILURE"

    rename = client.get("/api/v1/changes", params={"group": "fin-analysts"}).json()
    assert any(c["action"] == "group.profile.update" for c in rename["changes"])
