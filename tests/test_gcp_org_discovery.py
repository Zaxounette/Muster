"""Tests for automatic Google Cloud Organization ID discovery."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from muster.connector_store import fields_of
from muster.connectors.google_auth import discover_organization_id
from muster.connectors.plugin import discover_plugins


def _sa_settings(project_id: str = "prod-app", google_organization: str = "") -> SimpleNamespace:
    sa = json.dumps({
        "type": "service_account",
        "project_id": project_id,
        "client_email": "muster@prod-app.iam.gserviceaccount.com",
        "private_key": "unused",
        "private_key_id": "k1",
    })
    return SimpleNamespace(
        google_service_account_json=sa,
        google_service_account_file="",
        google_organization=google_organization,
    )


def test_discover_org_id_uses_explicit_override_without_http() -> None:
    called = False

    def fail_token() -> str:
        nonlocal called
        called = True
        return "tok"

    assert discover_organization_id(_sa_settings(google_organization="organizations/123456"), token_fn=fail_token) == "123456"
    assert discover_organization_id(_sa_settings(google_organization="987654"), token_fn=fail_token) == "987654"
    assert called is False


def test_discover_org_id_from_project_get_ancestry() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/v1/projects/prod-app:getAncestry":
            return httpx.Response(200, json={
                "ancestor": [
                    {"resourceId": {"type": "project", "id": "prod-app"}},
                    {"resourceId": {"type": "folder", "id": "111"}},
                    {"resourceId": {"type": "organization", "id": "444555666"}},
                ],
            })
        return httpx.Response(404, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    org_id = discover_organization_id(_sa_settings(), token_fn=lambda: "tok", client=client)
    assert org_id == "444555666"
    assert seen_paths == ["/v1/projects/prod-app:getAncestry"]


def test_discover_org_id_falls_back_to_organizations_search_when_single() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/projects/prod-app:getAncestry":
            return httpx.Response(403, json={"error": {"code": 403}})
        if request.url.path == "/v3/organizations:search":
            return httpx.Response(200, json={"organizations": [{"name": "organizations/777888999"}]})
        return httpx.Response(404, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert discover_organization_id(_sa_settings(), token_fn=lambda: "tok", client=client) == "777888999"


def test_discover_org_id_returns_empty_on_multi_org_or_403() -> None:
    def multi_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/organizations:search":
            return httpx.Response(200, json={
                "organizations": [
                    {"name": "organizations/111"},
                    {"name": "organizations/222"},
                ],
            })
        return httpx.Response(404, json={})

    multi_client = httpx.Client(transport=httpx.MockTransport(multi_handler))
    assert discover_organization_id(_sa_settings(project_id=""), token_fn=lambda: "tok", client=multi_client) == ""

    def forbidden_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 403}})

    forbidden_client = httpx.Client(transport=httpx.MockTransport(forbidden_handler))
    assert discover_organization_id(_sa_settings(), token_fn=lambda: "tok", client=forbidden_client) == ""


def test_discover_org_id_without_credentials_makes_no_network_calls() -> None:
    assert discover_organization_id(SimpleNamespace(google_organization="")) == ""


def test_gcp_and_workspace_fields_omit_google_organization() -> None:
    plugins = discover_plugins()
    gcp_fields = [name for name, _, _ in fields_of(plugins["gcp"])]
    ws_fields = [name for name, _, _ in fields_of(plugins["workspace"])]
    assert gcp_fields == ["google_service_account_file", "google_service_account_json"]
    assert ws_fields == ["google_service_account_file", "google_service_account_json", "google_workspace_domain"]
    assert "google_organization" in plugins["gcp"].settings_defaults
    assert "google_organization" in plugins["workspace"].settings_defaults
