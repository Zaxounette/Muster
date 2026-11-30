"""#236: Core detection of dormant active accounts outside baselines (dormant_active_account)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from muster.connectors.demo_data import DemoDataWorld
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type
from muster.identity import join_issues
from muster.models import Base, DirectoryAccount, utcnow
from muster.timeutil import iso_z

TENANT = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'dormant.db'}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


def test_dormant_active_accounts_detected_with_raw(session) -> None:
    now = utcnow()
    stale_login = iso_z(now - timedelta(days=120))
    stale_created = iso_z(now - timedelta(days=150))
    recent_login = iso_z(now - timedelta(days=10))
    recent_created = iso_z(now - timedelta(days=14))

    # 1. Active Okta account with >90d no sign-in -> flagged
    session.add(DirectoryAccount(
        id="idp:1", tenant=TENANT, source="okta", app="idp", external_id="u-1",
        email="stale.okta@acme.test", name="Stale Okta", status="active",
        raw=json.dumps({"id": "u-1", "status": "ACTIVE", "lastLogin": stale_login, "created": stale_created}),
    ))
    # 2. Active Workspace account created >90d ago & never signed in (1970 sentinel) -> flagged
    session.add(DirectoryAccount(
        id="ws:2", tenant=TENANT, source="workspace", app="workspace", external_id="ws-2",
        email="never.ws@acme.test", name="Never WS", status="active",
        attributes=json.dumps([["Created", stale_created], ["Last sign-in", "1970-01-01T00:00:00.000Z"]]),
        raw=json.dumps({"id": "ws-2", "primaryEmail": "never.ws@acme.test", "creationTime": stale_created}),
    ))
    # 3. Recently signed-in active account -> clean
    session.add(DirectoryAccount(
        id="idp:3", tenant=TENANT, source="okta", app="idp", external_id="u-3",
        email="active@acme.test", name="Active User", status="active",
        raw=json.dumps({"id": "u-3", "status": "ACTIVE", "lastLogin": recent_login, "created": stale_created}),
    ))
    # 4. Newly created account (<90d) that never signed in -> clean
    session.add(DirectoryAccount(
        id="idp:4", tenant=TENANT, source="okta", app="idp", external_id="u-4",
        email="newhire@acme.test", name="New Hire", status="active",
        raw=json.dumps({"id": "u-4", "status": "ACTIVE", "lastLogin": None, "created": recent_created}),
    ))
    # 5. Already suspended account with >90d no sign-in -> skipped (leaver checks own it)
    session.add(DirectoryAccount(
        id="ws:5", tenant=TENANT, source="workspace", app="workspace", external_id="ws-5",
        email="susp@acme.test", name="Suspended", status="suspended",
        attributes=json.dumps([["Created", stale_created], ["Last sign-in", stale_login]]),
    ))
    session.commit()

    issues = [i for _, i in join_issues(session, TENANT) if i.code == "dormant_active_account"]
    assert len(issues) == 2
    by_subj = {i.subject: i for i in issues}
    assert ">90 days ago" in by_subj["idp account stale.okta@acme.test"].item
    assert json.loads(by_subj["idp account stale.okta@acme.test"].raw or "{}")["lastLogin"] == stale_login
    assert "never signed in" in by_subj["workspace account never.ws@acme.test"].item
    assert json.loads(by_subj["workspace account never.ws@acme.test"].raw or "{}")["creationTime"] == stale_created


def test_demo_data_world_and_catalog_include_dormant_active_account() -> None:
    ft = get_type("dormant_active_account")
    assert ft is not None and ft.title and ft.fix
    codes = {
        i.code
        for i in DemoDataWorld(leavers=True).config_issues(
            ConfigAuditContext(attributes=frozenset(), groups=frozenset())
        )
    }
    assert "dormant_active_account" in codes
