"""Movers: when attributes change, the old access must go (Baseline Watch)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.base import Stage
from muster.db import get_session_factory
from muster.evaluate import _invert
from muster.models import Finding, Grant, utcnow
from muster.service import reconcile
from muster.spec import parse_spec

DAN_WS = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:workspace:auto:eng-platform:u-geordi"
DAN_GCP = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:group:eng-platform:u-geordi"
DAN_FED = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:federation:eng-platform:u-geordi"
DAN_ONCALL = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:emea-oncall:workspace:auto:emea-oncall:u-geordi"
DAN_FINANCE = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:finance:gcp:federation:fin-analysts:u-geordi"


class _DanMoves(DemoDataWorld):
    """Dan moved from Engineering (EMEA) to Finance (AMER). Okta moved his groups."""

    def __init__(self) -> None:
        super().__init__(leavers=False)
        dan = self._people["u-geordi"]
        self._people["u-geordi"] = replace(dan, attributes={
            **dan.attributes, "department": "Finance", "region": "AMER",
        })

    def idp_group(self, group: str) -> set[str]:
        members = super().idp_group(group) - {"u-geordi"}
        return members | ({"u-geordi"} if group == "fin-analysts" else set())


def run(world, spec=None) -> None:
    session = get_session_factory()()
    try:
        reconcile(session, spec or get_spec(), world)
    finally:
        session.close()


@pytest.fixture()
def clean():
    run(DemoDataWorld())
    yield
    run(DemoDataWorld())  # Dan is an Engineering joiner again


def test_old_access_is_checked_and_new_access_is_a_joiner(client, clean):
    run(_DanMoves())
    session = get_session_factory()()
    try:
        ws = session.get(Grant, DAN_WS)
        assert ws.lifecycle == "active" and ws.expected == "removed"
        # The Workspace group still lists Dan: old access remains, inside the overlap.
        assert ws.result == "drifted" and ws.phase == "transient"
        assert ws.hops[0].kind == "hr_attribute" and "no longer matches" in ws.hops[0].detail
        finding = session.scalars(select(Finding).where(Finding.grant_id == DAN_WS)).one()
        assert finding.kind == "stale_access"
        # The GCP group no longer has him; the binding stays for the others.
        gcp = session.get(Grant, DAN_GCP)
        assert gcp.result == "conformant" and not any(h.kind == "iam_binding" for h in gcp.hops)
        assert session.get(Grant, DAN_FED).result == "conformant"
        assert session.get(Grant, DAN_ONCALL).result == "conformant"
        # The new access is a normal joiner check in Baseline Watch.
        assert session.get(Grant, DAN_FINANCE).lifecycle == "active"
    finally:
        session.close()

    body = client.get("/api/v1/movers").json()
    dan = next(m for m in body["movers"] if m["person"]["id"] == "u-geordi")
    assert dan["state"] == "access_remains"
    assert dan["from_baselines"] == ["emea-oncall", "eng-platform"] and dan["now_baselines"] == ["finance"]
    # Movers belong to Baseline Watch: old and new access side by side; never in Leavers Watch.
    baseline_ids = [g["id"] for g in client.get("/api/v1/grants", params={"limit": 1000}).json()["grants"]]
    assert DAN_WS in baseline_ids and DAN_FINANCE in baseline_ids
    kinds = {f["kind"] for f in client.get("/api/v1/findings").json()["findings"]}
    assert "stale_access" in kinds
    leaver_ids = [g["id"] for g in client.get("/api/v1/grants", params={"product": "leavers"}).json()["grants"]]
    assert DAN_WS not in leaver_ids


def test_after_the_overlap_the_old_access_is_stuck(clean):
    run(_DanMoves())
    session = get_session_factory()()
    try:
        session.get(Grant, DAN_WS).lifecycle_since = utcnow() - timedelta(hours=2)
        session.commit()
    finally:
        session.close()
    run(_DanMoves())
    session = get_session_factory()()
    try:
        assert session.get(Grant, DAN_WS).phase == "stuck"
        finding = session.scalars(select(Finding).where(Finding.grant_id == DAN_WS)).one()
        assert finding.kind == "stale_access"
    finally:
        session.close()


def test_a_proven_removal_stops_being_watched_after_the_window(clean):
    run(_DanMoves())
    session = get_session_factory()()
    try:
        session.get(Grant, DAN_GCP).lifecycle_since = utcnow() - timedelta(days=31)
        session.commit()
    finally:
        session.close()
    run(_DanMoves())
    session = get_session_factory()()
    try:
        assert session.get(Grant, DAN_GCP) is None  # withdrawn
        assert session.get(Grant, DAN_WS) is not None  # still remains: still watched
    finally:
        session.close()


def test_access_that_another_baseline_grants_is_not_a_removal(clean):
    raw = dict(get_spec().raw)
    raw["baselines"] = [*raw["baselines"], {
        "id": "eng-amer", "when": 'region == "AMER"',
        "grant": [{"app": "workspace", "group": "eng-platform", "role": "member"}],
    }]
    spec = parse_spec(raw)
    try:
        run(DemoDataWorld(), spec)
        run(_DanMoves(), spec)
        session = get_session_factory()()
        try:
            # eng-amer still grants the Workspace group to Dan (now AMER): no removal check.
            assert session.get(Grant, DAN_WS) is None
            assert session.get(Grant, DAN_GCP).lifecycle == "active" and session.get(Grant, DAN_GCP).expected == "removed"
        finally:
            session.close()
    finally:
        run(DemoDataWorld())


def test_a_shared_seat_cannot_prove_a_group_removal():
    seat = Stage("app_presence", "Seat check", "ok", "account active", "users.list")
    assert _invert(seat, shares_app=False).status == "drift"
    shared = _invert(seat, shares_app=True)
    assert shared.status == "unk" and shared.proof_limit == "seat_only"
    assert _invert(Stage("iam_binding", "IAM binding", "ok", "resolves", "policy"), False) is None


def _dan_ws_finding(session) -> Finding:
    return session.scalars(select(Finding).where(Finding.grant_id == DAN_WS)).one()


def test_add_the_kept_access_to_the_new_baseline(client, clean):
    from muster import specstore

    original = specstore.read_file()
    run(_DanMoves())
    session = get_session_factory()()
    try:
        fid = _dan_ws_finding(session).id
        joiner = session.scalars(select(Finding).where(Finding.grant_id == DAN_FINANCE)).first()
    finally:
        session.close()
    try:
        options = client.get(f"/api/v1/findings/{fid}/baseline-options").json()
        assert [o["baseline_id"] for o in options["options"]] == ["finance"]
        assert options["access"]["from_baseline"] == "eng-platform"

        # A joiner finding is not a mover's old access.
        if joiner is not None:
            refused = client.post(f"/api/v1/findings/{joiner.id}/add-to-baseline", json={"baseline_id": "finance"})
            assert refused.status_code == 422
        assert client.post(f"/api/v1/findings/{fid}/add-to-baseline",
                           json={"baseline_id": "eng-platform"}).status_code == 422

        preview = client.post(f"/api/v1/findings/{fid}/add-to-baseline",
                              json={"baseline_id": "finance", "dry_run": True}).json()
        # Everyone the Finance baseline matches gains the group, not only the mover.
        # (The preview reads the configured directory, where Dan has not moved.)
        assert {"Jadzia Dax", "Deanna Troi"} <= {p["name"] for p in preview["people_gaining"]}
        # Full disclosure: the rule, everyone it matches, the exact YAML, the versions.
        assert preview["when"] == 'department == "Finance"'
        assert {"Jadzia Dax", "Deanna Troi"} <= {p["name"] for p in preview["matched"]}
        assert "eng-platform" in preview["change_yaml"] and "finance" in preview["change_yaml"]
        assert preview["spec_version"]["next"] == preview["spec_version"]["current"] + 1
        assert preview["other_changes"] == 0 and preview["mover"]["name"] == "Geordi La Forge"
        # Tom and Ines are not in the IdP group: new findings right after a publish.
        assert {p["name"] for p in preview["not_in_idp_group"]} == {"Jadzia Dax", "Deanna Troi"}
        assert preview["idp_group"] == "eng-platform"
        assert specstore.read_file() == original  # nothing published

        done = client.post(f"/api/v1/findings/{fid}/add-to-baseline",
                           json={"baseline_id": "finance", "reason": "Finance needs the Engineering group"})
        assert done.status_code == 200, done.text
        assert done.json()["created"] and done.json()["access"] == "workspace:eng-platform"
        finance = next(b for b in get_spec().baselines if b.id == "finance")
        assert any(t.app == "workspace" and t.group == "eng-platform" for t in finance.grants)

        # Next pass: the access is expected again, so the mover check and its finding close.
        run(_DanMoves())
        session = get_session_factory()()
        try:
            assert session.get(Grant, DAN_WS) is None
            assert session.get(Grant, "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:finance:workspace:auto:eng-platform:u-geordi").lifecycle == "active"
            assert session.get(Finding, fid).status == "closed"
        finally:
            session.close()
    finally:
        client.put("/api/v1/spec", json={"yaml": original, "reason": "Test cleanup: original spec"})
