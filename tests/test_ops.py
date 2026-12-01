from __future__ import annotations

from pydantic import ValidationError

from muster.config import SECRET_FILE_FIELDS, Settings
from muster.db import head_revision, init_db


def test_secret_files_win_over_environment(monkeypatch, tmp_path):
    for field in SECRET_FILE_FIELDS:
        token = tmp_path / field
        token.write_text("from-file\n", encoding="utf-8")
        monkeypatch.setenv(f"MUSTER_{field.upper()}", "from-env")
        monkeypatch.setenv(f"MUSTER_{field.upper()}_FILE", str(token))

    # A plugin's secret (declared by the plugin, not the core) works the same way.
    plugin_file = tmp_path / "okta_token"
    plugin_file.write_text("plugin-from-file\n", encoding="utf-8")
    monkeypatch.setenv("MUSTER_OKTA_TOKEN", "from-env")
    monkeypatch.setenv("MUSTER_OKTA_TOKEN_FILE", str(plugin_file))

    settings = Settings()
    for field in SECRET_FILE_FIELDS:
        assert getattr(settings, field) == "from-file"
    assert settings.okta_token == "plugin-from-file"
    assert not any(name.startswith(("okta", "slack", "google")) for name in SECRET_FILE_FIELDS)


def test_missing_secret_file_fails_fast(monkeypatch, tmp_path):
    monkeypatch.setenv("MUSTER_OKTA_TOKEN_FILE", str(tmp_path / "absent"))
    try:
        Settings()
    except ValidationError as exc:
        assert "MUSTER_OKTA_TOKEN_FILE" in str(exc)
    else:  # pragma: no cover - the assertion above is the test
        raise AssertionError("a missing MUSTER_*_FILE must fail at startup")


def test_mode_controls_whether_this_process_polls(monkeypatch):
    monkeypatch.setenv("MUSTER_MODE", "api")
    assert Settings().runs_pollers is False
    monkeypatch.setenv("MUSTER_MODE", "worker")
    assert Settings().runs_pollers is True
    monkeypatch.setenv("MUSTER_MODE", "all")
    assert Settings().runs_pollers is True
    monkeypatch.setenv("MUSTER_MODE", "sidecar")
    try:
        Settings()
    except ValidationError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unknown MUSTER_MODE must be rejected")


def test_migrations_can_run_out_of_band(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr("muster.db.command.upgrade", lambda *a, **k: calls.append(a))
    monkeypatch.setattr("muster.db.settings.run_migrations", False)

    init_db()
    assert calls == []


def test_readyz_requires_the_schema_head(client):
    body = client.get("/readyz").json()
    assert body["status"] == "ready"
    assert body["schema"] == head_revision()
