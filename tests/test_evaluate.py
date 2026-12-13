from __future__ import annotations

from conftest import ROOT

from muster.connectors import DemoDataWorld
from muster.evaluate import HopResult, _verification, evaluate
from muster.spec import load_spec

SPEC = load_spec(ROOT / "specs" / "acme.yaml")
RESULTS = evaluate(SPEC, DemoDataWorld())


def find(person_name: str, app: str, path: str = "auto"):
    return next(
        r for r in RESULTS
        if r.person_name == person_name and r.app == app and (
            path == "auto" or f":{path}:" in r.id
        )
    )


def test_every_grant_is_evaluated():
    assert len(RESULTS) == 26
    assert all(len(r.hops) >= 4 for r in RESULTS)


def test_a_person_can_hold_two_baselines_on_the_same_app():
    """Overlapping baselines each produce their own grant and verdict."""
    dan_workspace = [
        r for r in RESULTS if r.person_name == "Geordi La Forge" and r.app == "workspace"
    ]
    by_baseline = {r.id.split(":")[1]: r for r in dan_workspace}
    assert set(by_baseline) == {"eng-platform", "emea-oncall"}
    assert by_baseline["eng-platform"].result == "conformant"
    assert by_baseline["emea-oncall"].result == "drifted"
    assert by_baseline["emea-oncall"].region == "config"
    assert by_baseline["emea-oncall"].phase == "stuck"
    assert by_baseline["emea-oncall"].verification == "verified_at_app"


def test_systemic_push_miss_is_stuck_and_critical():
    maya = find("Nyota Uhura", "workspace")
    assert maya.result == "drifted"
    assert maya.phase == "stuck"
    assert maya.region == "systemic"
    assert maya.verification == "verified_at_app"
    assert maya.age_minutes == 134


def test_recent_gap_is_transient():
    ana = find("Hikaru Sulu", "workspace")
    assert ana.result == "drifted"
    assert ana.phase == "transient"
    assert ana.region is None


def test_conformant_grant_has_no_phase():
    sam = find("Jean-Luc Picard", "workspace")
    assert sam.result == "conformant"
    assert sam.phase is None
    assert sam.verification == "verified_at_app"


def test_plan_gated_grant_is_unverifiable_not_conformant():
    yui = find("Seven of Nine", "slack")
    assert yui.result == "unverifiable"
    assert yui.verification == "unverifiable"


def test_expanded_membership_proves_effective_access():
    hana = find("B'Elanna Torres", "gcp", "group")
    assert hana.result == "conformant"
    assert hana.verification == "verified_at_app"
    assert any(h.kind == "group_expansion" for h in hana.hops)

    dan = find("Geordi La Forge", "gcp", "group")
    assert dan.result == "drifted"
    assert dan.verification == "verified_at_app"
    expansion = next(h for h in dan.hops if h.kind == "group_expansion")
    assert expansion.status == "drift"


def test_in_flight_binding_is_not_app_verified():
    leo = find("Montgomery Scott", "gcp", "group")
    assert leo.result == "drifted"
    assert leo.phase == "transient"
    assert leo.verification == "config_and_logs"


def test_renamed_group_is_config_drift():
    tom = find("Jadzia Dax", "gcp", "federation")
    assert tom.result == "drifted"
    assert tom.region == "config"
    assert tom.phase == "stuck"
    assert tom.verification == "config_and_logs"


def test_manual_edit_is_out_of_band():
    raf = find("Miles O'Brien", "workspace")
    assert raf.result == "drifted"
    assert raf.region == "out-of-band"


def test_federation_without_sts_logs_is_still_conformant_but_caveated():
    hana = find("B'Elanna Torres", "gcp", "federation")
    assert hana.result == "conformant"
    assert hana.verification == "config_and_logs"
    assert any(h.kind == "evidence" and h.status == "unk" for h in hana.hops)


def test_seat_level_evidence_is_not_reported_as_app_verified():
    hops = [HopResult("app_presence", "Workspace presence", "ok", "", "users.list read")]
    assert _verification("conformant", hops) == "app_presence"


def test_scim_membership_counts_as_app_verified():
    hops = [
        HopResult("app_presence", "Workspace presence", "ok", "", "users.list read"),
        HopResult("scim", "SCIM group", "ok", "", "SCIM read"),
    ]
    assert _verification("conformant", hops) == "verified_at_app"


def test_usergroup_membership_counts_as_app_verified():
    hops = [
        HopResult("app_presence", "Workspace presence", "ok", "", "users.list read"),
        HopResult("usergroup", "Slack user group", "ok", "", "usergroups.list read"),
    ]
    assert _verification("conformant", hops) == "verified_at_app"
