"""Tests for direct Okta app assignments (#219)."""

from __future__ import annotations

import httpx

from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext


def test_direct_app_assignment_flags_movers_with_scope_user():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/apps":
            return httpx.Response(200, json=[{"id": "0oa-ws", "name": "google"}])
        if request.url.path == "/api/v1/apps/0oa-ws/users":
            return httpx.Response(200, json=[
                {"id": "u1", "scope": "USER", "credentials": {"userName": "mover@acme.test"}},
                {"id": "u2", "scope": "GROUP", "credentials": {"userName": "mover2@acme.test"}},
                {"id": "u3", "scope": "USER", "credentials": {"userName": "nonmover@acme.test"}},
            ])
        return httpx.Response(200, json=[])

    conn = OktaConnector("https://acme.okta.com", "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    ctx = ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset({"eng"}),
        grants=frozenset({("workspace", "auto", "eng")}),
        mover_emails=frozenset({"mover@acme.test", "mover2@acme.test"}),
    )
    issues = conn._direct_app_assignment_issues(ctx)
    assert [(i.code, i.subject) for i in issues] == [("direct_app_assignment", "mover@acme.test")]
