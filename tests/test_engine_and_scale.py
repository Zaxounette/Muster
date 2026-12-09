"""Focused regression tests for Worker 2 (engine-db-scale)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from muster import db as db_mod
from muster.api import get_spec
from muster.config import settings
from muster.connectors import DemoDataWorld
from muster.models import (
    Base,
    ConnectorConfig,
    Finding,
    Grant,
    GrantPeriod,
    HopState,
    ReconcileRun,
    Risk,
    utcnow,
)
from muster.push_deferral import record_push_observation
from muster.scheduler import _run_once
from muster.service import engine as engine_mod
from muster.service import reconcile


@pytest.fixture()
def isolated_session(tmp_path: Path):
    eng = db_mod._build_engine(f"sqlite:///{tmp_path / 'engine_scale.db'}")
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    s = factory()
    try:
        yield s
    finally:
        s.close()
        eng.dispose()


def test_push_deferral_preserves_grants_history_and_findings(isolated_session: Session) -> None:
    spec = get_spec(isolated_session)
    reconcile(isolated_session, spec, DemoDataWorld(), scope="full")

    before_grants = {
        g.id
        for g in isolated_session.scalars(
            select(Grant).where(Grant.app == "workspace", Grant.group_name == "app-support-l1")
        ).all()
    }
    assert before_grants

    before_findings = {
        f.id
        for f in isolated_session.scalars(
            select(Finding).where(Finding.grant_id.in_(before_grants), Finding.status == "open")
        ).all()
    }
    assert before_findings

    before_open_periods = {
        p.grant_id
        for p in isolated_session.scalars(
            select(GrantPeriod).where(GrantPeriod.grant_id.in_(before_grants), GrantPeriod.ended_at.is_(None))
        ).all()
    }
    assert before_open_periods == before_grants

    record_push_observation(
        isolated_session,
        app="workspace",
        object_key="app-support-l1",
        source="okta_hook",
        verified=True,
        has_state=True,
        event_id="ev-preserve",
        now=utcnow(),
    )
    isolated_session.commit()

    reconcile(isolated_session, spec, DemoDataWorld(), scope="fast")

    after_grants = {
        g.id
        for g in isolated_session.scalars(
            select(Grant).where(Grant.app == "workspace", Grant.group_name == "app-support-l1")
        ).all()
    }
    assert after_grants == before_grants

    after_findings = {
        f.id
        for f in isolated_session.scalars(
            select(Finding).where(Finding.grant_id.in_(before_grants), Finding.status == "open")
        ).all()
    }
    assert after_findings == before_findings

    after_open_periods = {
        p.grant_id
        for p in isolated_session.scalars(
            select(GrantPeriod).where(GrantPeriod.grant_id.in_(before_grants), GrantPeriod.ended_at.is_(None))
        ).all()
    }
    assert after_open_periods == before_grants


def test_rehire_inherited_access_called_once(isolated_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    import muster.identity as identity_mod

    calls = 0
    real_fn = identity_mod.rehire_inherited_access_issues

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_fn(*args, **kwargs)

    monkeypatch.setattr(identity_mod, "rehire_inherited_access_issues", counted)
    reconcile(isolated_session, get_spec(isolated_session), DemoDataWorld(), scope="full")
    assert calls == 1


def test_per_check_error_isolation_preserves_failed_check_risks(
    isolated_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import muster.evaluate as eval_mod
    import muster.identity as identity_mod
    from muster.connectors.plugin import ConfigIssue

    spec = get_spec(isolated_session)

    def synthetic_join(_session, _tenant):
        return [
            (
                "directory",
                ConfigIssue(
                    code="email_mismatch",
                    subject="slack account julian.b@acme.test",
                    item="email does not match IdP",
                    app="slack",
                ),
            )
        ]

    monkeypatch.setattr(identity_mod, "join_issues", synthetic_join)
    reconcile(isolated_session, spec, DemoDataWorld(), scope="full")

    join_risks_before = {
        r.id
        for r in isolated_session.scalars(
            select(Risk).where(Risk.tenant == spec.tenant, Risk.type_id == "email_mismatch")
        ).all()
    }
    assert join_risks_before
    join_findings_before = {
        f.id
        for f in isolated_session.scalars(
            select(Finding).where(Finding.risk_id.in_(join_risks_before), Finding.status == "open")
        ).all()
    }
    assert join_findings_before

    subsequent_called = False
    real_downstream = eval_mod.downstream_extra_issues

    def tracked_downstream(s, w):
        nonlocal subsequent_called
        subsequent_called = True
        return real_downstream(s, w)

    def boom(*_args, **_kwargs):
        raise RuntimeError("join check exploded")

    monkeypatch.setattr(identity_mod, "join_issues", boom)
    monkeypatch.setattr(eval_mod, "downstream_extra_issues", tracked_downstream)

    summary = reconcile(isolated_session, spec, DemoDataWorld(), scope="full")
    assert summary.status == "succeeded"
    assert subsequent_called is True

    join_risks_after = {
        r.id
        for r in isolated_session.scalars(
            select(Risk).where(Risk.tenant == spec.tenant, Risk.type_id == "email_mismatch")
        ).all()
    }
    assert join_risks_after == join_risks_before

    join_findings_after = {
        f.id
        for f in isolated_session.scalars(
            select(Finding).where(Finding.risk_id.in_(join_risks_before), Finding.status == "open")
        ).all()
    }
    assert join_findings_after == join_findings_before


def test_failed_run_error_is_redacted(isolated_session: Session) -> None:
    class _FailingWorld(DemoDataWorld):
        def people(self):
            raise RuntimeError("HTTP 401 Authorization: Bearer secret-bearer-token-xyz987")

    with pytest.raises(RuntimeError):
        reconcile(isolated_session, get_spec(isolated_session), _FailingWorld(), scope="full")

    run = isolated_session.scalars(
        select(ReconcileRun).order_by(ReconcileRun.started_at.desc()).limit(1)
    ).first()
    assert run is not None
    assert run.status == "failed"
    assert run.error is not None
    assert "secret-bearer-token-xyz987" not in run.error


def test_scheduler_rollback_before_watchdog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = db_mod._build_engine(f"sqlite:///{tmp_path / 'sched.db'}")
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    events: list[str] = []

    def boom_reconcile(session, _spec, _world, scope="full"):
        raise RuntimeError("pass failed")

    def spy_watchdog(session):
        assert session.is_active
        events.append("watchdog")
        return []

    monkeypatch.setattr("muster.scheduler.reconcile", boom_reconcile)
    monkeypatch.setattr("muster.scheduler.run_watchdog", spy_watchdog)

    try:
        with pytest.raises(RuntimeError, match="pass failed"):
            _run_once("full", DemoDataWorld(), factory)
        assert events == ["watchdog"]
    finally:
        eng.dispose()


def test_expired_mute_appears_in_open_findings(client) -> None:
    listing = client.get("/api/v1/findings").json()
    assert listing["total"] > 0
    fid = listing["findings"][0]["id"]

    assert client.post(f"/api/v1/findings/{fid}/mute", json={"minutes": 60}).status_code == 200
    assert fid not in {f["id"] for f in client.get("/api/v1/findings", params={"status": "open"}).json()["findings"]}
    assert fid in {f["id"] for f in client.get("/api/v1/findings", params={"status": "muted"}).json()["findings"]}

    session = db_mod.get_session_factory()()
    try:
        finding = session.get(Finding, fid)
        assert finding is not None
        finding.muted_until = utcnow() - timedelta(minutes=5)
        session.commit()
    finally:
        session.close()

    open_rows = client.get("/api/v1/findings", params={"status": "open"}).json()["findings"]
    muted_rows = client.get("/api/v1/findings", params={"status": "muted"}).json()["findings"]
    assert fid in {f["id"] for f in open_rows}
    assert next(f["status"] for f in open_rows if f["id"] == fid) == "open"
    assert fid not in {f["id"] for f in muted_rows}


def test_closed_finding_actions_return_409(client) -> None:
    fid = client.get("/api/v1/findings").json()["findings"][0]["id"]
    session = db_mod.get_session_factory()()
    try:
        finding = session.get(Finding, fid)
        assert finding is not None
        finding.status = "closed"
        finding.closed_at = utcnow()
        session.commit()
    finally:
        session.close()

    assert client.post(f"/api/v1/findings/{fid}/acknowledge", json={}).status_code == 409
    assert client.post(f"/api/v1/findings/{fid}/mute", json={"minutes": 10}).status_code == 409
    assert client.post(f"/api/v1/findings/{fid}/assign", json={"assignee": "kim"}).status_code == 409
    assert client.post(f"/api/v1/findings/{fid}/reopen").status_code == 409


def test_grants_search_escapes_ilike_wildcards(client) -> None:
    assert client.get("/api/v1/grants", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/v1/grants", params={"q": "_"}).json()["total"] == 0


def test_findings_optional_pagination(client) -> None:
    full = client.get("/api/v1/findings").json()
    assert full["total"] >= 3
    assert len(full["findings"]) == full["total"]

    page = client.get("/api/v1/findings", params={"limit": 2, "offset": 1}).json()
    assert page["total"] == full["total"]
    assert page["counts"] == full["counts"]
    assert len(page["findings"]) == 2
    assert [f["id"] for f in page["findings"]] == [f["id"] for f in full["findings"][1:3]]


def test_overview_skips_fernet_decryption_and_uses_sql_agg(client, monkeypatch: pytest.MonkeyPatch) -> None:
    import muster.connector_store as store_mod

    session = db_mod.get_session_factory()()
    try:
        session.merge(
            ConnectorConfig(
                tenant=settings.tenant,
                plugin_id="demo_data",
                enabled=True,
                values="{}",
                secrets='{"api_token": {"kind": "encrypted", "ciphertext": "not-a-valid-fernet-token"}}',
            )
        )
        session.commit()
    finally:
        session.close()

    try:
        def forbid_decrypt(_token: str) -> str:
            raise AssertionError("overview must not decrypt connector secrets")

        monkeypatch.setattr(store_mod, "decrypt", forbid_decrypt)

        resp = client.get("/api/v1/overview")
        assert resp.status_code == 200
        body = resp.json()
        assert body["connectors"] >= 1
        assert body["grants"]["total"] > 0
        assert sum(body["grants"]["by_result"].values()) == body["grants"]["total"]
    finally:
        cleanup = db_mod.get_session_factory()()
        try:
            row = cleanup.get(ConnectorConfig, (settings.tenant, "demo_data"))
            if row is not None:
                cleanup.delete(row)
                cleanup.commit()
        finally:
            cleanup.close()


def test_finding_groups_no_n_plus_1_queries(client) -> None:
    queries: list[str] = []
    eng = db_mod.get_engine()

    def count_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        queries.append(statement)

    event.listen(eng, "before_cursor_execute", count_sql)
    try:
        resp = client.get("/api/v1/finding-groups")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] >= 5
    finally:
        event.remove(eng, "before_cursor_execute", count_sql)

    # Batched loading: O(1) queries regardless of group/member count.
    assert len(queries) <= 15, f"expected batched queries, saw {len(queries)}"


def test_grant_and_risk_hops_not_eager_by_default(client) -> None:
    eng = db_mod.get_engine()
    queries: list[str] = []

    def count_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
        queries.append(statement)

    session = db_mod.get_session_factory()()
    try:
        event.listen(eng, "before_cursor_execute", count_sql)
        try:
            grants = session.scalars(select(Grant).limit(5)).all()
            assert grants
            assert not any("hop_states" in q.lower() for q in queries)
        finally:
            event.remove(eng, "before_cursor_execute", count_sql)

        grant_id = grants[0].id
        risk = session.scalars(select(Risk).limit(1)).first()
        risk_id = risk.id if risk else None
    finally:
        session.close()

    g_resp = client.get(f"/api/v1/grants/{grant_id}")
    assert g_resp.status_code == 200
    assert g_resp.json()["hops"]

    if risk_id is not None:
        r_resp = client.get(f"/api/v1/risks/{risk_id}")
        assert r_resp.status_code == 200
        assert r_resp.json()["hops"]


def test_chunked_stale_delete_handles_over_500_rows(isolated_session: Session) -> None:
    spec = get_spec(isolated_session)
    for idx in range(550):
        gid = f"{spec.tenant}:stale-b:workspace:auto:stale-g:u-{idx}"
        isolated_session.add(
            Grant(
                id=gid,
                tenant=spec.tenant,
                baseline_id="stale-b",
                person_id=f"u-{idx}",
                person_name=f"User {idx}",
                app="workspace",
                group_name="stale-g",
                chain="Workspace",
                result="conformant",
                expected="member",
                actual="member",
            )
        )
        isolated_session.add(
            HopState(
                grant_id=gid,
                ordinal=1,
                kind="app_state",
                name="App state",
                status="ok",
                detail="ok",
                evidence="test",
            )
        )
    isolated_session.commit()

    summary = reconcile(isolated_session, spec, DemoDataWorld(), scope="full")
    assert summary.status == "succeeded"
    remaining = isolated_session.scalars(
        select(Grant).where(Grant.baseline_id == "stale-b")
    ).all()
    assert remaining == []


def test_reconcile_concurrency_locks_skip_overlap(
    isolated_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = get_spec(isolated_session)
    assert engine_mod._reconcile_lock.acquire(blocking=False)
    try:
        skipped = reconcile(isolated_session, spec, DemoDataWorld(), scope="fast")
        assert skipped.status == "skipped"
        assert skipped.run_id == ""
    finally:
        engine_mod._reconcile_lock.release()

    monkeypatch.setattr(engine_mod, "_acquire_pg_advisory_lock", lambda _s, _k: (False, None))
    skipped_pg = reconcile(isolated_session, spec, DemoDataWorld(), scope="fast")
    assert skipped_pg.status == "skipped"


def test_sqlite_pragmas_enabled(tmp_path: Path) -> None:
    eng = db_mod._build_engine(f"sqlite:///{tmp_path / 'pragmas.db'}")
    try:
        with eng.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
            assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
            assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 5000
    finally:
        eng.dispose()


def test_migration_0002_upgrade_backfill_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_url = f"sqlite:///{tmp_path / 'mig0002.db'}"
    monkeypatch.setattr(settings, "database_url", db_url)
    cfg = db_mod.alembic_config()

    command.upgrade(cfg, "0001")

    eng = create_engine(db_url)
    try:
        now = utcnow()
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO grants (id, tenant, baseline_id, person_id, person_name, app, group_name, chain, "
                    "result, verification, expected, actual, updated_at, lifecycle) "
                    "VALUES ('g1', 'tenant-a', 'b1', 'p1', 'Alice', 'slack', 'eng', 'Slack', 'drifted', "
                    "'config_and_logs', 'in', 'out', :now, 'active')"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO risks (id, tenant, source, app, label, group_name, person_id, person_name, "
                    "baseline_id, expected, actual, first_seen, updated_at) "
                    "VALUES ('r1', 'tenant-b', 'config', 'idp', 'Config', 'g', 'p2', 'Bob', '', 'ok', 'bad', :now, :now)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO findings (id, grant_id, risk_id, hop_kind, hop_name, kind, severity, status, "
                    "age_minutes, first_seen, last_seen) "
                    "VALUES ('f1', 'g1', NULL, 'push', 'Push', 'systemic', 'high', 'open', 10, :now, :now)"
                ),
                {"now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO findings (id, grant_id, risk_id, hop_kind, hop_name, kind, severity, status, "
                    "age_minutes, first_seen, last_seen) "
                    "VALUES ('f2', NULL, 'r1', 'config', 'Config', 'directory_config', 'medium', 'open', 5, :now, :now)"
                ),
                {"now": now},
            )

        command.upgrade(cfg, "head")

        with eng.connect() as conn:
            rows = dict(conn.execute(text("SELECT id, tenant FROM findings")).all())
            assert rows == {"f1": "tenant-a", "f2": "tenant-b"}

        insp = inspect(eng)
        assert "ix_findings_tenant" in {i["name"] for i in insp.get_indexes("findings")}
        assert "ix_login_failures_tenant_key_created" in {i["name"] for i in insp.get_indexes("login_failures")}
        assert "ix_grant_history_tenant_grant_ended" in {i["name"] for i in insp.get_indexes("grant_history")}
        assert "ix_audit_events_tenant_created" in {i["name"] for i in insp.get_indexes("audit_events")}
        assert "ix_change_events_tenant_occurred" in {i["name"] for i in insp.get_indexes("change_events")}
        assert "ix_reconcile_runs_started_at" in {i["name"] for i in insp.get_indexes("reconcile_runs")}

        command.downgrade(cfg, "0001")
        insp_down = inspect(eng)
        assert "tenant" not in {c["name"] for c in insp_down.get_columns("findings")}

        command.upgrade(cfg, "head")
        assert db_mod.head_revision() == "0006"
        insp_head = inspect(eng)
        finding_cols = {c["name"] for c in insp_head.get_columns("findings")}
        assert "severity" not in finding_cols and "computed_severity" not in finding_cols
        assert "source_idp" in {c["name"] for c in insp_head.get_columns("directory_accounts")}
        tables = set(insp_head.get_table_names())
        assert "test_run_evidence" in tables
        assert "evidence_blobs" in tables
        assert "inventory_entities" in tables
        assert "observed_at" in {c["name"] for c in insp_head.get_columns("test_run_evidence")}
    finally:
        eng.dispose()
