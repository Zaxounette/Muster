"""A5: the Okta API service app (client credentials, private key JWT)."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from muster.connectors.base import ConnectorError
from muster.connectors.okta import OKTA_SCOPES, PLUGIN, OktaConnector, OktaServiceApp

ORG = "https://acme.okta.com"


@pytest.fixture(scope="module")
def keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return pem, key.public_key()


def test_token_request_uses_a_signed_assertion_and_read_only_scopes(keypair):
    pem, public = keypair
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600, "token_type": "Bearer"})

    app = OktaServiceApp(ORG, "0oa-client", pem, "kid-1", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert app() == "at-1" and app() == "at-1"
    assert len(seen) == 1  # cached
    assert str(seen[0].url) == f"{ORG}/oauth2/v1/token"
    form = {k: v[0] for k, v in parse_qs(seen[0].content.decode()).items()}
    assert form["grant_type"] == "client_credentials"
    assert form["scope"].split() == list(OKTA_SCOPES)
    assert all(s.endswith(".read") for s in OKTA_SCOPES)
    claims = jwt.decode(form["client_assertion"], public, algorithms=["RS256"], audience=f"{ORG}/oauth2/v1/token")
    assert claims["iss"] == claims["sub"] == "0oa-client" and claims["exp"] - claims["iat"] == 300
    assert jwt.get_unverified_header(form["client_assertion"])["kid"] == "kid-1"


def test_connector_calls_with_a_bearer_token(keypair):
    pem, _ = keypair
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/oauth2/v1/token":
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600})
        return httpx.Response(200, json=[])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    okta = OktaConnector(ORG, "", client=client, service_app=OktaServiceApp(ORG, "0oa-c", pem, client=client))
    okta._get("/api/v1/groups")
    assert seen[-1].headers["Authorization"] == "Bearer at-2"
    plain = OktaConnector(ORG, "ssws-token", client=client)
    plain._get("/api/v1/groups")
    assert seen[-1].headers["Authorization"] == "SSWS ssws-token"


def test_a_refusal_names_dpop(keypair):
    pem, _ = keypair

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_dpop_proof", "error_description": "The DPoP proof JWT header is missing."})

    app = OktaServiceApp(ORG, "0oa-c", pem, client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(ConnectorError, match="Require DPoP"):
        app()


def test_settings_take_the_key_instead_of_the_token():
    assert dict(PLUGIN.setting_alternatives)["okta_token"] == "okta_private_key"
    assert "okta_private_key" in PLUGIN.secret_settings
    assert "okta_client_id" in PLUGIN.optional_settings and "okta_client_id" not in PLUGIN.secret_settings


def test_build_needs_a_client_id_with_a_key(keypair, monkeypatch):
    from muster.connectors import okta as module

    values = {"okta_org_url": ORG, "okta_private_key": keypair[0], "okta_client_id": ""}
    monkeypatch.setattr(module, "plugin_setting", lambda settings, name: values.get(name, ""))

    class _S:
        leaver_watch_days = 30

    with pytest.raises(ConnectorError, match="OKTA_CLIENT_ID"):
        module._build(_S(), {})
    values["okta_client_id"] = "0oa-c"
    assert module._build(_S(), {})._service_app is not None


def test_a_key_pasted_on_one_line_still_signs(keypair):
    from muster.connectors.okta import _pem

    pem, public = keypair
    one_line = pem.replace("\n", " ")
    assert _pem(one_line) == pem
    assert _pem(pem.replace("\n", "\\n")) == pem  # escaped line breaks
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"access_token": "at", "expires_in": 60})

    OktaServiceApp(ORG, "c", one_line, client=httpx.Client(transport=httpx.MockTransport(handler)))()
    form = {k: v[0] for k, v in parse_qs(seen[0].content.decode()).items()}
    jwt.decode(form["client_assertion"], public, algorithms=["RS256"], audience=f"{ORG}/oauth2/v1/token")
