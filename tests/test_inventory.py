from __future__ import annotations

import httpx
import pytest
from sqlalchemy import delete, select
from test_access import csrf, make_user, sign_in, team  # noqa: F401 - fixture reuse

from muster.api import get_spec
from muster.config import settings
from muster.connectors import build_world
from muster.connectors.base import ConnectorError
from muster.connectors.plugin import CompositeWorld
from muster.connectors.probe import CoverageGap, run_check
from muster.db import get_session_factory
from muster.health import redact
from muster.models import AuditEvent, ConnectorHealth
from muster.service import reconcile


@pytest.fixture(autouse=True)
def clean_health():
    session = get_session_factory()()
    try:
        session.execute(delete(ConnectorHealth))
        session.commit()
    finally:
        session.close()
    yield


def by_id(body: dict) -> dict[str, dict]:
    return {c["id"]: c for c in body["connectors"]}


def test_inventory_lists_enabled_and_available_without_secret_values(client, monkeypatch):
    monkeypatch.setattr(settings, "okta_token", "sekrit-okta-value-123")
    response = client.get("/api/v1/connectors")
    assert response.status_code == 200
    assert "sekrit-okta-value-123" not in response.text

    body = response.json()
    connectors = by_id(body)
    assert body["enabled"] == 1
    assert connectors["demo_data"]["enabled"] is True
    assert connectors["demo_data"]["status"] == "unknown"
    assert {"okta", "workspace", "gcp", "slack"} <= set(connectors)

    okta = connectors["okta"]
    assert okta["enabled"] is False and okta["status"] == "disabled"
    token_row = next(s for s in okta["settings"] if s["name"] == "MUSTER_OKTA_TOKEN")
    assert token_row == {"name": "MUSTER_OKTA_TOKEN", "label": "API token (read-only admin)", "required": True, "configured": True}

    slack = connectors["slack"]
    scim = next(c for c in slack["capabilities"] if c["key"] == "scim")
    assert scim["optional"] is True and scim["state"] == "not_enabled"
    assert [p["app"] for p in slack["status_pages"]] == ["slack"]

    schedule = connectors["demo_data"]["schedule"]
    assert [t["scope"] for t in schedule["tiers"]] == ["fast", "medium", "full"]


def test_test_read_records_capabilities_audit_and_cooldown(client):
    response = client.post("/api/v1/connectors/demo_data/test")
    assert response.status_code == 200, response.text
    demo = response.json()
    assert demo["status"] == "degraded"
    assert demo["last_test"]["status"] == "degraded"
    caps = {c["key"]: c for c in demo["capabilities"]}
    assert caps["directory"]["state"] == "ok"
    assert caps["slack"]["state"] == "error"
    assert "simulated" in caps["slack"]["detail"]

    again = client.post("/api/v1/connectors/demo_data/test")
    assert again.status_code == 429
    assert int(again.headers["retry-after"]) > 0

    session = get_session_factory()()
    try:
        event = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "connector.test")
            .order_by(AuditEvent.created_at.desc())
        ).first()
        assert event is not None and event.target_id == "demo_data"
    finally:
        session.close()


def test_test_read_rejects_unknown_and_disabled(client):
    assert client.post("/api/v1/connectors/nope/test").status_code == 404
    assert client.post("/api/v1/connectors/okta/test").status_code == 409
    assert client.get("/api/v1/connectors/nope").status_code == 404


def test_connector_routes_are_rbac_gated(client, team):  # noqa: F811
    viewer, password = make_user("viewer")
    sign_in(client, viewer, password)
    assert client.get("/api/v1/connectors").status_code == 403
    assert client.post("/api/v1/auth/logout", headers={"x-csrf-token": csrf(client)}).status_code == 204

    admin, password = make_user("connector_admin")
    sign_in(client, admin, password)
    listing = client.get("/api/v1/connectors")
    assert listing.status_code == 200 and listing.json()["can_test"] is True
    assert client.post("/api/v1/connectors/demo_data/test").status_code == 403  # no CSRF header
    ok = client.post("/api/v1/connectors/demo_data/test", headers={"x-csrf-token": csrf(client)})
    assert ok.status_code == 200
    assert ok.json()["last_test"]["by"] == admin


def test_reconcile_pass_records_per_plugin_health(client):
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), build_world(settings), scope="full")
        row = session.get(ConnectorHealth, (get_spec().tenant, "demo_data"))
        assert row is not None
        assert row.last_pass_ok > 0
        assert row.last_success_at is not None
    finally:
        session.close()
    demo = client.get("/api/v1/connectors/demo_data").json()
    assert demo["health"]["last_pass_ok"] > 0
    assert demo["status"] in ("healthy", "degraded")


class _BrokenDirectory:
    def people(self):
        raise ConnectorError("Okta returned 503 with Authorization: SSWS 00abcdefghijklmnop")

    def idp_group(self, group):
        return set()

    def push_mapping(self, group):
        raise AssertionError

    def rule_status(self, baseline_id):
        return "active"


def test_composite_world_counts_errors_per_plugin():
    world = CompositeWorld(_BrokenDirectory(), {}, {"directory": "okta"})
    with pytest.raises(ConnectorError):
        world.people()
    assert world.idp_group("x") == set()
    health = world.drain_health()
    assert health["okta"].errors == 1 and health["okta"].ok == 1
    assert world.drain_health() == {}
    assert "00abcdefghijklmnop" not in redact(health["okta"].error)


def test_redact_strips_common_credential_shapes():
    text = redact(
        "Bearer abcdefghijklmnop SSWS 00abcdefghijk xoxb-1234-5678-abcdefgh "
        "https://x.test/?access_token=zzz123&x=1"
    )
    for secret in ("abcdefghijklmnop", "00abcdefghijk", "xoxb-1234", "zzz123"):
        assert secret not in text


def _status_error(code: int):
    def fail():
        request = httpx.Request("GET", "https://vendor.test/")
        raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(code, request=request))
    return fail


def test_run_check_maps_vendor_outcomes():
    assert run_check("a", None, lambda: "fine").state == "ok"
    assert run_check("a", None, _status_error(403)).state == "unavailable"
    assert run_check("a", None, _status_error(402)).state == "unavailable"
    assert run_check("a", None, _status_error(401)).state == "error"
    assert run_check("a", None, _status_error(429)).state == "error"

    def gap():
        raise CoverageGap("paid plan needed")

    assert run_check("a", None, gap).state == "unavailable"
