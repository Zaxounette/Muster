"""Connector staleness and IdP push-failure events."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import delete

from muster.api import get_spec
from muster.changes import store_events
from muster.config import settings
from muster.connectors import DemoDataWorld
from muster.connectors.okta import _okta_event, push_signal
from muster.connectors.plugin import ChangeEvent
from muster.db import get_session_factory
from muster.evaluate import GrantResult, HopResult
from muster.models import ChangeEventRow, ConnectorHealth, Finding, Grant, Risk, Watermark, utcnow
from muster.pushfail import active_push_failures, apply_push_failures
from muster.scheduler import _run_once
from muster.service import reconcile
from muster.staleness import check_staleness

GRANT = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:connector:demo_data"


@pytest.fixture()
def session():
    s = get_session_factory()()
    yield s
    s.execute(delete(ConnectorHealth))
    s.execute(delete(Watermark).where(Watermark.key.like("accounts:%")))
    s.execute(delete(ChangeEventRow).where(ChangeEventRow.source == "test"))
    s.commit()
    check_staleness(s)
    s.commit()
    s.close()


def health(s, minutes_ago: int | None, error: str | None = None) -> None:
    now = utcnow()
    row = s.get(ConnectorHealth, ("7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", "demo_data")) or ConnectorHealth(
        tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", plugin_id="demo_data", last_pass_ok=0, last_pass_errors=0)
    row.last_pass_at = now
    row.last_success_at = None if minutes_ago is None else now - timedelta(minutes=minutes_ago)
    row.last_error_at = now if error else None
    row.last_error = error
    s.add(row)
    s.commit()


def test_a_silent_connector_is_a_root_cause_in_both_products(client, session):
    health(session, 180, "ReadTimeout: users.list")
    assert check_staleness(session) == ["demo_data"]
    session.commit()
    risk = session.get(Risk, GRANT)  # M1: a connection's read is a risk, not access
    assert session.get(Grant, GRANT) is None
    reads = next(h for h in risk.steps if h.kind == "connector_reads")
    assert risk.source == "connector" and reads.status == "drift"
    assert "3 hours ago" in reads.detail and "ReadTimeout" in reads.note
    for product in ("baseline", "leavers"):
        groups = client.get("/api/v1/finding-groups", params={"product": product}).json()["groups"]
        assert [g["kind"] for g in groups if g["kind"] == "connector_stale"] == ["connector_stale"]

    # A pass never withdraws the watchdog's risk.
    reconcile(session, get_spec(), DemoDataWorld())
    assert session.get(Risk, GRANT) is not None

    # Reads succeed again: the root cause goes away.
    health(session, 1)
    assert check_staleness(session) == []
    session.commit()
    assert session.get(Risk, GRANT) is None
    finding = session.query(Finding).filter(Finding.risk_id == GRANT).one()
    assert finding.status == "closed"


def test_a_stale_account_list_counts_too(session):
    health(session, 1)
    session.add(Watermark(key="accounts:demo_data", cursor=(utcnow() - timedelta(hours=13)).isoformat()))
    session.commit()
    assert check_staleness(session) == ["demo_data"]
    hops = {h.kind: h.status for h in session.get(Risk, GRANT).steps}
    assert hops == {"connector_reads": "ok", "account_list": "drift"}


def test_the_watchdog_runs_after_a_failed_pass(session):
    health(session, 180)

    class Down(DemoDataWorld):
        def people(self):
            raise RuntimeError("directory unreachable")

    with pytest.raises(RuntimeError):
        _run_once("full", Down(), get_session_factory())
    session.expire_all()
    assert session.get(Risk, GRANT) is not None


def test_okta_push_events_are_classified():
    assert push_signal("application.provision.group_push.mapping.update.or.delete.failed.with.error", "SUCCESS") \
        == "push_failed"
    assert push_signal("application.provision.group_push.push_memberships", "FAILURE") == "push_failed"
    assert push_signal("application.provision.group_push.push_memberships", "SUCCESS") == "push_succeeded"
    assert push_signal("group.user_membership.add", "SUCCESS") is None
    event = _okta_event({"uuid": "u1", "published": "2026-11-15T10:00:00.000Z",
                         "eventType": "application.provision.group_membership.update",
                         "outcome": {"result": "FAILURE"}, "target": [{"type": "UserGroup", "displayName": "g"}]})
    assert event.signal == "push_failed" and event.groups == ("g",)


def _result(group: str, app_status: str) -> GrantResult:
    hops = (
        HopResult("idp_group", "IdP group", "ok", "present", "read"),
        HopResult("push", "Push channel", "ok", "healthy", "mapping read"),
        HopResult("app_state", "App state", app_status, "member", "read"),
    )
    return GrantResult(id=f"7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:b:workspace:auto:{group}:{app_status}", baseline_id="b", person_id="p",
                       person_name="P", app="workspace", group=group, chain="c",
                       result="drifted" if app_status == "drift" else "conformant", phase=None, region=None,
                       verification="verified_at_app", expected="x", actual="y", age_minutes=5, hops=hops)


def test_a_push_failure_event_becomes_the_root_cause(session):
    now = utcnow()

    def event(minutes, action, outcome, reason=None):
        return ChangeEvent(external_id=f"{action}-{minutes}", occurred_at=now - timedelta(minutes=minutes),
                           actor="system", action=action, summary="Push memberships to Google Workspace",
                           groups=("eng-platform",), outcome=outcome,
                           raw=json.dumps({"outcome": {"result": outcome, "reason": reason}}),
                           signal=push_signal(action, outcome))

    store_events(session, "acme", "test", [
        event(30, "application.provision.group_push.push_memberships", "SUCCESS"),
        event(10, "application.provision.group_push.mapping.update.or.delete.failed.with.error", "FAILURE",
              "Invalid credentials: token expired"),
    ])
    session.commit()
    failures = active_push_failures(session, "acme", now)
    assert set(failures) >= {"eng-platform"}

    broken, fine = apply_push_failures([_result("eng-platform", "drift"), _result("eng-platform", "ok")], failures)
    push = next(h for h in broken.hops if h.kind == "push")
    assert push.status == "drift" and "token expired" in push.note and "push failure" in push.detail
    assert next(h for h in broken.hops if h.kind == "app_state").caused_by == "push"
    assert next(h for h in fine.hops if h.kind == "push").status == "ok"  # no false positive

    # A later successful push clears it.
    store_events(session, "acme", "test", [event(1, "application.provision.group_push.push_memberships", "SUCCESS")])
    session.commit()
    assert "eng-platform" not in active_push_failures(session, "acme", now)
    assert settings.connector_stale_minutes == 60
