from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from muster.connectors.demo_data.world import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.connectors.workspace.client import DRIVE_READONLY_SCOPE, WorkspaceConnector
from muster.connectors.workspace.plugin import PLUGIN
from muster.finding_types import get as get_type
from muster.identity import rehire_inherited_access_issues
from muster.models import Base, DirectoryAccount
from muster.spec import Baseline, GrantTarget, Spec


def _ctx(*active_emails: str) -> ConfigAuditContext:
    return ConfigAuditContext(
        attributes=frozenset(),
        groups=frozenset(),
        grants=frozenset(),
        active_emails=frozenset(active_emails),
    )


def test_222_shared_drive_direct_leaver_flags_direct_leaver_ignores_group_and_active() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "active@acme.test", "suspended": False},
                {"primaryEmail": "leaver@acme.test", "suspended": False},
                {"primaryEmail": "susp@acme.test", "suspended": True},
            ]})
        if path == "/drive/v3/drives":
            return httpx.Response(200, json={"drives": [
                {"id": "drv-1", "name": "Finance Close"},
            ]})
        if path == "/drive/v3/files/drv-1/permissions":
            return httpx.Response(200, json={"permissions": [
                {"id": "p1", "type": "user", "role": "organizer", "emailAddress": "active@acme.test"},
                {"id": "p2", "type": "user", "role": "writer", "emailAddress": "susp@acme.test"},
                {"id": "p3", "type": "user", "role": "reader", "emailAddress": "leaver@acme.test"},
                {"id": "p4", "type": "group", "role": "writer", "emailAddress": "finance@acme.test"},
            ]})
        if path == "/drive/v3/files":
            return httpx.Response(200, json={"files": []})
        raise AssertionError(path)

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        drive_token=lambda: "drv-tok",
    )
    issues = [i for i in ws.config_issues(_ctx("active@acme.test")) if i.code == "shared_drive_direct_leaver"]
    assert [i.subject for i in issues] == [
        "susp@acme.test -> Finance Close",
        "leaver@acme.test -> Finance Close",
    ]
    raw = json.loads(issues[0].raw or "{}")
    assert raw["drive"]["id"] == "drv-1"
    assert raw["permission"]["role"] == "writer"
    assert get_type("shared_drive_direct_leaver").short == "Shared drive direct leaver"


def test_222_shared_drive_coverage_gap_and_plugin_setting() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [{"primaryEmail": "active@acme.test"}]})
        if path == "/drive/v3/drives":
            return httpx.Response(403, json={"error": {"code": 403}})
        return httpx.Response(404, json={})

    ws = WorkspaceConnector(
        lambda: "tok",
        domain="acme.test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        drive_token=lambda: "drv-tok",
    )
    assert ws.config_issues(_ctx("active@acme.test")) == []
    unread = ws.config_unread()
    assert len(unread) == 1
    assert unread[0].codes == ("shared_drive_direct_leaver",)
    assert DRIVE_READONLY_SCOPE in unread[0].reason
    assert PLUGIN.settings_defaults["google_drive_audit"] is True
    assert "google_drive_audit" not in PLUGIN.optional_settings
    assert "google_drive_audit" in PLUGIN.settings_defaults


def test_222_rehire_inherited_access_detects_non_baseline_groups_on_older_app_account() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)
    old = (now - timedelta(days=120)).isoformat().replace("+00:00", "Z")
    new = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
    same_day = (now - timedelta(days=119)).isoformat().replace("+00:00", "Z")

    spec = Spec(
        tenant="acme",
        sla_minutes=60,
        raw="",
        baselines=(Baseline(
            id="eng",
            when="department == 'Eng'",
            grants=(GrantTarget(app="workspace", group="eng-platform"),),
        ),),
    )

    with Session(engine) as session:
        session.add_all([
            DirectoryAccount(
                id="idp:rehire", tenant="acme", source="okta", app="idp",
                external_id="u-rehire", email="rehire@acme.test", name="Rehire", status="active",
                raw=json.dumps({"id": "u-rehire", "created": new}),
            ),
            DirectoryAccount(
                id="ws:rehire", tenant="acme", source="workspace", app="workspace",
                external_id="g-rehire", email="rehire@acme.test", name="Rehire", status="active",
                raw=json.dumps({"primaryEmail": "rehire@acme.test", "creationTime": old}),
                groups=json.dumps(["eng-platform@acme.test", "legacy-finance@acme.test"]),
            ),
            DirectoryAccount(
                id="idp:normal", tenant="acme", source="okta", app="idp",
                external_id="u-normal", email="normal@acme.test", name="Normal", status="active",
                raw=json.dumps({"id": "u-normal", "created": same_day}),
            ),
            DirectoryAccount(
                id="ws:normal", tenant="acme", source="workspace", app="workspace",
                external_id="g-normal", email="normal@acme.test", name="Normal", status="active",
                raw=json.dumps({"primaryEmail": "normal@acme.test", "creationTime": old}),
                groups=json.dumps(["eng-platform@acme.test", "extra-group@acme.test"]),
            ),
        ])
        session.commit()
        issues = rehire_inherited_access_issues(session, "acme", spec)

    assert len(issues) == 1
    plugin_id, issue = issues[0]
    assert plugin_id == "directory"
    assert issue.code == "rehire_inherited_access"
    assert issue.subject == "workspace account rehire@acme.test"
    assert "legacy-finance@acme.test" in (issue.item or "")
    assert get_type("rehire_inherited_access").short == "Rehire inherited pre-exit access"


def test_222_demo_data_world_emits_shared_drive_and_rehire_issues() -> None:
    issues = DemoDataWorld(leavers=True).config_issues(_ctx())
    codes = {i.code for i in issues}
    assert {"shared_drive_direct_leaver", "rehire_inherited_access"} <= codes
