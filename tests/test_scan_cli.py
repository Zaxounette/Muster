"""Tests for ephemeral one-shot CLI scan (`muster scan --once`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from muster import cli
from muster.scan import run_ephemeral_scan
from muster.scan_report import render_html_report, render_markdown_report


def test_scan_demo_html_from_outside_repo_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Running `muster scan --once --demo` from any CWD works without alembic.ini or leftover DBs."""
    monkeypatch.chdir(tmp_path)
    out_file = tmp_path / "report.html"

    rc = cli.main(["scan", "--once", "--demo", "--output", str(out_file)])
    assert rc == 1  # Demo data has failing tests -> exit code 1
    assert out_file.is_file()

    content = out_file.read_text(encoding="utf-8")
    assert "<!doctype html>" in content
    assert "Continuous Verification Posture" in content
    assert "Muster Verification Report" in content
    assert "Proof strength" in content
    assert "Not provable" in content
    assert "Unverifiable" not in content
    assert 'class="test-unit"' in content
    assert 'class="test-unit-head"' in content
    assert 'class="test-idx">' in content
    assert 'class="test-idx">#' not in content
    assert 'class="row-toggle"' in content
    assert "Inspected resources" in content
    assert "Evaluated users" in content
    assert "idp account" not in content
    assert "https://cdn." not in content  # 100% self-contained
    # No leftover SQLite DB created in CWD
    assert not list(tmp_path.glob("*.db*"))


def test_scan_demo_json_and_markdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    json_out = tmp_path / "report.json"
    md_out = tmp_path / "report.md"

    rc_json = cli.main(["scan", "--once", "--demo", "--format", "json", "--output", str(json_out)])
    assert rc_json == 1
    data = json.loads(json_out.read_text(encoding="utf-8"))
    assert data["mode"] == "demo"
    assert data["summary"]["total"] > 0
    assert data["summary"]["failing"] > 0
    assert len(data["tests"]) == data["summary"]["total"]
    assert "coverage" in data

    rc_md = cli.main(["scan", "--once", "--demo", "--format", "markdown", "--output", str(md_out)])
    assert rc_md == 1
    md_text = md_out.read_text(encoding="utf-8")
    assert "# Muster One-Time Audit" in md_text
    assert "## Failing tests" in md_text


def test_scan_open_flag_invokes_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    opened: list[str] = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)

    out_file = tmp_path / "opened.html"
    rc = cli.main(["scan", "--once", "--demo", "--open", "--output", str(out_file)])
    assert rc == 1
    assert len(opened) == 1
    assert opened[0].startswith("file:///")
    assert opened[0].endswith("opened.html")


def test_scan_no_connectors_returns_error_code_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    rc = cli.main(["scan", "--once", "--connectors", "none"])
    assert rc == 2


def test_scan_html_report_escapes_untrusted_text() -> None:
    snapshot = {
        "mode": "live",
        "tenant_name": "<script>alert(1)</script> Corp",
        "spec_source": "zero-yaml",
        "scanned_at": "2026-12-03T09:00:00Z",
        "duration_seconds": 1.2,
        "counts": {"people": 1, "leavers": 0, "access_entries": 1},
        "summary": {"total": 1, "failing": 1, "pending": 0, "passing": 0},
        "tests": [
            {
                "id": "rc-1",
                "title": "<img src=x onerror=alert(2)>",
                "category": "risk",
                "app": "gcp",
                "app_label": "Google Cloud (GCP)",
                "status": "failing",
                "affected_count": 1,
                "evaluated_count": 1,
                "evaluated_unit": "users",
                "overdue_minutes": 95,
                "summary": "Bad <b>summary</b>",
                "what_happened": ["<b>Injected</b>"],
                "fix": ["Fix <script>bad()</script>"],
                "members": [
                    {
                        "person_name": "Alice <script>",
                        "person_email": "alice@acme.test",
                        "baseline_id": "eng",
                        "resource": "prod-proj",
                        "resource_type": "IAM binding",
                        "resource_url": "javascript:alert(3)",
                        "status": "failing",
                    }
                ],
                "total_members": 1,
            }
        ],
        "coverage": {
            "grants": 1,
            "verified_share": 100.0,
            "levels": {"verified_at_app": 1},
            "by_app": [],
            "actionable": [],
        },
    }
    html_out = render_html_report(snapshot)
    assert "<script>alert(1)</script>" not in html_out
    assert "<img src=x onerror=alert(2)>" not in html_out
    assert 'href="javascript:alert(3)"' not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out
    assert "Failing for 1h 35m" in html_out

    md_out = render_markdown_report(snapshot)
    assert "Failing for 1h 35m" in md_out


def test_run_ephemeral_scan_restores_global_settings() -> None:
    from muster.config import settings

    before_url = settings.database_url
    before_conn = settings.connectors
    before_plugins = settings.plugins
    snap = run_ephemeral_scan(demo=True)
    assert snap["summary"]["total"] > 0
    assert settings.database_url == before_url
    assert settings.connectors == before_conn
    assert settings.plugins == before_plugins


def test_all_test_summaries_and_what_happened_are_generic() -> None:
    """Ironclad rule: test descriptions are generic; resource-specific details live in affected lists."""
    import re

    snap = run_ephemeral_scan(demo=True)
    email_re = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
    forbidden_substrings = (
        "roles/container.developer",
        "emea-oncall",
        "fin-analysts",
        "sales-emea",
        "priya.nair",
        "marco.rossi",
        "jordan.pike",
        "users lack",
        "user is affected",
        "users are affected",
        "Affects ",
    )
    for test in snap["tests"]:
        summary = str(test.get("summary") or "").strip()
        assert summary, f"empty summary on {test['id']}"
        assert summary.lower() != "passing", f"bare 'Passing' summary on {test['id']}"
        wh_list = [str(s).strip() for s in (test.get("what_happened") or []) if str(s).strip()]
        assert wh_list, f"empty what_happened on {test['id']}"
        combined = summary + " " + " ".join(wh_list)
        assert not email_re.search(combined), f"email leak in {test['id']}: {combined!r}"
        for bad in forbidden_substrings:
            assert bad not in combined, f"resource/count leak {bad!r} in {test['id']}: {combined!r}"
