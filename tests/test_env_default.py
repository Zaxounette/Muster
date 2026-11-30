"""#88: MUSTER_ENV defaults to production, so a fresh install is safe.

User decision, 2026-11-24: "dev" relaxes protections (private outbound
destinations, no insecure-cookie warning), so only local development and tests
set it, on purpose.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from muster.config import Settings, settings
from muster.main import DEV_ENV_WARNING, create_app
from muster.outbound import DestinationError, check_destination


def test_the_code_default_is_production():
    assert Settings.model_fields["env"].default == "production"


@pytest.fixture()
def default_env(monkeypatch):
    monkeypatch.setattr(settings, "env", Settings.model_fields["env"].default)
    monkeypatch.setattr(settings, "allow_private_destinations", False)


@pytest.mark.parametrize("url", ["https://169.254.169.254/latest/meta-data", "https://10.1.2.3/hook"])
def test_with_the_defaults_private_destinations_are_refused(default_env, url):
    with pytest.raises(DestinationError):
        check_destination(url)


def test_dev_allows_them_on_purpose(monkeypatch):
    monkeypatch.setattr(settings, "env", "dev")
    monkeypatch.setattr(settings, "allow_private_destinations", False)
    check_destination("https://10.1.2.3/hook")


def test_startup_names_the_environment_and_warns_in_dev(monkeypatch, caplog):
    monkeypatch.setattr(settings, "env", "dev")
    with caplog.at_level("INFO", logger="muster"):
        with TestClient(create_app()):
            pass
    assert "MUSTER_ENV=dev" in caplog.text and DEV_ENV_WARNING in caplog.text


def test_startup_in_production_has_no_dev_warning(default_env, caplog):
    with caplog.at_level("INFO", logger="muster"):
        with TestClient(create_app()):
            pass
    assert "MUSTER_ENV=production" in caplog.text and DEV_ENV_WARNING not in caplog.text
