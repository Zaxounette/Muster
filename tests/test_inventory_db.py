"""Unit tests for Inventory DB, content-addressed evidence blobs, and 3-tier cadences (#114)."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.inventory import (
    InventoryDbWorld,
    evaluate_from_inventory,
    store_evidence_blob,
    sync_world_to_inventory,
)
from muster.models import Base, EvidenceBlob, InventoryEntity, TestRunEvidence
from muster.scheduler import tier_intervals
from muster.service import reconcile


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'inv.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_store_evidence_blob_deduplicates_by_sha256(session) -> None:
    assert store_evidence_blob(session, None) is None
    assert store_evidence_blob(session, "") is None

    payload = '{"demo":"dedup-check","value":42}'
    sha1 = store_evidence_blob(session, payload)
    session.flush()
    count_after_first = session.scalar(
        select(func.count()).select_from(EvidenceBlob).where(EvidenceBlob.sha256 == sha1)
    )
    assert sha1 is not None and len(sha1) == 64
    assert count_after_first == 1

    sha2 = store_evidence_blob(session, payload)
    session.flush()
    count_after_second = session.scalar(
        select(func.count()).select_from(EvidenceBlob).where(EvidenceBlob.sha256 == sha1)
    )
    assert sha2 == sha1
    assert count_after_second == 1


def test_sync_world_to_inventory_deduplicates_blobs_across_runs(session) -> None:
    spec = get_spec(session)
    world = DemoDataWorld()

    first = sync_world_to_inventory(session, spec, world, scope="full")
    session.commit()
    assert first.entities_upserted > 0
    blobs_after_first = session.scalar(select(func.count()).select_from(EvidenceBlob)) or 0
    assert blobs_after_first > 0

    second = sync_world_to_inventory(session, spec, world, scope="full")
    session.commit()
    blobs_after_second = session.scalar(select(func.count()).select_from(EvidenceBlob)) or 0
    assert second.blobs_created == 0
    assert blobs_after_second == blobs_after_first


def test_inventory_db_world_matches_live_demo_reconcile_with_zero_live_calls(session) -> None:
    spec = get_spec(session)
    live_world = DemoDataWorld()

    # Warm up steady-state grants/leavers, then measure steady-state live reconcile.
    reconcile(session, spec, live_world, scope="full")
    live_summary = reconcile(session, spec, live_world, scope="full")
    assert live_summary.status == "succeeded"
    assert live_summary.grants > 0

    # Ensure InventoryDbWorld reads strictly from DB with 0 calls to DemoDataWorld.
    with (
        patch.object(DemoDataWorld, "people", side_effect=AssertionError("live people() called")),
        patch.object(DemoDataWorld, "observe", side_effect=AssertionError("live observe() called")),
        patch.object(DemoDataWorld, "idp_group", side_effect=AssertionError("live idp_group() called")),
        patch.object(DemoDataWorld, "push_mapping", side_effect=AssertionError("live push_mapping() called")),
        patch.object(DemoDataWorld, "accounts", side_effect=AssertionError("live accounts() called")),
    ):
        inv_world = InventoryDbWorld(session, spec.tenant)
        assert inv_world.supported_apps() == {"workspace", "slack", "gcp"}
        assert len(inv_world.people()) > 0
        assert inv_world.account_sources()
        assert inv_world.config_issues()
        obs_map = inv_world.observed_at_by_app()
        assert "idp" in obs_map and isinstance(obs_map["idp"], datetime)

        inv_summary = evaluate_from_inventory(session, spec, scope="full")

    assert inv_summary.status == "succeeded"
    assert inv_summary.grants == live_summary.grants
    assert inv_summary.open_findings == live_summary.open_findings


def test_reconcile_endpoint_from_inventory_and_scoped_app(client) -> None:
    # Warm up steady-state grants/leavers and populate inventory via normal reconcile.
    client.post("/api/v1/reconcile")
    res_full = client.post("/api/v1/reconcile")
    assert res_full.status_code == 200
    full_body = res_full.json()
    assert full_body["status"] == "succeeded"

    # Evaluate purely from InventoryDbWorld (0 vendor calls).
    with patch("muster.connector_store.world_for", side_effect=AssertionError("should not build live world")):
        res_inv = client.post("/api/v1/reconcile", params={"from_inventory": "true"})
    assert res_inv.status_code == 200
    inv_body = res_inv.json()
    assert inv_body["status"] == "succeeded"
    assert inv_body["grants"] == full_body["grants"]
    assert inv_body["open_findings"] == full_body["open_findings"]

    # Scoped app sync + evaluate from inventory.
    res_gcp = client.post("/api/v1/reconcile", params={"app": "gcp"})
    assert res_gcp.status_code == 200
    gcp_body = res_gcp.json()
    assert gcp_body["status"] == "succeeded"

    # Verify TestRunEvidence.observed_at is populated on recent runs.
    session = get_session_factory()()
    try:
        evidence_rows = session.scalars(
            select(TestRunEvidence).where(TestRunEvidence.run_id == inv_body["run_id"])
        ).all()
        assert evidence_rows
        assert all(row.observed_at is not None for row in evidence_rows)

        gcp_entities = session.scalars(
            select(InventoryEntity).where(InventoryEntity.app == "gcp")
        ).all()
        assert gcp_entities
    finally:
        session.close()


def test_tier_intervals_defaults() -> None:
    intervals = tier_intervals()
    assert intervals == [("fast", 120), ("medium", 900), ("full", 21600)]
