"""#93: Verified stateful pushes defer only that object's tier poll; full pass never deferred."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from muster.api import get_spec
from muster.changes import store_events
from muster.connectors import DemoDataWorld
from muster.connectors.plugin import ChangeEvent
from muster.models import Base, utcnow
from muster.push_deferral import (
    PUSH_STATS,
    deferred_targets,
    is_target_deferred,
    push_evidence,
    record_push_observation,
)
from muster.service import reconcile


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'push_deferral.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    s = factory()
    yield s
    s.close()
    engine.dispose()


class _CountingWorld(DemoDataWorld):
    def __init__(self) -> None:
        super().__init__()
        self.observed_groups: list[str] = []

    def observe(self, target, person):
        self.observed_groups.append(f"{target.app}:{target.group}")
        return super().observe(target, person)


def test_verified_stateful_push_defers_only_that_group_in_fast_tier(session) -> None:
    now = utcnow()
    recorded = record_push_observation(
        session,
        app="workspace",
        object_key="app-support-l1",
        source="okta_hook",
        verified=True,
        has_state=True,
        event_id="ev-123",
        raw='{"group":"app-support-l1"}',
        now=now,
    )
    session.commit()
    assert recorded is True

    world = _CountingWorld()
    reconcile(session, get_spec(), world, scope="fast")
    # app-support-l1 (workspace) was deferred; other workspace/slack groups were still polled.
    assert "workspace:app-support-l1" not in world.observed_groups
    assert any(g.startswith("workspace:") and g != "workspace:app-support-l1" for g in world.observed_groups)


def test_unverified_and_hint_only_pushes_defer_nothing(session) -> None:
    now = utcnow()
    assert record_push_observation(
        session,
        app="workspace",
        object_key="app-support-l1",
        source="okta_hook",
        verified=False,
        has_state=True,
        now=now,
    ) is False
    assert record_push_observation(
        session,
        app="workspace",
        object_key="app-support-l1",
        source="okta_hook",
        verified=True,
        has_state=False,
        now=now,
    ) is False
    assert is_target_deferred(
        session, scope="fast", app="workspace", object_key="app-support-l1", interval_seconds=300, now=now,
    ) is False


def test_full_pass_is_never_deferred(session) -> None:
    now = utcnow()
    record_push_observation(
        session,
        app="workspace",
        object_key="app-support-l1",
        source="okta_hook",
        verified=True,
        has_state=True,
        now=now,
    )
    session.commit()
    assert deferred_targets(
        session, scope="full", targets=[("workspace", "auto", "app-support-l1")], interval_seconds=3600, now=now,
    ) == set()

    world = _CountingWorld()
    reconcile(session, get_spec(), world, scope="full")
    assert "workspace:app-support-l1" in world.observed_groups


def test_downstream_rechecks_still_run_after_idp_push(session) -> None:
    now = utcnow()
    # Verified push about the IdP side for group sales-emea, plus stored change event for A3 recheck.
    record_push_observation(
        session,
        app="idp",
        object_key="sales-emea",
        source="okta_hook",
        verified=True,
        has_state=True,
        now=now,
    )
    store_events(session, get_spec().tenant, "okta_hook", [
        ChangeEvent(
            external_id="ev-recheck-1",
            occurred_at=now - timedelta(minutes=6),
            actor="admin@acme.test",
            action="ADD_USER_TO_GROUP",
            summary="Added Priya to sales-emea",
            outcome="success",
            groups=("sales-emea",),
            people=("priya@acme.test",),
        )
    ])
    session.commit()

    world = _CountingWorld()
    reconcile(session, get_spec(), world, scope="fast")
    # Downstream app (slack:sales-emea) is NOT deferred by an IdP push.
    assert "slack:sales-emea" in world.observed_groups


def test_push_evidence_and_metrics_render(session) -> None:
    now = utcnow()
    with PUSH_STATS.lock:
        PUSH_STATS.received.clear()
        PUSH_STATS.verified.clear()
        PUSH_STATS.rejected.clear()
        PUSH_STATS.polls_deferred.clear()

    record_push_observation(
        session, app="workspace", object_key="g1", source="scim_set",
        verified=True, has_state=True, event_id="set-9", raw='{"ok":true}', now=now,
    )
    record_push_observation(
        session, app="workspace", object_key="g2", source="scim_set",
        verified=False, has_state=True, now=now,
    )
    assert is_target_deferred(
        session, scope="fast", app="workspace", object_key="g1", interval_seconds=300, now=now,
    ) is True

    from muster.push_deferral import get_push_observation
    obs = get_push_observation(session, app="workspace", object_key="g1")
    assert obs is not None
    ev, raw = push_evidence(obs)
    assert ev.startswith("event hook set-9 at ") and raw == '{"ok":true}'
    assert PUSH_STATS.polls_deferred["scim_set"] == 1
    assert PUSH_STATS.received["scim_set"] == 2
    assert PUSH_STATS.verified["scim_set"] == 1
    assert PUSH_STATS.rejected["scim_set"] == 1
