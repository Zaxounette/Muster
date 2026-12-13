"""Phase 2 (EPIC #114): unified cross-tool user directory and profile API."""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import delete

from muster.config import settings
from muster.db import get_session_factory
from muster.models import DirectoryAccount


def _seed_accounts(rows: list[DirectoryAccount]) -> None:
    session = get_session_factory()()
    try:
        for row in rows:
            session.merge(row)
        session.commit()
    finally:
        session.close()


def _cleanup_accounts(ids: list[str]) -> None:
    session = get_session_factory()()
    try:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.id.in_(ids)))
        session.commit()
    finally:
        session.close()


def test_people_list_includes_unified_summary_fields(client):
    tenant = settings.tenant
    t1 = datetime(2026, 12, 1, 10, 0, 0)
    t2 = datetime(2026, 12, 1, 12, 30, 0)
    email = "nina.patel@acme.test"
    ids = [
        f"{tenant}:okta:idp:idp:u-nina-test",
        f"{tenant}:workspace:workspace:ws-nina-test",
        f"{tenant}:slack:slack:U-NINA-TEST",
    ]
    rows = [
        DirectoryAccount(
            id=ids[0],
            tenant=tenant,
            source="okta:idp",
            source_idp="okta",
            app="idp",
            external_id="u-nina-test",
            email=email,
            name="Nina Patel",
            status="active",
            last_seen=t1,
            attributes=json.dumps([
                ["Status", "active"],
                ["department", "Engineering"],
                ["title", "Staff Security Engineer"],
                ["workerType", "Full-Time"],
                ["manager", "khan.noonien@acme.test"],
            ]),
            groups=json.dumps(["eng-security", "all-staff"]),
            privilege="Super Admin",
        ),
        DirectoryAccount(
            id=ids[1],
            tenant=tenant,
            source="workspace",
            app="workspace",
            external_id="ws-nina-test",
            email=email,
            name="Nina Patel",
            status="active",
            last_seen=t2,
            attributes=json.dumps([
                ["Org unit", "/Engineering/Security"],
                ["2SV enrolled", "yes"],
                ["Title", "Security Eng"],
                ["Last sign-in", "2026-12-01T11:15:00Z"],
            ]),
            groups=json.dumps(["sec@acme.test"]),
            privilege="Google Super Admin",
        ),
        DirectoryAccount(
            id=ids[2],
            tenant=tenant,
            source="slack",
            app="slack",
            external_id="U-NINA-TEST",
            email=email,
            name="Nina Patel",
            status="active",
            last_seen=t1,
            attributes=json.dumps([
                ["Time zone", "America/New_York"],
                ["Admin", "yes"],
            ]),
            groups=None,
            privilege=None,
        ),
    ]
    _seed_accounts(rows)
    try:
        res = client.get("/api/v1/people")
        assert res.status_code == 200
        body = res.json()
        priya = next(p for p in body["people"] if p["email"] == email)

        assert priya["department"] == "Engineering"
        assert priya["title"] == "Staff Security Engineer"
        assert priya["standing_privileges"] == ["Super Admin", "Google Super Admin"]

        search = priya["search_attributes"]
        assert "engineering" in search
        assert "staff security engineer" in search
        assert "full-time" in search
        assert "super admin" in search
        assert "google super admin" in search
        assert "workspace" in search
        assert "slack" in search
        assert "/engineering/security" in search
    finally:
        _cleanup_accounts(ids)


def test_person_detail_returns_structured_cross_tool_profile(client):
    tenant = settings.tenant
    t_old = datetime(2026, 12, 1, 9, 0, 0)
    t_new = datetime(2026, 12, 1, 14, 45, 0)
    email = "sam.okafor@acme.test"
    ids = [
        f"{tenant}:okta:idp:idp:u-picard",
        f"{tenant}:workspace:workspace:ws-sam",
        f"{tenant}:gcp:gcp:gcp-sam",
    ]
    rows = [
        DirectoryAccount(
            id=ids[0],
            tenant=tenant,
            source="okta:idp",
            source_idp="okta",
            app="idp",
            external_id="u-picard",
            email=email,
            name="Sam Okafor",
            status="active",
            last_seen=t_old,
            attributes=json.dumps([
                ["Status", "active"],
                ["department", "Infrastructure"],
                ["title", "Cloud Architect"],
                ["workerType", "Contractor"],
                ["location", "London"],
                ["hireDate", "2025-03-10"],
            ]),
            groups=json.dumps(["infra-core"]),
            privilege=None,
        ),
        DirectoryAccount(
            id=ids[1],
            tenant=tenant,
            source="workspace",
            app="workspace",
            external_id="ws-sam",
            email=email,
            name="Sam Okafor",
            status="active",
            last_seen=t_old,
            attributes=json.dumps([
                ["Org unit", "/Infra"],
                ["2SV enrolled", "yes"],
                ["Title", "Architect (WS)"],
                ["License", "Enterprise Plus"],
            ]),
            groups=json.dumps(["infra@acme.test", "oncall@acme.test"]),
            privilege=None,
        ),
        DirectoryAccount(
            id=ids[2],
            tenant=tenant,
            source="gcp",
            app="gcp",
            external_id="gcp-sam",
            email=email,
            name="Sam Okafor",
            status="active",
            last_seen=t_new,
            attributes=json.dumps([
                ["Billing role", "Admin"],
            ]),
            groups=None,
            privilege="Organization Admin",
        ),
    ]
    _seed_accounts(rows)
    try:
        res = client.get("/api/v1/people/detail", params={"key": email})
        assert res.status_code == 200
        detail = res.json()

        assert detail["department"] == "Infrastructure"
        assert detail["title"] == "Cloud Architect"
        assert detail["standing_privileges"] == ["Organization Admin"]

        profile = detail["profile"]
        attrs = profile["attributes"]
        # IdP attributes take precedence over colliding downstream attributes.
        assert attrs["department"] == "Infrastructure"
        assert attrs["title"] == "Cloud Architect"
        assert attrs["workerType"] == "Contractor"
        assert attrs["location"] == "London"
        assert attrs["hireDate"] == "2025-03-10"
        # Normalized downstream attributes merge cleanly when non-colliding.
        assert attrs["ou"] == "/Infra"
        assert attrs["twoStepEnrolled"] == "yes"
        assert attrs["license"] == "Enterprise Plus"
        # Non-canonical downstream attributes are prefixed by app.
        assert attrs["gcp:Billing role"] == "Admin"
        assert "Status" not in attrs and "status" not in attrs

        assert profile["standing_privileges"] == [
            {
                "app": "gcp",
                "app_label": "Google Cloud (GCP)",
                "privilege": "Organization Admin",
            }
        ]

        linked = {a["app"]: a for a in profile["linked_apps"]}
        assert set(linked) == {"idp", "workspace", "gcp"}
        assert linked["idp"]["group_count"] == 1
        assert linked["workspace"]["group_count"] == 2
        assert linked["gcp"]["group_count"] is None
        assert linked["gcp"]["privilege"] == "Organization Admin"
        assert linked["gcp"]["observed_at"] == "2026-12-01T14:45:00Z"

        assert profile["last_observed_at"] == "2026-12-01T14:45:00Z"
    finally:
        _cleanup_accounts(ids)
