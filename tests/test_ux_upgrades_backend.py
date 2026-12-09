"""Backend tests for UX Upgrades Strict Allowlist Batch (Sections 3, 4, and 5)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.base import Observation, Person, Stage
from muster.db import get_session_factory
from muster.evaluate.lifecycle import LeaverInput, evaluate, evaluate_exits
from muster.models.base import sla_minutes_for
from muster.service import reconcile
from muster.spec import GrantTarget, SpecError, parse_spec, spec_to_yaml
from muster.test_ids import (
    BUILTIN_ACCESS_IDS,
    BUILTIN_LEAVER_ACCESS_IDS,
    BUILTIN_PASSING_ACCESS_IDS,
    BUILTIN_PASSING_LEAVER_ACCESS_IDS,
)
from muster.test_ids import (
    test_number_for_access as num_for_access,
)
from muster.test_ids import (
    test_number_for_passing_access as num_for_passing_access,
)


def _minimal_spec_dict(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "tenant": "test-tenant",
        "sla_minutes": 60,
        "baselines": [
            {
                "id": "eng",
                "when": 'department == "Engineering"',
                "grant": [{"app": "slack", "group": "eng-team"}],
            }
        ],
    }
    base.update(overrides)
    return base


def test_zero_duration_and_connector_grace_spec_parsing_and_yaml() -> None:
    spec = parse_spec(
        _minimal_spec_dict(
            sla_minutes=0,
            leaver_sla_minutes=0,
            mover_overlap_minutes=0,
            connector_grace_minutes={"Slack": 15, "github": 0},
        )
    )
    assert spec.sla_minutes == 0
    assert spec.leaver_sla_minutes == 0
    assert spec.mover_overlap_minutes == 0
    assert spec.connector_grace_minutes == {"slack": 15, "github": 0}

    # Roundtrip through spec_to_yaml preserves zero durations and connector_grace_minutes.
    dumped = spec_to_yaml(spec)
    assert "connector_grace_minutes:" in dumped
    assert "sla_minutes: 0" in dumped
    assert "leaver_sla_minutes: 0" in dumped

    # Negative or bool values are rejected.
    with pytest.raises(SpecError):
        parse_spec(_minimal_spec_dict(sla_minutes=-1))
    with pytest.raises(SpecError):
        parse_spec(_minimal_spec_dict(leaver_sla_minutes=-5))
    with pytest.raises(SpecError):
        parse_spec(_minimal_spec_dict(sla_minutes=True))
    with pytest.raises(SpecError):
        parse_spec(_minimal_spec_dict(connector_grace_minutes={"slack": -1}))
    with pytest.raises(SpecError):
        parse_spec(_minimal_spec_dict(connector_grace_minutes={"slack": True}))


def test_sla_minutes_for_precedence_and_immediate_zero_phase() -> None:
    spec = parse_spec(
        _minimal_spec_dict(
            sla_minutes=60,
            leaver_sla_minutes=30,
            connector_grace_minutes={"slack": 45, "github": 0},
        )
    )
    # Active uses connector override when set, else core sla_minutes.
    assert sla_minutes_for("active", spec, app="slack") == 45
    assert sla_minutes_for("active", spec, app="github") == 0
    assert sla_minutes_for("active", spec, app="workspace") == 60
    # Leaver uses max(leaver_sla_minutes, conn_grace) when connector override is set.
    assert sla_minutes_for("leaver", spec, app="slack") == 45
    assert sla_minutes_for("leaver", spec, app="github") == 30
    assert sla_minutes_for("leaver", spec, app="workspace") == 30

    # Immediate (0m) produces phase="stuck" even when age_minutes == 0.
    immediate_spec = parse_spec(_minimal_spec_dict(sla_minutes=0, leaver_sla_minutes=0))

    class _MiniWorld:
        def people(self) -> list[Person]:
            return [Person(id="u1", name="Ada", email="ada@example.com", status="active", attributes={"department": "Engineering"})]

        def idp_group(self, group: str) -> set[str]:
            return {"u1"}

        def rule_status(self, baseline_id: str, group: str) -> str:
            return "active"

        def push_mapping(self, group: str, app: str) -> Stage:
            return Stage("push", "Push channel", "ok", "active", "read")

        def observe(self, target: GrantTarget, person_id: str) -> Observation:
            return Observation(
                stages=(Stage("app_state", "Slack state", "drift", "missing", "read"),),
                expected="member",
                actual="missing",
                age_minutes=0,
            )

        def observe_exit(self, target: GrantTarget, person_id: str) -> Observation:
            return Observation(
                stages=(Stage("app_state", "Slack state", "drift", "still active", "read"),),
                expected="removed",
                actual="still active",
                age_minutes=0,
            )

    world = _MiniWorld()
    active_res = evaluate(immediate_spec, world)  # type: ignore[arg-type]
    assert len(active_res) == 1
    assert active_res[0].result == "drifted"
    assert active_res[0].phase == "stuck"

    now = datetime.now(UTC).replace(tzinfo=None)
    leaver_res = evaluate_exits(
        immediate_spec,
        world,  # type: ignore[arg-type]
        [LeaverInput(person=world.people()[0], left_at=now, targets=(("eng", GrantTarget(app="slack", group="eng-team")),))],
        now,
    )
    assert len(leaver_res) == 1
    assert leaver_res[0].result == "drifted"
    assert leaver_res[0].phase == "stuck"


def test_scenario_split_test_ids_are_permanent_and_non_overlapping() -> None:
    assert BUILTIN_PASSING_ACCESS_IDS["slack"] == 205
    assert BUILTIN_PASSING_LEAVER_ACCESS_IDS["slack"] == 225
    assert num_for_passing_access("slack") == 205
    assert num_for_passing_access("slack", "active") == 205
    assert num_for_passing_access("slack", "leaver") == 225

    active_id = num_for_access("slack", "app_state", scenario="active")
    leaver_id = num_for_access("slack", "app_state", scenario="leaver")
    assert active_id == BUILTIN_ACCESS_IDS[("slack", "app_state", False)]
    assert leaver_id == BUILTIN_LEAVER_ACCESS_IDS[("slack", "app_state", False)]
    assert active_id != leaver_id
    assert not (set(BUILTIN_ACCESS_IDS.values()) & set(BUILTIN_LEAVER_ACCESS_IDS.values()))


def test_scenario_split_access_tests_grace_periods_and_connectors_api(client) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld(leavers=True))
    finally:
        session.close()

    # 1. /api/v1/tests splits active vs leaver baseline access tests.
    tests_resp = client.get("/api/v1/tests", params={"status": "all", "kind": "access"})
    assert tests_resp.status_code == 200
    access_items = tests_resp.json()["items"]
    assert access_items
    for it in access_items:
        assert it["lifecycle"] in ("active", "leaver")
        assert it["lifecycles"] == [it["lifecycle"]]
        assert it["grace_policy_key"] is not None
        assert it["grace_minutes"] is not None

    # Synthetic passing access tests use access:active:<app> or access:leaver:<app>, never access:all:<app>.
    passing_access = [it for it in access_items if it["status"] == "passing"]
    for it in passing_access:
        assert it["id"].startswith(("access:active:", "access:leaver:"))

    # Check detail endpoint returns single-scenario sla_policy and filtered passing_members.
    sample = access_items[0]
    detail = client.get(f"/api/v1/finding-groups/{sample['id']}")
    assert detail.status_code == 200
    d_body = detail.json()
    sla_policy = d_body["logic"]["sla_policy"]
    assert sla_policy["scenario"] == sample["lifecycle"]
    assert sla_policy["grace_policy_key"] == sample["grace_policy_key"]
    assert sla_policy["effective_minutes"] is not None
    for pm in d_body.get("passing_members", []):
        if sample["lifecycle"] == "leaver":
            assert pm["lifecycle"] == "leaver"
        else:
            assert pm["lifecycle"] in ("active", "mover")

    # 2. /api/v1/grace-periods returns strictly 2 core policies + connector policies, Access tests only.
    gp_resp = client.get("/api/v1/grace-periods")
    assert gp_resp.status_code == 200
    gp = gp_resp.json()
    assert [c["key"] for c in gp["core"]] == ["active", "leaver"]
    seen_test_ids: set[str] = set()
    for policy in gp["core"] + gp["connectors"]:
        for t in policy["tests"]:
            assert t["id"] not in seen_test_ids
            seen_test_ids.add(t["id"])
    assert seen_test_ids == {it["id"] for it in access_items}

    # 3. /api/v1/spec exposes connector_grace_minutes.
    spec_resp = client.get("/api/v1/spec")
    assert spec_resp.status_code == 200
    assert "connector_grace_minutes" in spec_resp.json()

    # 4. /api/v1/connectors exposes real test_count and tests for enabled and available connectors.
    conn_resp = client.get("/api/v1/connectors")
    assert conn_resp.status_code == 200
    connectors = conn_resp.json()["connectors"]
    assert connectors
    for c in connectors:
        assert "test_count" in c
        assert "tests" in c
        assert c["test_count"] == len(c["tests"])
        for t in c["tests"]:
            assert set(t.keys()) >= {"id", "display_id", "title", "category", "lifecycle", "status"}
