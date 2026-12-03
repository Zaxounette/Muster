from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.db import get_session_factory
from muster.models import Finding, Grant, ReconcileRun, Watermark, utcnow
from muster.service import reconcile


def _session():
    return get_session_factory()()


def test_reconcile_is_idempotent():
    session = _session()
    try:
        first = reconcile(session, get_spec(), DemoDataWorld())
        first_grants = session.scalars(select(Grant)).all()
        first_findings = {f.id: f.first_seen for f in session.scalars(select(Finding))}

        second = reconcile(session, get_spec(), DemoDataWorld())
        second_grants = session.scalars(select(Grant)).all()
        second_findings = {f.id: f.first_seen for f in session.scalars(select(Finding))}

        assert first.grants == second.grants == len(first_grants) == len(second_grants)
        assert first.run_id != second.run_id
        # Finding identity and age survive a pass; that is what makes "stuck" meaningful.
        assert first_findings == second_findings
        # Closed findings are kept as history; the summary counts the rest.
        still_open = session.scalars(select(Finding).where(Finding.status != "closed")).all()
        assert second.open_findings == len(still_open)
    finally:
        session.close()


def test_run_history_and_watermark_advance():
    session = _session()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        runs = session.scalars(select(ReconcileRun).order_by(ReconcileRun.started_at)).all()
        assert len(runs) >= 2
        assert all(r.status == "succeeded" for r in runs)

        watermark = session.get(Watermark, "reconcile:full")
        assert watermark is not None
        assert watermark.cursor
    finally:
        session.close()


def test_findings_cover_expected_failures():
    session = _session()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        open_findings = session.scalars(
            select(Finding).where(Finding.status == "open")
        ).all()
        kinds = {((f.grant_id or f.risk_id).split(":")[3], f.hop_kind) for f in open_findings}
        # M1: a finding is about an access or a risk, never both.
        assert all(bool(f.grant_id) != bool(f.risk_id) for f in open_findings)
        assert len(open_findings) == 17
        assert any(kind == "scim" for _, kind in kinds)
        assert any(kind == "iam_binding" for _, kind in kinds)
        assert any(kind == "app_state" for _, kind in kinds)
    finally:
        session.close()


def test_fast_tier_does_not_touch_iam_grants():
    session = _session()
    try:
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        before = {g.id: g.app for g in session.scalars(select(Grant))}
        gcp = {gid for gid, app in before.items() if app == "gcp"}
        gcp_findings = session.scalars(
            select(Finding).join(Grant, Grant.id == Finding.grant_id).where(Grant.app == "gcp")
        ).all()
        assert gcp and gcp_findings

        summary = reconcile(session, get_spec(), DemoDataWorld(), scope="fast")

        after = {g.id: g.app for g in session.scalars(select(Grant))}
        assert {gid for gid, app in after.items() if app == "gcp"} == gcp
        # Configuration findings and unexplained members come from full passes
        # only; the fast tier keeps them but does not evaluate them.
        # Under #82, apps with Pending (within-SLA) grants (e.g. gcp in demo_data)
        # are also promoted into the fast pass so they flip to Passing immediately.
        full_only = {g.id for g in session.scalars(select(Grant).where(Grant.lifecycle.in_(("config", "unexplained"))))}
        assert summary.grants == sum(
            1 for gid, app in after.items() if app in {"workspace", "slack", "gcp"} and gid not in full_only
        )
        assert summary.grants <= len(after)
        # The fast tier never read IAM, so it must not judge (or close) IAM findings.
        for finding in gcp_findings:
            session.refresh(finding)
            assert finding.status != "closed"
        assert session.get(Watermark, "reconcile:fast") is not None
        assert session.get(Watermark, "reconcile:full") is not None
    finally:
        session.close()


def test_finding_workflow_survives_reconciles_and_mutes_expire():
    session = _session()
    try:
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        # An access finding (risks have no grant), in a fixed order so SQLite and
        # Postgres pick the same row (#66).
        finding = session.scalars(
            select(Finding).where(Finding.status == "open", Finding.grant_id.is_not(None))
            .order_by(Finding.id)
        ).first()
        assert finding is not None

        finding.status = "acknowledged"
        finding.assignee = "kim"
        finding.acknowledged_at = utcnow()
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        session.refresh(finding)
        assert finding.status == "acknowledged"
        assert finding.assignee == "kim"

        finding.status = "muted"
        finding.muted_until = utcnow() + timedelta(minutes=30)
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        session.refresh(finding)
        assert finding.status == "muted"

        # Expire the mute: the next pass reopens it on its own.
        finding.muted_until = utcnow() - timedelta(minutes=1)
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        session.refresh(finding)
        assert finding.status == "open"

        # A closed finding whose problem returns is reused, not duplicated.
        finding.status = "closed"
        finding.first_seen = utcnow() - timedelta(hours=9)
        session.commit()
        reconcile(session, get_spec(), DemoDataWorld(), scope="full")
        session.refresh(finding)
        assert finding.status == "open"
        assert finding.acknowledged_at is None
        assert finding.muted_until is None
        assert session.scalar(
            select(Grant.id).where(Grant.id == finding.grant_id)
        ) is not None
    finally:
        session.close()
