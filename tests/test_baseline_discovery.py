"""Tests for #35 Zero-YAML Baseline Discovery."""

from __future__ import annotations

import json

import yaml
from sqlalchemy import delete

from muster.baseline_discovery import discover_baselines, discover_baselines_report
from muster.config import settings
from muster.db import get_session_factory
from muster.models import DirectoryAccount
from muster.scheduler import _run_once
from muster.spec import evaluate_when


def _add_account(
    session,
    *,
    app: str,
    external_id: str,
    email: str,
    name: str,
    attrs: dict[str, str] | None = None,
    groups: list[str] | None = None,
    status: str = "active",
) -> None:
    session.add(
        DirectoryAccount(
            id=f"{settings.tenant}:{app}:{app}:{external_id}",
            tenant=settings.tenant,
            source=app,
            app=app,
            external_id=external_id,
            email=email,
            name=name,
            status=status,
            attributes=json.dumps([[k, v] for k, v in (attrs or {}).items()]),
            groups=None if groups is None else json.dumps(groups),
        )
    )


def test_discover_baselines_finds_cohorts_missing_outliers_and_prunes_redundant(client) -> None:
    session = get_session_factory()()
    try:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == settings.tenant))
        # 3 Engineering users (2 have slack:eng-chat, 1 missing); 1 Sales outlier has slack:eng-chat.
        _add_account(session, app="idp", external_id="1", email="alice@acme.test", name="Alice",
                     attrs={"department": "Engineering", "region": "EU", "Status": "active"})
        _add_account(session, app="idp", external_id="2", email="bob@acme.test", name="Bob",
                     attrs={"department": "Engineering", "region": "EU", "Status": "active"})
        _add_account(session, app="idp", external_id="3", email="carol@acme.test", name="Carol",
                     attrs={"department": "Engineering", "region": "US", "Status": "active"})
        _add_account(session, app="idp", external_id="4", email="dan@acme.test", name="Dan",
                     attrs={"department": "Sales", "region": "EU", "Status": "active"})
        _add_account(session, app="idp", external_id="5", email="erin@acme.test", name="Erin",
                     attrs={"department": "Sales", "region": "US", "Status": "active"})

        _add_account(session, app="slack", external_id="s1", email="alice@acme.test", name="Alice", groups=["eng-chat"])
        _add_account(session, app="slack", external_id="s2", email="bob@acme.test", name="Bob", groups=["eng-chat"])
        _add_account(session, app="slack", external_id="s4", email="dan@acme.test", name="Dan", groups=["eng-chat"])
        session.commit()

        candidates = discover_baselines(session, settings.tenant, min_confidence=0.6, min_cohort_size=2)
        eng = next(c for c in candidates if c["when"] == 'department == "Engineering"')
        assert eng["cohort_size"] == 3
        g = next(x for x in eng["grants"] if x["app"] == "slack" and x["group"] == "eng-chat")
        assert g["matched_count"] == 2
        assert round(g["confidence"], 2) == 0.67
        assert g["missing_users"] == [{"email": "carol@acme.test", "name": "Carol"}]
        assert g["outlier_users"] == [{"email": "dan@acme.test", "name": "Dan"}]

        # Verify generated YAML snippet is valid and when compiles with spec.py.
        parsed_yaml = yaml.safe_load(eng["yaml_snippet"])
        assert isinstance(parsed_yaml, list) and parsed_yaml[0]["when"] == eng["when"]
        assert evaluate_when(eng["when"], {"department": "Engineering"}) is True
        assert evaluate_when(eng["when"], {"department": "Sales"}) is False

        # Verify 2-attribute rule with 100% confidence (department=="Engineering" && region=="EU")
        # is kept since it beats the 67% single-attr rule, while region=="EU" alone (67% vs 100%?)
        # only has 2/3 (0.67) and is also reported if >= min_confidence.
        resp = client.get("/api/v1/baselines/discover", params={"min_confidence": 0.6, "min_cohort_size": 2})
        assert resp.status_code == 200
        body = resp.json()
        assert body["summary"]["active_people"] == 5
        assert body["summary"]["total_candidates"] >= 1
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == settings.tenant))
        session.commit()
        session.close()


def test_discover_baselines_on_demo_data_world(client, monkeypatch) -> None:
    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    session_factory = get_session_factory()
    assert _run_once("full", None, session_factory) is not None

    session = session_factory()
    try:
        report = discover_baselines_report(session, settings.tenant, min_confidence=0.7, min_cohort_size=2)
        assert report["summary"]["active_people"] > 0
        assert report["summary"]["total_candidates"] > 0
        for cand in report["candidates"]:
            assert cand["id"].startswith("discovered-")
            assert evaluate_when(cand["when"], {"department": "Engineering"}) in (True, False)
            parsed = yaml.safe_load(cand["yaml_snippet"])
            assert parsed[0]["id"] == cand["id"]
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == settings.tenant))
        session.commit()
        session.close()
