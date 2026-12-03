from __future__ import annotations

from fastapi.testclient import TestClient


def test_root_routing_and_legacy_ui_redirects_with_frontend_dir(tmp_path, monkeypatch) -> None:
    from muster.config import settings
    from muster.main import create_app

    (tmp_path / "index.html").write_text("<!doctype html><html><body>Muster SPA</body></html>", encoding="utf-8")
    (tmp_path / "theme-boot.js").write_text("/* theme boot */", encoding="utf-8")
    monkeypatch.setattr(settings, "frontend_dir", str(tmp_path))

    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)

    # / redirects to /tests when built frontend is present
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/tests"

    # Legacy /ui and /ui/* return 308 permanent redirects preserving query strings
    resp = client.get("/ui", follow_redirects=False)
    assert resp.status_code == 308
    assert resp.headers["location"] == "/tests"

    resp = client.get("/ui/", follow_redirects=False)
    assert resp.status_code == 308
    assert resp.headers["location"] == "/tests"

    resp = client.get("/ui/home?foo=1", follow_redirects=False)
    assert resp.status_code == 308
    assert resp.headers["location"] == "/tests?foo=1"

    resp = client.get("/ui/tests/rc/abc-123?status=failing&app=gcp", follow_redirects=False)
    assert resp.status_code == 308
    assert resp.headers["location"] == "/tests/rc/abc-123?status=failing&app=gcp"

    # SPA root routes serve index.html
    for path in ("/tests", "/people", "/access", "/reports", "/setup", "/settings/baselines/new", "/settings/baselines/eng-platform"):
        r = client.get(path)
        assert r.status_code == 200
        assert "Muster SPA" in r.text

    # Static assets at root serve directly
    asset = client.get("/theme-boot.js")
    assert asset.status_code == 200
    assert "theme boot" in asset.text

    # Missing static asset returns 404 (not index.html)
    missing_asset = client.get("/missing-script.js")
    assert missing_asset.status_code == 404

    # Unknown /api/* paths return JSON 404 instead of SPA index.html
    api_404 = client.get("/api/v1/does-not-exist")
    assert api_404.status_code == 404
    assert api_404.headers["content-type"].startswith("application/json")
    assert api_404.json() == {"detail": "Not Found"}

    api_post_404 = client.post("/api/v1/does-not-exist")
    assert api_post_404.status_code == 404
    assert api_post_404.json() == {"detail": "Not Found"}

    # Ops and API routes remain reachable before the root static mount
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/v1/auth/config").status_code == 200


def test_headless_root_descriptor_when_frontend_dir_missing(client) -> None:
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 200
    body = resp.json()
    assert body["service"] == "muster"
    assert body["overview"] == "/api/v1/overview"


def test_tenant_display_name_is_human_readable(client) -> None:
    me_body = client.get("/api/v1/me").json()
    assert me_body["tenant_name"] == "Acme Corp"

    overview_body = client.get("/api/v1/overview").json()
    assert overview_body["tenant_name"] == "Acme Corp"

    ov_body = client.get("/api/v1/overview").json()
    assert ov_body["tenant_name"] == "Acme Corp"
