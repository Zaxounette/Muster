"""Q2: connector addresses and files, and where alerts may be sent."""

from __future__ import annotations

import pytest

from muster.config import settings
from muster.outbound import DestinationError, check_destination


@pytest.fixture()
def prod(monkeypatch):
    monkeypatch.setattr(settings, "env", "prod")
    monkeypatch.setattr(settings, "allow_private_destinations", False)


@pytest.mark.parametrize("url", ["https://169.254.169.254/latest/meta-data", "https://127.0.0.1/hook",
                                 "https://10.1.2.3/hook", "https://[::1]/hook", "https://localhost/hook"])
def test_private_destinations_are_refused(prod, url):
    with pytest.raises(DestinationError):
        check_destination(url)


@pytest.mark.parametrize("url", ["https://[fe80::1%eth0]/hook", "https://[fe80::1%25eth0]/hook"])
def test_ipv6_link_local_with_a_zone_is_refused(prod, url):
    with pytest.raises(DestinationError):
        check_destination(url)


def test_a_resolved_link_local_address_with_a_zone_is_refused(prod, monkeypatch):
    import socket

    def resolve(host, port, *args, **kwargs):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%eth0", 0, 0, 2))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with pytest.raises(DestinationError):
        check_destination("https://hook.example.com/hook")


def test_public_destinations_pass_and_the_setting_allows_private(prod, monkeypatch):
    assert check_destination("https://8.8.8.8/hook")
    monkeypatch.setattr(settings, "allow_private_destinations", True)
    assert check_destination("https://10.1.2.3/hook")


def test_a_connector_address_must_be_public(client, prod):
    body = {"enabled": False, "values": {"okta_org_url": "https://169.254.169.254"}}
    refused = client.put("/api/v1/connectors/okta/config", json=body)
    assert refused.status_code == 422 and "private or internal" in refused.json()["detail"]


def test_a_new_address_needs_the_credential_again(client, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyMTI=")
    first = client.put("/api/v1/connectors/okta/config", json={
        "enabled": False, "values": {"okta_org_url": "https://acme.okta.com"},
        "secrets": {"okta_token": {"value": "00-secret-token"}}})
    assert first.status_code == 200, first.text
    moved = client.put("/api/v1/connectors/okta/config", json={
        "enabled": False, "values": {"okta_org_url": "https://other.example.com"}})
    assert moved.status_code == 422 and "enter the credential again" in moved.json()["detail"]
    again = client.put("/api/v1/connectors/okta/config", json={
        "enabled": False, "values": {"okta_org_url": "https://other.example.com"},
        "secrets": {"okta_token": {"value": "00-another-token"}}})
    assert again.status_code == 200, again.text
    client.put("/api/v1/connectors/okta/config", json={
        "enabled": False, "values": {"okta_org_url": ""}, "secrets": {"okta_token": {"clear": True}}})


def test_a_key_file_path_is_under_the_secret_directory(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "secret_file_dir", str(tmp_path))
    # Raw google_service_account_file path is no longer writable via the UI config API at all.
    plain_refused = client.put("/api/v1/connectors/workspace/config", json={
        "enabled": False, "values": {"google_service_account_file": "/etc/passwd"}})
    assert plain_refused.status_code == 422 and "google_service_account_file" in plain_refused.json()["detail"]

    # file: secret references on google_service_account_json must stay inside secret_file_dir.
    refused = client.put("/api/v1/connectors/workspace/config", json={
        "enabled": False, "secrets": {"google_service_account_json": {"ref": "file:/etc/passwd"}}})
    assert refused.status_code == 422
    key_file = tmp_path / "key.json"
    key_file.write_text('{"client_email":"sa@test.iam.gserviceaccount.com","private_key":"k"}', encoding="utf-8")
    inside = client.put("/api/v1/connectors/workspace/config", json={
        "enabled": False, "secrets": {"google_service_account_json": {"ref": f"file:{key_file}"}}})
    assert inside.status_code == 200, inside.text
    client.put("/api/v1/connectors/workspace/config", json={
        "enabled": False, "secrets": {"google_service_account_json": {"clear": True}}})
