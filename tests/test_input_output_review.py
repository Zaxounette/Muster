"""#9, area 4: input and output (security review Q6, 2026-11-24).

SQL (bound parameters only), YAML (safe_load only), CSV exports (formula
injection), links built from vendor data, cross-origin reads and the
browser's own guard (Content-Security-Policy).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from muster.main import app
from muster.status import parse_rss, parse_statuspage

SRC = Path(__file__).resolve().parents[1] / "src" / "muster"


def test_every_csv_writer_goes_through_the_formula_guard():
    """A new CSV export must use csvsafe.writer, never csv.writer directly."""
    hits = [str(p.relative_to(SRC)) for p in SRC.rglob("*.py")
            if re.search(r"\bcsv\.(writer|DictWriter)\(", p.read_text(encoding="utf-8")) and p.name != "csvsafe.py"]
    assert hits == []


@pytest.mark.parametrize("bad", ["javascript:alert(document.cookie)", "data:text/html,<script>x</script>",
                                 "vbscript:x", "//evil.example/x", "JaVaScRiPt:alert(1)"])
def test_incident_links_from_status_feeds_are_http_only(bad):
    page = parse_statuspage({"incidents": [{"id": "i1", "name": "Outage", "status": "investigating",
                                            "impact": "major", "shortlink": bad, "incident_updates": []}]})
    assert page[0].url == ""
    rss = ("<rss><channel><item><title>Outage</title><link>" + bad.replace("<", "&lt;").replace(">", "&gt;")
           + "</link><guid>g1</guid><description>down</description></item></channel></rss>")
    items = parse_rss(rss)
    assert items and items[0].url == ""


def test_an_https_incident_link_is_kept():
    page = parse_statuspage({"incidents": [{"id": "i1", "name": "Outage", "status": "investigating",
                                            "impact": "major", "shortlink": "https://stspg.io/abc",
                                            "incident_updates": []}]})
    assert page[0].url == "https://stspg.io/abc"


@pytest.mark.parametrize("yaml_text", [
    "tenant: acme\nbaselines:\n  - id: b\n    when: 'department == \"X\"'\n    grant: [[1, 2]]\n",
    "tenant: acme\nbaselines: 5\n",
    "tenant: acme\nbaselines:\n  - 7\n",
    "tenant: acme\nbaselines:\n  - id: b\n    when: 'department == \"X\"'\n    grant: 3\n",
])
def test_a_spec_with_the_wrong_shape_is_a_clear_422_not_a_server_error(yaml_text):
    with TestClient(app, raise_server_exceptions=False) as client:
        preview = client.post("/api/v1/spec/preview", json={"proposed": yaml_text})
        put = client.put("/api/v1/spec", json={"yaml": yaml_text, "reason": "review"})
    assert preview.status_code == 422, preview.text
    assert put.status_code == 422, put.text


def test_no_cross_origin_reads_by_default():
    # The dashboard is served from the same origin; development uses the Vite proxy.
    with TestClient(app) as client:
        response = client.get("/api/v1/auth/config", headers={"Origin": "https://evil.example"})
        preflight = client.options("/api/v1/overview", headers={
            "Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in response.headers
    assert "access-control-allow-origin" not in preflight.headers


def test_responses_carry_a_content_security_policy():
    with TestClient(app) as client:
        policy = client.get("/api/v1/auth/config").headers.get("content-security-policy", "")
        docs = client.get("/docs").headers.get("content-security-policy")
    for part in ("default-src 'self'", "script-src 'self'", "object-src 'none'", "frame-ancestors 'none'",
                 "base-uri 'self'"):
        assert part in policy, part
    assert "unsafe-eval" not in policy and "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]
    assert docs is None  # the API docs page loads its own scripts; it keeps no policy
