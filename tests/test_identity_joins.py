"""S6: identity join health (2026-11-16; v0.63.0)."""

from __future__ import annotations

from sqlalchemy import delete, select

from muster.db import get_session_factory
from muster.identity import is_placeholder, join_issues, normal_name
from muster.models import DirectoryAccount, utcnow

TENANT = "join-test"


def _row(app: str, ext: str, email: str, name: str, status: str = "active") -> DirectoryAccount:
    return DirectoryAccount(id=f"{TENANT}:{app}:{ext}", tenant=TENANT, source=f"t:{app}", app=app, external_id=ext,
                            email=email.lower(), name=name, status=status, raw=None, last_seen=utcnow())


def test_names_and_placeholders():
    assert normal_name("  José   GARCÍA ") == normal_name("jose garcia") == "jose garcia"
    for email in ("noemail@acme.com", "tbd@acme.com", "no-reply1@acme.com", "ana@example.com", "ana@corp.invalid", ""):
        assert is_placeholder(email), email
    for email in ("ana@acme.com", "noemi@acme.com", "ana@acme.test", "tbd.smith@acme.com"):
        assert not is_placeholder(email), email


def test_join_issues_from_the_directory():
    session = get_session_factory()()
    try:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
        session.add_all([
            _row("idp", "u1", "ana.silva@acme.com", "Ana Silva"),
            _row("idp", "u2", "sam.lee@acme.com", "Sam Lee"),
            _row("idp", "u3", "sam.lee2@acme.com", "Sam  LEE"),  # same name: a rehire?
            _row("idp", "u4", "noemail@acme.com", "Pat Kim"),  # placeholder from an HR import
            _row("idp", "u5", "old@acme.com", "Rui Costa", status="deprovisioned"),  # inactive: ignored
            # Ana's Workspace account kept the old email: same name, one IdP match.
            _row("workspace", "w1", "ana.s@acme.com", "Ana Silva"),
            # Two active Slack accounts for Ana's email.
            _row("slack", "S1", "ana.silva@acme.com", "Ana Silva"),
            _row("slack", "S2", "Ana.Silva@acme.com", "Ana S."),
            # Sam's name matches two IdP people: no guess; a plain unknown account.
            _row("slack", "S3", "slee@acme.com", "Sam Lee"),
            # A deactivated app account is never a join problem.
            _row("workspace", "w2", "ana.old@acme.com", "Ana Silva", status="suspended"),
        ])
        session.commit()
        issues = [issue for plugin, issue in join_issues(session, TENANT) if plugin == "directory"]
        found = {(i.code, i.subject): i for i in issues}
        assert set(found) == {
            ("email_mismatch", "workspace account ana.s@acme.com"),
            ("duplicate_app_accounts", "slack accounts ana.silva@acme.com"),
            ("duplicate_people", "name Sam Lee"),
            ("placeholder_email", "email noemail@acme.com"),
        }
        mismatch = found[("email_mismatch", "workspace account ana.s@acme.com")]
        assert mismatch.people == ("u1",) and mismatch.app == "workspace"
        assert mismatch.item == "the name matches ana.silva@acme.com; the emails differ"
        dup = found[("duplicate_app_accounts", "slack accounts ana.silva@acme.com")]
        assert dup.people == ("u1",) and dup.item == "2 active accounts: S1, S2"
        assert found[("duplicate_people", "name Sam Lee")].people == ("u2", "u3")
        assert all(i.severity is None for i in issues)  # the type's default

        # No IdP read yet: nothing to join against.
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT, DirectoryAccount.app == "idp"))
        session.commit()
        assert join_issues(session, TENANT) == []
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == TENANT))
        session.commit()
        session.close()


def test_the_synthetic_tenant_shows_a_broken_join(client):
    from muster.api import get_spec
    from muster.connectors import DemoDataWorld
    from muster.models import Finding
    from muster.service import reconcile

    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld(leavers=True))
        from muster.models import Risk

        rows = session.execute(select(Finding.type_id, Risk.person_id, Risk.app).join(
            Risk, Risk.id == Finding.risk_id).where(Finding.status == "open",
                                                      Finding.type_id.in_(("email_mismatch", "duplicate_app_accounts",
                                                                           "unmanaged_account")))).all()
        assert ("email_mismatch", "u-kofi", "slack") in rows
        assert ("duplicate_app_accounts", "u-omar", "slack") in rows
        # Kofi's old account is a broken join, not an unknown account.
        assert not any(t == "unmanaged_account" and "UKOFIOLD" in p for t, p, _ in rows)
    finally:
        session.close()
        session = get_session_factory()()
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()


def test_each_admin_is_a_row(client):
    """S7: an admin role is reported as a finding row."""
    from muster.api import get_spec
    from muster.connectors import DemoDataWorld
    from muster.models import Finding, Risk
    from muster.service import reconcile

    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld(leavers=True))

        rows = session.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id).where(
            Finding.type_id == "admin_role")).all()
        assert sorted((g.app, g.person_id, f.status) for f, g in rows) == [
            ("idp", "u-sam", "open"), ("slack", "u-sam", "open"), ("workspace", "u-sam", "open")]
        assert {g.actual for _, g in rows} == {
            "sam.ortiz@acme.test · Super Administrator in Okta",
            "sam.ortiz@acme.test · admin in Slack",
            "sam.ortiz@acme.test · super admin in Google Workspace",
        }
    finally:
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()
