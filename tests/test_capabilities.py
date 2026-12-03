"""Core capabilities and extension hook."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient

from muster.extensions import register_capabilities, register_hook, reset_extensions
from muster.main import create_app


def test_capabilities_core_only(client):
    resp = client.get("/api/v1/capabilities")
    assert resp.status_code == 200
    body = resp.json()
    assert body["edition"] == "core"
    assert "enable_shelved" not in body
    assert body["features"] == {
        "connectors": True,
        "checks": True,
        "baselines": True,
        "api_tokens": True,
        "local_admin": True,
        "multi_idp": False,
    }


def test_stripped_team_endpoints_are_not_mounted(client):
    # Core endpoints stay open.
    assert client.get("/api/v1/overview").status_code == 200
    assert client.get("/api/v1/baselines").status_code == 200
    assert client.get("/api/v1/coverage").status_code == 200

    # Team/Enterprise/Shelved endpoints are absent in Core.
    for method, path in (
        ("GET", "/api/v1/alerts/channels"),
        ("GET", "/api/v1/owners"),
        ("GET", "/api/v1/waivers"),
        ("GET", "/api/v1/evidence/summary"),
        ("PUT", "/api/v1/spec/slas"),
        ("PUT", "/api/v1/spec/lock"),
        ("GET", "/api/v1/roles"),
        ("GET", "/api/v1/inbox"),
        ("GET", "/api/v1/auth/oidc/start"),
        ("POST", "/api/v1/auth/owner/login"),
    ):
        r = client.request(method, path)
        assert r.status_code in (404, 405), (method, path, r.status_code)


def test_extension_hook_mounts_router_and_capabilities():
    ext_router = APIRouter(prefix="/api/v1/ext-test")

    @ext_router.get("/ping")
    def ping() -> dict[str, str]:
        return {"pong": "ok"}

    def _register(app) -> None:
        app.include_router(ext_router)
        register_capabilities({"example_ext": True}, edition="team")

    try:
        register_hook(_register)
        ext_app = create_app()
        with TestClient(ext_app) as tc:
            assert tc.get("/api/v1/ext-test/ping").json() == {"pong": "ok"}
            caps = tc.get("/api/v1/capabilities").json()
            assert caps["edition"] == "team"
            assert caps["features"]["example_ext"] is True
            assert caps["features"]["connectors"] is True
    finally:
        reset_extensions()
