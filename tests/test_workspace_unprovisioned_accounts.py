"""Tests for #52 / #53: app accounts that Okta knows but did not provision."""

from __future__ import annotations

import httpx
from sqlalchemy import delete

from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import AppAssignment, AppAssignments
from muster.db import get_session_factory
from muster.directory import unmanaged_results
from muster.finding_types import get as get_type
from muster.identity import unprovisioned_issues
from muster.models import DirectoryAccount
from muster.spec import Baseline, GrantTarget, Spec

TENANT = "unprov-test"


class _World:
    def __init__(self, assignments: AppAssignments | None) -> None:
        self._assignments = assignments

    def app_assignments(self, app: str) -> AppAssignments | None:
        return self._assignments if app == "workspace" else None


def _seed_accounts(session) -> None:
    session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
    session.add_all([
        DirectoryAccount(id=f"{TENANT}:idp:u1", tenant=TENANT, source="okta", app="idp", external_id="u1",
                         email="prov@acme.test", name="Prov", status="active"),
        DirectoryAccount(id=f"{TENANT}:idp:u2", tenant=TENANT, source="okta", app="idp", external_id="u2",
                         email="unprov@acme.test", name="Unprov", status="active"),
        DirectoryAccount(id=f"{TENANT}:idp:u3", tenant=TENANT, source="okta", app="idp", external_id="u3",
                         email="staged@acme.test", name="Staged", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u1", tenant=TENANT, source="workspace", app="workspace", external_id="ws-1",
                         email="prov@acme.test", name="Prov", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u2", tenant=TENANT, source="workspace", app="workspace", external_id="ws-2",
                         email="unprov@acme.test", name="Unprov", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u3", tenant=TENANT, source="workspace", app="workspace", external_id="ws-3",
                         email="staged@acme.test", name="Staged", status="active"),
        DirectoryAccount(id=f"{TENANT}:ws:u4", tenant=TENANT, source="workspace", app="workspace", external_id="ws-4",
                         email="ghost@acme.test", name="Ghost", status="active"),
    ])
    session.commit()


def test_53_unprovisioned_account_provisioned_staged_and_unknown() -> None:
    session = get_session_factory()()
    try:
        _seed_accounts(session)
        assignments = AppAssignments(
            app="workspace",
            users=(
                AppAssignment(user_id="u1", email="prov@acme.test", status="PROVISIONED"),
                AppAssignment(user_id="u3", email="staged@acme.test", status="STAGED"),
            ),
        )
        issues, acct_limits, app_limits = unprovisioned_issues(session, TENANT, _World(assignments))
        assert app_limits == {}
        assert acct_limits == {("workspace", "staged@acme.test"): "app_user_not_provisioned"}
        assert len(issues) == 1
        plugin_id, issue = issues[0]
        assert plugin_id == "directory"
        assert issue.code == "unprovisioned_account"
        assert issue.subject == "workspace account unprov@acme.test"
        assert issue.people == ("u2",)
        assert get_type("unprovisioned_account").severity == "medium"

        # Unknown user stays unmanaged_account only (no double row in unprovisioned_issues)
        spec = Spec(tenant=TENANT, sla_minutes=60, baselines=(
            Baseline(id="b1", when="", grants=(GrantTarget(app="workspace", group="all"),)),
        ), raw="")
        unmanaged = unmanaged_results(session, spec, now=None)  # type: ignore[arg-type]
        assert [u.person_email for u in unmanaged] == ["ghost@acme.test"]
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
        session.commit()
        session.close()


def test_53_okta_connector_app_assignments_and_missing_scope() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/apps/app-ws/users":
            return httpx.Response(200, json=[
                {"id": "u1", "status": "PROVISIONED", "credentials": {"userName": "prov@acme.test"}},
                {"id": "u3", "status": "STAGED", "profile": {"email": "staged@acme.test"}},
            ])
        return httpx.Response(404, json={})

    okta_ok = OktaConnector(
        "https://acme.okta.test", "tok", push_apps="workspace=app-ws",
        client=httpx.Client(transport=httpx.MockTransport(ok_handler)),
    )
    res = okta_ok.app_assignments("workspace")
    assert res is not None
    assert res.proof_limit is None
    assert [(u.user_id, u.email, u.status) for u in res.users] == [
        ("u1", "prov@acme.test", "PROVISIONED"),
        ("u3", "staged@acme.test", "STAGED"),
    ]

    def forbidden_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/apps/app-ws/users":
            return httpx.Response(403, json={"errorSummary": "Forbidden"})
        return httpx.Response(404, json={})

    okta_403 = OktaConnector(
        "https://acme.okta.test", "tok", push_apps="workspace=app-ws",
        client=httpx.Client(transport=httpx.MockTransport(forbidden_handler)),
    )
    res_403 = okta_403.app_assignments("workspace")
    assert res_403 is not None
    assert res_403.proof_limit == "missing_scope"

    session = get_session_factory()()
    try:
        _seed_accounts(session)
        issues, _, app_limits = unprovisioned_issues(session, TENANT, _World(res_403))
        assert issues == []
        assert app_limits == {"workspace": "missing_scope"}
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
        session.commit()
        session.close()
