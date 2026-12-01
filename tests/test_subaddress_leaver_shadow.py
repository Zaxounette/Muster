"""#237: Core detection of +tag sub-addressing shadow accounts (subaddress_leaver_shadow)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from muster.finding_types import get as get_type
from muster.identity import join_issues
from muster.models import Base, DirectoryAccount
from muster.textkeys import canonical_base_email, email_key

TENANT = "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'subaddress.db'}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


def test_canonical_base_email_preserves_email_key_semantics() -> None:
    assert email_key("Alice+slack@Acme.Test") == "alice+slack@acme.test"
    assert canonical_base_email("Alice+slack@Acme.Test") == "alice@acme.test"
    assert canonical_base_email("alice@acme.test") == "alice@acme.test"


def test_leaver_subaddress_shadow_account_flagged_with_raw(session) -> None:
    session.add(DirectoryAccount(
        id="idp:alice", tenant=TENANT, source="okta", app="idp", external_id="u-alice",
        email="alice@acme.test", name="Alice Chen", status="deprovisioned",
    ))
    session.add(DirectoryAccount(
        id="slack:alice-shadow", tenant=TENANT, source="slack", app="slack", external_id="U-ALICE-2",
        email="alice+slack@acme.test", name="Alice Shadow", status="active",
    ))
    session.commit()

    issues = [i for _, i in join_issues(session, TENANT) if i.code == "subaddress_leaver_shadow"]
    assert len(issues) == 1
    issue = issues[0]
    assert issue.app == "slack"
    assert issue.severity == "high"
    assert issue.subject == "slack account alice+slack@acme.test"
    assert "deprovisioned" in issue.item and "alice@acme.test" in issue.item
    payload = json.loads(issue.raw or "{}")
    assert payload["base_email"] == "alice@acme.test"
    assert payload["account"]["email"] == "alice+slack@acme.test"
    assert payload["idp_person"]["status"] == "deprovisioned"


def test_active_duplicate_subaddress_shadow_seat_flagged(session) -> None:
    session.add(DirectoryAccount(
        id="idp:bob", tenant=TENANT, source="okta", app="idp", external_id="u-bob",
        email="bob@acme.test", name="Bob Lee", status="active",
    ))
    session.add(DirectoryAccount(
        id="ws:bob-primary", tenant=TENANT, source="workspace", app="workspace", external_id="ws-1",
        email="bob@acme.test", name="Bob Lee", status="active",
    ))
    session.add(DirectoryAccount(
        id="ws:bob-shadow", tenant=TENANT, source="workspace", app="workspace", external_id="ws-2",
        email="bob+test@acme.test", name="Bob Test", status="active",
    ))
    session.commit()

    issues = [i for _, i in join_issues(session, TENANT) if i.code == "subaddress_leaver_shadow"]
    assert len(issues) == 1
    assert issues[0].severity == "medium"
    assert "shadow +tag seat" in issues[0].item
    assert "bob@acme.test" in issues[0].item


def test_normal_non_subaddressed_accounts_are_clean(session) -> None:
    session.add(DirectoryAccount(
        id="idp:maya", tenant=TENANT, source="okta", app="idp", external_id="u-maya",
        email="maya@acme.test", name="Maya Chen", status="active",
    ))
    session.add(DirectoryAccount(
        id="slack:maya", tenant=TENANT, source="slack", app="slack", external_id="U-MAYA",
        email="maya@acme.test", name="Maya Chen", status="active",
    ))
    session.commit()

    issues = [i for _, i in join_issues(session, TENANT) if i.code == "subaddress_leaver_shadow"]
    assert issues == []
    ft = get_type("subaddress_leaver_shadow")
    assert ft is not None and ft.title and ft.fix
