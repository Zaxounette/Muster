"""#27: legacy mode with no API token refuses to start unless allowed.

User decision, 2026-11-23: never serve an open API by accident, whatever
MUSTER_ENV says. MUSTER_ALLOW_OPEN_API=true is the explicit way to run one (local demo
and tests only).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from muster.config import settings
from muster.main import create_app
from muster.security import (
    OPEN_API_ALLOWED,
    OpenApiRefused,
    check_open_api,
)


@pytest.fixture()
def legacy_no_token(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "legacy")
    monkeypatch.setattr(settings, "api_tokens", "")
    monkeypatch.setattr(settings, "mode", "all")
    monkeypatch.setattr(settings, "allow_open_api", False)


@pytest.mark.parametrize("env", ["dev", "production", "local"])
def test_legacy_mode_with_no_token_refuses_whatever_bw_env_says(legacy_no_token, monkeypatch, env):
    monkeypatch.setattr(settings, "env", env)
    with pytest.raises(OpenApiRefused) as refused:
        check_open_api()
    message = str(refused.value)
    for way_out in ("MUSTER_API_TOKENS", "MUSTER_AUTH_MODE=team", "MUSTER_ALLOW_OPEN_API=true", "Muster did not start"):
        assert way_out in message


def test_the_app_does_not_start_and_logs_why(legacy_no_token, caplog):
    with caplog.at_level("ERROR", logger="muster"):
        with pytest.raises(OpenApiRefused):
            with TestClient(create_app()):
                pass
    assert "Muster did not start" in caplog.text


def test_allowed_open_api_starts_with_a_warning(legacy_no_token, monkeypatch, caplog):
    monkeypatch.setattr(settings, "allow_open_api", True)
    assert check_open_api() == OPEN_API_ALLOWED
    with caplog.at_level("WARNING", logger="muster"):
        with TestClient(create_app()) as client:
            assert client.get("/healthz").status_code == 200
    assert "anyone who can reach this port" in caplog.text


def test_a_static_token_is_enough(legacy_no_token, monkeypatch):
    monkeypatch.setattr(settings, "api_tokens", "machine-secret")
    assert check_open_api() is None


def test_a_blank_token_list_is_no_token(legacy_no_token, monkeypatch):
    monkeypatch.setattr(settings, "api_tokens", " , ")
    with pytest.raises(OpenApiRefused):
        check_open_api()


def test_team_mode_is_not_affected(legacy_no_token, monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "team")
    assert check_open_api() is None


def test_a_worker_serves_no_http_and_is_not_affected(legacy_no_token, monkeypatch):
    monkeypatch.setattr(settings, "mode", "worker")
    assert check_open_api() is None


def test_the_api_only_mode_is_checked_too(legacy_no_token, monkeypatch):
    monkeypatch.setattr(settings, "mode", "api")
    with pytest.raises(OpenApiRefused):
        check_open_api()
