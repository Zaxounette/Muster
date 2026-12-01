from __future__ import annotations

import pytest

from muster.config import settings


@pytest.fixture()
def configure_tokens(monkeypatch):
    def configure(value: str) -> None:
        monkeypatch.setattr(settings, "api_tokens", value)

    return configure


def test_api_is_open_when_no_tokens_are_configured(client, configure_tokens):
    configure_tokens("")
    assert client.get("/api/v1/overview").status_code == 200


def test_bearer_token_is_required_when_configured(client, configure_tokens):
    configure_tokens("alpha, beta")

    assert client.get("/api/v1/overview").status_code == 401
    assert (
        client.get("/api/v1/overview", headers={"Authorization": "Bearer nope"}).status_code
        == 401
    )
    assert (
        client.get("/api/v1/overview", headers={"Authorization": "Basic alpha"}).status_code
        == 401
    )


def test_every_configured_token_is_accepted(client, configure_tokens):
    configure_tokens("alpha, beta")
    for token in ("alpha", "beta"):
        response = client.get(
            "/api/v1/overview", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200


def test_ops_endpoints_stay_unauthenticated(client, configure_tokens):
    configure_tokens("alpha")
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
    assert client.get("/", follow_redirects=False).status_code == 200
