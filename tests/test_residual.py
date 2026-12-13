"""Residual access after an exit: tokens and app passwords are proven, never inferred."""

from __future__ import annotations

import httpx
from sqlalchemy import delete

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.base import Person
from muster.connectors.workspace import SECURITY_SCOPE, WorkspaceConnector, WorkspacePlugin
from muster.db import get_session_factory
from muster.models import Grant, Leaver
from muster.service import reconcile
from muster.spec import GrantTarget

LEAVER = Person("u-x", "Ann Lee", "ann@acme.test", "deprovisioned", {})
TARGET = GrantTarget(app="workspace", group="eng@acme.test", path="auto")
MARCO_ONCALL = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:emea-oncall:workspace:auto:emea-oncall:u-riker"


def plugin(user: dict | None, tokens=None, asps=None, security: int = 200, with_scope: bool = True):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append(path)
        if path.endswith("/tokens") or path.endswith("/asps"):
            if security != 200:
                return httpx.Response(security, json={"error": {"code": security}})
            items = tokens if path.endswith("/tokens") else asps
            return httpx.Response(200, json={"items": items or []})
        if path == "/admin/directory/v1/users/ann@acme.test":
            return httpx.Response(404, json={"error": {"code": 404}}) if user is None else httpx.Response(200, json=user)
        if path.endswith("/members"):
            return httpx.Response(200, json={"members": []})
        return httpx.Response(404, json={})

    connector = WorkspaceConnector(
        lambda: "t", "acme.test", client=httpx.Client(transport=httpx.MockTransport(handler)),
        security_token=(lambda: "s") if with_scope else None,
    )
    return WorkspacePlugin(connector), seen


def residual(observation):
    return next(s for s in observation.stages if s.kind == "residual")


def test_suspended_account_with_tokens_is_cleanup_not_access():
    p, _ = plugin({"primaryEmail": "ann@acme.test", "suspended": True},
                  tokens=[{"displayText": "Zoom", "clientId": "c1"}], asps=[{"codeId": 1}])
    obs = p.observe_exit(TARGET, LEAVER)
    stage = residual(obs)
    assert stage.status == "warn"
    assert stage.detail == "1 OAuth grant (Zoom) and 1 app password remain"
    assert "restores the account" in stage.note and '"Zoom"' in stage.raw
    assert obs.actual == "removed"  # the account decides the exit, not the tokens


def test_archived_account_is_an_exit_and_keeps_its_tokens():
    # Archived User license: no sign-in, but tokens come back on an unarchive.
    p, _ = plugin({"primaryEmail": "ann@acme.test", "suspended": False, "archived": True},
                  tokens=[{"displayText": "Zoom"}])
    obs = p.observe_exit(TARGET, LEAVER)
    account = next(s for s in obs.stages if s.kind == "app_state")
    assert account.status == "ok" and account.detail.endswith("is archived")
    assert obs.actual == "removed"
    stage = residual(obs)
    assert stage.status == "warn" and "while the account is archived" in stage.note
    assert "unarchives" in stage.note


def test_archived_account_is_not_access_for_a_joiner():
    p, _ = plugin({"primaryEmail": "ann@acme.test", "archived": True})
    obs = p.observe(TARGET, LEAVER)
    assert obs.stages[0].status == "drift" and obs.actual == "archived"


def test_active_account_tokens_work_now():
    p, _ = plugin({"primaryEmail": "ann@acme.test", "suspended": False}, tokens=[{"displayText": "Notion"}])
    assert residual(p.observe_exit(TARGET, LEAVER)).status == "drift"


def test_no_tokens_is_proven_clean():
    p, _ = plugin({"primaryEmail": "ann@acme.test", "suspended": True})
    stage = residual(p.observe_exit(TARGET, LEAVER))
    assert stage.status == "ok" and stage.detail == "no OAuth tokens and no app passwords"


def test_scope_not_delegated_is_a_missing_scope_never_a_guess():
    for p, _ in (plugin({"suspended": True}, security=403), plugin({"suspended": True}, with_scope=False)):
        stage = residual(p.observe_exit(TARGET, LEAVER))
        assert stage.status == "unk" and stage.proof_limit == "missing_scope"
        assert SECURITY_SCOPE in stage.note and "only reads" in stage.note


def test_deleted_account_needs_no_token_read():
    p, seen = plugin(None)
    stage = residual(p.observe_exit(TARGET, LEAVER))
    assert stage.status == "ok" and "deleted" in stage.detail
    assert not any(path.endswith("/tokens") for path in seen)


def test_residual_never_decides_the_exit_and_shows_as_cleanup(client):
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld(leavers=True))
        grant = session.get(Grant, MARCO_ONCALL)
        kinds = {h.kind: h.status for h in grant.hops}
        assert kinds["residual"] == "warn" and grant.result == "conformant"
    finally:
        session.close()
    try:
        body = client.get("/api/v1/leavers").json()
        marco = next(i for i in body["leavers"] if i["person"]["id"] == "u-riker")
        assert [r["status"] for r in marco["residual"]] == ["warn"]
        assert "Zoom" in marco["residual"][0]["detail"]
        gus = next(i for i in body["leavers"] if i["person"]["id"] == "u-sisko")
        assert all(r["status"] == "ok" for r in gus["residual"])
    finally:
        session = get_session_factory()()
        try:
            session.execute(delete(Leaver))
            session.commit()
            reconcile(session, get_spec(), DemoDataWorld())
        finally:
            session.close()
