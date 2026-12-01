"""Tests for JML split-brain status and lifecycle timing checks (#214)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from muster.connectors.base import Person
from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.okta_hr import lifecycle_timing_issues
from muster.connectors.plugin import ConfigAuditContext

NOW = datetime(2026, 11, 28, 12, 0, 0)


def _person(
    pid: str,
    *,
    status: str = "active",
    attrs: dict[str, object] | None = None,
) -> Person:
    return Person(
        id=pid,
        name=pid,
        email=f"{pid}@acme.test",
        status=status,
        attributes=attrs or {},
    )


def test_joiner_stuck_staged_and_provisioned():
    past = (NOW - timedelta(days=2)).strftime("%Y-%m-%d")
    within_grace = (NOW - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    future = (NOW + timedelta(days=2)).strftime("%Y-%m-%d")

    people = [
        _person("stuck-staged", status="staged", attrs={"hireDate": past, "timezone": "UTC"}),
        _person("stuck-prov", status="provisioned", attrs={"startDate": past, "timezone": "UTC"}),
        _person("grace-staged", status="staged", attrs={"hireDate": within_grace}),
        _person("future-staged", status="staged", attrs={"hireDate": future}),
        _person("no-attr", status="staged", attrs={}),
    ]
    issues = lifecycle_timing_issues(people, NOW)
    assert [(i.code, i.subject) for i in issues] == [
        ("joiner_stuck_staged", "stuck-staged@acme.test"),
        ("joiner_stuck_staged", "stuck-prov@acme.test"),
    ]
    raw = json.loads(issues[0].raw or "{}")
    assert raw["hireDate"] == past and raw["status"] == "staged"


def test_premature_pre_hire_access():
    future = (NOW + timedelta(days=3)).strftime("%Y-%m-%d")
    past = (NOW - timedelta(days=3)).strftime("%Y-%m-%d")
    people = [
        _person("early-bird", status="active", attrs={"hireDate": future, "timezone": "UTC"}),
        _person("normal-active", status="active", attrs={"hireDate": past, "timezone": "UTC"}),
        _person("future-staged", status="staged", attrs={"hireDate": future}),
        _person("no-attr", status="active", attrs={}),
    ]
    issues = lifecycle_timing_issues(people, NOW)
    assert [(i.code, i.subject) for i in issues] == [
        ("premature_access", "early-bird@acme.test"),
    ]
    raw = json.loads(issues[0].raw or "{}")
    assert raw["hireDate"] == future and raw["status"] == "active"


def test_suspended_split_brain_downstream_and_past_termination():
    past_term = (NOW - timedelta(days=2)).strftime("%Y-%m-%d")
    future_term = (NOW + timedelta(days=5)).strftime("%Y-%m-%d")
    people = [
        _person("split-ws", status="suspended", attrs={"terminationDate": future_term}),
        _person("limbo-past", status="suspended", attrs={"terminationDate": past_term, "timezone": "UTC"}),
        _person("clean-susp", status="suspended", attrs={"terminationDate": future_term}),
        _person("no-attr", status="suspended", attrs={}),
    ]
    issues = lifecycle_timing_issues(
        people,
        NOW,
        app_active_emails={"workspace": frozenset({"split-ws@acme.test"})},
    )
    by_sub = {i.subject: i for i in issues}
    assert set(by_sub) == {"split-ws@acme.test", "limbo-past@acme.test"}
    assert by_sub["split-ws@acme.test"].code == "suspended_split_brain"
    assert "active in workspace while suspended in Okta" in by_sub["split-ws@acme.test"].item
    assert by_sub["limbo-past@acme.test"].code == "suspended_split_brain"
    assert "terminationDate" in by_sub["limbo-past@acme.test"].item


def test_active_after_contract_end():
    past_end = (NOW - timedelta(days=1)).strftime("%Y-%m-%d")
    future_end = (NOW + timedelta(days=10)).strftime("%Y-%m-%d")
    people = [
        _person("contractor-over", status="active", attrs={"contractEndDate": past_end, "timezone": "UTC"}),
        _person("contractor-enddate", status="locked_out", attrs={"endDate": past_end, "timezone": "UTC"}),
        _person("contractor-ok", status="active", attrs={"contractEndDate": future_end}),
        _person("contractor-deprov", status="deprovisioned", attrs={"contractEndDate": past_end}),
        _person("no-attr", status="active", attrs={}),
    ]
    issues = lifecycle_timing_issues(people, NOW)
    assert [(i.code, i.subject) for i in issues] == [
        ("active_after_contract_end", "contractor-over@acme.test"),
        ("active_after_contract_end", "contractor-enddate@acme.test"),
    ]
    raw = json.loads(issues[0].raw or "{}")
    assert raw["contractEndDate"] == past_end


def test_demo_data_world_emits_suspended_split_brain_when_leavers_enabled():
    world = DemoDataWorld(leavers=True)
    issues = world.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    assert any(i.code == "suspended_split_brain" for i in issues)
