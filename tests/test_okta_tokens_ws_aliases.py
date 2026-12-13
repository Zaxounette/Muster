"""#220: Okta orphaned SSWS API tokens and Workspace email alias resolution."""

from __future__ import annotations

import json
from typing import Any

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.finding_types import get as get_type
from muster.identity import join_issues
from muster.models import Base, DirectoryAccount


def _ctx(*active: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        active_emails=frozenset(active),
    )


def _okta(handler: Any) -> OktaConnector:
    return OktaConnector(
        "https://acme.okta.test",
        "tok",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_orphaned_api_token_detection_and_refusal() -> None:
    users = [
        {"id": "u-active", "status": "ACTIVE", "profile": {"email": "active@acme.test"}},
        {"id": "u-susp", "status": "SUSPENDED", "profile": {"email": "susp@acme.test"}},
        {"id": "u-deprov", "status": "DEPROVISIONED", "profile": {"email": "gone@acme.test"}},
    ]
    tokens = [
        {"id": "t-ok", "name": "Active Admin Token", "userId": "u-active"},
        {"id": "t-susp", "name": "Suspended Admin Token", "userId": "u-susp", "tokenValue": "secret-val"},
        {"id": "t-deprov", "name": "Deprovisioned Token", "userId": "u-deprov"},
        {"id": "t-missing", "name": "Deleted Creator Token", "userId": "u-deleted"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/users":
            return httpx.Response(200, json=users)
        if path == "/api/v1/api-tokens":
            return httpx.Response(200, json=tokens)
        if path in ("/api/v1/groups/rules", "/api/v1/mappings", "/api/v1/logs", "/api/v1/apps"):
            return httpx.Response(200, json=[])
        if path == "/api/v1/meta/types/user":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    conn = _okta(handler)
    issues = [i for i in conn.config_issues(_ctx()) if i.code == "orphaned_api_token"]
    assert len(issues) == 3
    by_name = {i.subject: i for i in issues}
    assert "suspended" in by_name["Suspended Admin Token"].item
    assert "secret-val" not in (by_name["Suspended Admin Token"].raw or "")
    assert "deprovisioned" in by_name["Deprovisioned Token"].item
    assert "missing" in by_name["Deleted Creator Token"].item

    def refused_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/api-tokens":
            return httpx.Response(403, json={"errorSummary": "Forbidden"})
        if request.url.path == "/api/v1/users":
            return httpx.Response(200, json=users)
        if request.url.path in ("/api/v1/groups/rules", "/api/v1/mappings", "/api/v1/logs", "/api/v1/apps"):
            return httpx.Response(200, json=[])
        if request.url.path == "/api/v1/meta/types/user":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    refused = _okta(refused_handler)
    assert [i for i in refused.config_issues(_ctx()) if i.code == "orphaned_api_token"] == []
    assert any("orphaned_api_token" in u.codes for u in refused.config_unread())


def test_workspace_email_aliases_in_groups_and_gmail_delegates() -> None:
    ws_users = [
        {
            "id": "1",
            "primaryEmail": "alice.jones@acme.test",
            "name": {"fullName": "Alice Jones"},
            "suspended": False,
            "archived": False,
            "aliases": ["alice.smith@acme.test"],
            "nonEditableAliases": ["alice@sub.acme.test"],
        },
        {
            "id": "2",
            "primaryEmail": "bob.lee@acme.test",
            "name": {"fullName": "Bob Lee"},
            "suspended": True,
            "archived": False,
            "aliases": ["bob.old@acme.test"],
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": ws_users})
        if path.endswith("/groups"):
            return httpx.Response(200, json={"groups": [{"email": "eng@acme.test", "name": "Eng"}]})
        if path.endswith("/groups/eng@acme.test/members"):
            return httpx.Response(200, json={
                "members": [{"email": "alice.smith@acme.test", "type": "USER", "role": "MEMBER"}]
            })
        if path.endswith("/users/alice.jones@acme.test/settings/delegates"):
            return httpx.Response(200, json={
                "delegates": [
                    {"delegateEmail": "alice@sub.acme.test", "verificationStatus": "accepted"},
                    {"delegateEmail": "bob.old@acme.test", "verificationStatus": "accepted"},
                ]
            })
        if path.endswith("/users/bob.lee@acme.test/settings/delegates"):
            return httpx.Response(200, json={"delegates": []})
        return httpx.Response(404)

    conn = WorkspaceConnector(
        lambda: "dir-tok",
        "acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        gmail_token_factory=lambda _email: (lambda: "gmail-tok"),
    )
    assert conn.alias_map() == {
        "alice.smith@acme.test": "alice.jones@acme.test",
        "alice@sub.acme.test": "alice.jones@acme.test",
        "bob.old@acme.test": "bob.lee@acme.test",
    }
    assert conn.resolve_email("alice.smith@acme.test") == "alice.jones@acme.test"
    assert conn.resolve_email("alice@sub.acme.test") == "alice.jones@acme.test"
    assert conn.group_members("eng@acme.test") == {"alice.jones@acme.test"}

    # Gmail delegate check: alice@sub.acme.test resolves to active alice.jones (clean),
    # while bob.old@acme.test resolves to suspended bob.lee (caught!).
    delegates = [
        i for i in conn.config_issues(_ctx("alice.jones@acme.test"))
        if i.code == "gmail_delegate_risk"
    ]
    assert len(delegates) == 1
    assert "bob.lee@acme.test -> alice.jones@acme.test" == delegates[0].subject

    # WorkspacePlugin.accounts includes Aliases attribute
    accts = {a.email: a for a in WorkspacePlugin(conn).accounts()}
    assert dict(accts["alice.jones@acme.test"].attributes)["Aliases"] == (
        "alice.smith@acme.test, alice@sub.acme.test"
    )


def test_identity_join_recognizes_workspace_aliases(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'aliases.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        tenant = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"
        session.add(DirectoryAccount(
            id="idp:1", tenant=tenant, source="okta", app="idp", external_id="u-1",
            email="alice.smith@acme.test", name="Alice Jones", status="active",
        ))
        session.add(DirectoryAccount(
            id="ws:1", tenant=tenant, source="workspace", app="workspace", external_id="ws-1",
            email="alice.jones@acme.test", name="Alice Jones", status="active",
            attributes=json.dumps([["Aliases", "alice.smith@acme.test"]]),
        ))
        session.commit()
        issues = [i for _, i in join_issues(session, tenant) if i.code == "email_mismatch"]
        assert issues == []
    finally:
        session.close()
        engine.dispose()


def test_demo_data_world_and_catalog_include_orphaned_api_token() -> None:
    ft = get_type("orphaned_api_token")
    assert ft is not None and ft.title and ft.fix
    codes = {i.code for i in DemoDataWorld(leavers=True).config_issues(_ctx("nyota.uhura@acme.test"))}
    assert "orphaned_api_token" in codes
