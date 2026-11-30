"""Tests for #54 / #52: Who created each Workspace account (CREATE_USER audit log actor)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import delete

from muster.connectors.plugin import AppAssignments
from muster.connectors.workspace import WorkspaceConnector, WorkspacePlugin
from muster.db import get_session_factory
from muster.directory import unmanaged_results
from muster.identity import unprovisioned_issues
from muster.models import DirectoryAccount
from muster.spec import Baseline, GrantTarget, Spec

TENANT = "creator-test"


class _World:
    def __init__(self, ws: WorkspacePlugin) -> None:
        self._ws = ws

    def app_assignments(self, app: str) -> AppAssignments | None:
        return AppAssignments(app="workspace", users=()) if app == "workspace" else None

    def account_creator(self, app: str, email: str):
        return self._ws.user_create_attribution(email) if app == "workspace" else None


def _ws_plugin(events: list[dict] | None, *, readable: bool = True, configured: bool = True) -> WorkspacePlugin:
    def handler(request: httpx.Request) -> httpx.Response:
        if not readable:
            return httpx.Response(403, json={"error": {"code": 403}})
        if request.url.path == "/admin/reports/v1/activity/users/all/applications/admin":
            return httpx.Response(200, json={"items": events or []})
        if request.url.path == "/admin/reports/v1/activity/users/all/applications/groups_enterprise":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404, json={})

    conn = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        reports_token=(lambda: "rep-tok") if configured else None,
        okta_api_admin="okta-sync@acme.test",
    )
    return WorkspacePlugin(conn)


def _seed(session) -> None:
    session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
    session.add_all([
        DirectoryAccount(id=f"{TENANT}:idp:u1", tenant=TENANT, source="okta", app="idp", external_id="u1",
                         email="known@acme.test", name="Known", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u1", tenant=TENANT, source="workspace", app="workspace", external_id="ws-1",
                         email="known@acme.test", name="Known", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u2", tenant=TENANT, source="workspace", app="workspace", external_id="ws-2",
                         email="guest@acme.test", name="Guest", status="active"),
    ])
    session.commit()


def test_54_created_by_person_okta_retention_and_unreadable() -> None:
    now = (datetime.now(UTC) - timedelta(hours=2)).replace(microsecond=0)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    spec = Spec(tenant=TENANT, sla_minutes=60, baselines=(
        Baseline(id="b1", when="", grants=(GrantTarget(app="workspace", group="all"),)),
    ), raw="")
    session = get_session_factory()()
    try:
        _seed(session)

        # 1. Created by a person -> high severity + exact event JSON + "Created by <actor>"
        person_ev = [
            {
                "id": {"time": ts, "uniqueQualifier": "1"},
                "actor": {"email": "admin@acme.test"},
                "events": [{"name": "CREATE_USER", "parameters": [{"name": "USER_EMAIL", "value": "guest@acme.test"}]}],
            },
            {
                "id": {"time": ts, "uniqueQualifier": "2"},
                "actor": {"email": "admin@acme.test"},
                "events": [{"name": "CREATE_USER", "parameters": [{"name": "USER_EMAIL", "value": "known@acme.test"}]}],
            },
        ]
        ws_person = _ws_plugin(person_ev)
        unmanaged = unmanaged_results(session, spec, now.replace(tzinfo=None), world=_World(ws_person))
        assert len(unmanaged) == 1
        assert unmanaged[0].severity == "high"
        ev_hop = [h for h in unmanaged[0].hops if h.kind == "evidence"][0]
        assert ev_hop.name == "Created by"
        assert ev_hop.detail.startswith("Created by admin@acme.test")
        assert json.loads(ev_hop.raw or "{}")["actor"]["email"] == "admin@acme.test"

        unprov, _, _ = unprovisioned_issues(session, TENANT, _World(ws_person))
        assert len(unprov) == 1
        assert unprov[0][1].severity == "high"
        assert "Created by admin@acme.test" in unprov[0][1].item

        # 2. Created by Okta API admin -> medium severity (severity=None) + "Created by Okta"
        okta_ev = [{
            "id": {"time": ts, "uniqueQualifier": "3"},
            "actor": {"email": "okta-sync@acme.test"},
            "events": [{"name": "CREATE_USER", "parameters": [{"name": "USER_EMAIL", "value": "guest@acme.test"}]}],
        }]
        ws_okta = _ws_plugin(okta_ev)
        unmanaged_okta = unmanaged_results(session, spec, now.replace(tzinfo=None), world=_World(ws_okta))
        assert unmanaged_okta[0].severity is None
        ev_okta = [h for h in unmanaged_okta[0].hops if h.kind == "evidence"][0]
        assert ev_okta.detail.startswith("Created by Okta")

        # 3. Outside retention window -> usage_not_observed proof limit
        ws_old = _ws_plugin([])
        unmanaged_old = unmanaged_results(session, spec, now.replace(tzinfo=None), world=_World(ws_old))
        ev_old = [h for h in unmanaged_old[0].hops if h.kind == "evidence"][0]
        assert ev_old.proof_limit == "usage_not_observed"

        # 4. Audit log not readable -> missing_scope proof limit
        ws_unreadable = _ws_plugin(None, readable=False)
        unmanaged_403 = unmanaged_results(session, spec, now.replace(tzinfo=None), world=_World(ws_unreadable))
        ev_403 = [h for h in unmanaged_403[0].hops if h.kind == "evidence"][0]
        assert ev_403.proof_limit == "missing_scope"
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
        session.commit()
        session.close()
