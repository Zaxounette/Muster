"""Unit tests for ungoverned_group_membership (Test ID 095) and default_enabled support."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

from sqlalchemy import delete

from muster import finding_types
from muster.models import CheckSetting
from muster.test_ids import BUILTIN_TYPE_IDS


def test_ungoverned_group_membership_flags_per_tool_and_is_on_by_default(client) -> None:
    assert BUILTIN_TYPE_IDS["ungoverned_group_membership"] == 95
    ftype = finding_types.get("ungoverned_group_membership")
    assert ftype is not None
    assert ftype.default_enabled is True
    assert any("baseline" in step.lower() for step in ftype.fix)
    assert any("dismiss" in step.lower() for step in ftype.fix)

    client.post("/api/v1/reconcile")
    items = client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
    ug_rows = [it for it in items if it["type_id"] == "ungoverned_group_membership"]
    assert ug_rows, "expected ungoverned_group_membership tests in demo dataset"
    # At most 1 test per owning tool (e.g. Slack)
    apps = [it["app"] for it in ug_rows]
    assert len(apps) == len(set(apps)), f"duplicate per-tool tests: {apps}"
    # Slack demo users belong to @all-staff (not in any baseline) -> failing test 095 on Slack
    slack_test = next((it for it in ug_rows if it["app"] == "slack"), None)
    assert slack_test is not None
    assert slack_test["display_id"] == "095"
    assert slack_test["status"] == "failing"
    assert slack_test["affected_count"] > 0


def test_default_enabled_false_architecture_turns_check_off_unless_explicitly_enabled(client) -> None:
    """Verify flipping default_enabled=False in .rego metadata disables a check by default."""
    orig_catalog = finding_types.catalog()
    patched_catalog = dict(orig_catalog)
    patched_catalog["ungoverned_group_membership"] = replace(
        orig_catalog["ungoverned_group_membership"],
        default_enabled=False,
    )

    from muster.db import get_session_factory

    with patch.object(finding_types, "catalog", return_value=patched_catalog):
        # Clean any explicit CheckSetting first so default_enabled=False governs.
        with get_session_factory()() as db:
            db.execute(delete(CheckSetting).where(CheckSetting.type_id == "ungoverned_group_membership"))
            db.commit()
        assert "ungoverned_group_membership" in finding_types.disabled_checks()

        # Turning it ON explicitly via API overrides default_enabled=False
        resp_on = client.put(
            "/api/v1/finding-types/ungoverned_group_membership/enabled",
            json={"enabled": True},
        )
        assert resp_on.status_code == 200
        assert "ungoverned_group_membership" not in finding_types.disabled_checks()

        # Turning it OFF again disables it
        resp_off = client.put(
            "/api/v1/finding-types/ungoverned_group_membership/enabled",
            json={"enabled": False},
        )
        assert resp_off.status_code == 200
        assert "ungoverned_group_membership" in finding_types.disabled_checks()

    # Restore ON state for subsequent tests in the shared session
    client.put("/api/v1/finding-types/ungoverned_group_membership/enabled", json={"enabled": True})
