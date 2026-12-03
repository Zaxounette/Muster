"""Triage phase on root causes, findings and grants (design critique, Now 3)."""

from __future__ import annotations

from muster.models import PHASE_RANK


def test_root_causes_carry_phase_and_sla_and_sort_by_phase(client):
    client.post("/api/v1/reconcile")
    groups = client.get("/api/v1/finding-groups").json()["groups"]
    assert groups, "the synthetic tenant has open root causes"
    phases = [g["phase"] for g in groups]
    assert set(phases) <= set(PHASE_RANK)
    assert phases == sorted(phases, key=PHASE_RANK.get)  # worst phase first
    for g in groups:
        if g["phase"] == "no_sla":
            assert g["sla_minutes"] is None
        else:
            assert g["sla_minutes"] and g["sla_minutes"] > 0


def test_findings_and_grants_carry_the_phase(client):
    client.post("/api/v1/reconcile")
    findings = client.get("/api/v1/findings").json()["findings"]
    assert findings and all(f["phase"] in PHASE_RANK for f in findings)

    problems = client.get("/api/v1/grants", params={"result": "problems", "limit": 500}).json()["grants"]
    assert problems and all(g["result"] != "conformant" for g in problems)
    ranks = [PHASE_RANK[g["triage"]] for g in problems]
    assert ranks == sorted(ranks)  # stuck first
    everything = client.get("/api/v1/grants", params={"limit": 500}).json()["grants"]
    assert everything[0]["result"] != "conformant"  # problems come first even without a filter


def test_overview_leads_with_what_needs_action(client):
    """Overview as triage (design critique, Next 6): stuck root causes first."""
    client.post("/api/v1/reconcile")
    body = client.get("/api/v1/overview").json()
    na = body["needs_action"]
    groups = [g for g in client.get("/api/v1/finding-groups").json()["groups"] if g["status"] == "open"]
    stuck = [g for g in groups if g["phase"] == "stuck"]
    assert na["stuck"] == len(stuck)
    assert na["transient"] == sum(g["phase"] == "transient" for g in groups)
    assert na["critical"] == sum(g["severity"] == "critical" for g in stuck)
    assert na["people"] == len({m["person"]["id"] for g in stuck for m in g["members"]})
    assert len(na["top"]) == min(5, len(stuck))
    assert {t["id"] for t in na["top"]} <= {g["id"] for g in stuck}
    severities = [t["severity"] for t in na["top"]]
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    assert severities == sorted(severities, key=rank.get)  # worst first
    for t in na["top"]:
        assert "members" not in t  # a summary, not the whole root cause

    # One header line for the cadence; the next pass only with a scheduler.
    cadence = body["cadence"]
    assert set(cadence) == {"last_full_at", "next_pass_at", "scheduler_enabled"}
    if not cadence["scheduler_enabled"]:
        assert cadence["next_pass_at"] is None


def test_leavers_line_only_on_baseline_and_counts_do_not_mix(client):
    client.post("/api/v1/reconcile")
    baseline = client.get("/api/v1/overview").json()
    leavers = client.get("/api/v1/overview", params={"product": "leavers"}).json()
    assert leavers["leavers"] is None
    line = baseline["leavers"]
    assert line["open"] == leavers["needs_action"]["stuck"] + leavers["needs_action"]["transient"]
    assert line["stuck"] == leavers["needs_action"]["stuck"]
    # Baseline Watch counts do not include leaver root causes.
    leaver_ids = {g["id"] for g in client.get("/api/v1/finding-groups", params={"product": "leavers"}).json()["groups"]}
    assert not leaver_ids & {t["id"] for t in baseline["needs_action"]["top"]}


def test_grant_detail_says_what_is_wrong_and_where(client):
    """Grant drawer (design critique, Next 7): one sentence, the SLA, the finding."""
    client.post("/api/v1/reconcile")
    grants = client.get("/api/v1/grants", params={"limit": 500}).json()["grants"]
    drifted = next(g for g in grants if g["result"] == "drifted" and g["lifecycle"] != "leaver")
    conformant = next(g for g in grants if g["result"] == "conformant" and g["lifecycle"] != "leaver")

    d = client.get(f"/api/v1/grants/{drifted['id']}").json()
    assert d["summary"].startswith(f"The access to {d['group']} ")
    assert "Root cause: " in d["summary"]
    if d["triage"] == "stuck":
        assert "did not arrive inside the SLA" in d["summary"]
    elif d["triage"] == "transient":
        assert "did not arrive yet" in d["summary"]
    if d["triage"] != "no_sla":
        assert d["sla_minutes"] and d["sla_minutes"] > 0
    assert d["finding"] is not None
    assert d["finding"]["status"] in {"open", "acknowledged", "muted", "accepted"}
    # The finding's root cause is a real root cause URL target.
    group = client.get(f"/api/v1/finding-groups/{d['finding']['group_id']}")
    assert group.status_code == 200

    c = client.get(f"/api/v1/grants/{conformant['id']}").json()
    assert c["summary"] == "The access arrived as the baseline says."
    assert c["finding"] is None


def test_upstream_root_cause_names_both_steps():
    from types import SimpleNamespace as NS

    from muster.api import grant_summary

    hops = [
        NS(ordinal=1, kind="idp_group", name="IdP group", status="ok", gap=None, caused_by=None),
        NS(ordinal=2, kind="push", name="Push channel", status="drift", gap=None, caused_by=None),
        NS(ordinal=3, kind="app_state", name="App state", status="drift", gap=None, caused_by="push"),
    ]
    grant = NS(hops=hops, result="drifted", lifecycle="active", group_name="eng", phase="stuck",
               updated_at=None, phase_started_at=None)
    from unittest.mock import patch

    with patch("muster.api.phase_of", return_value="stuck"):
        text = grant_summary(grant)
    assert text == "The access to eng did not arrive inside the SLA. Root cause: Push channel."
    hops[1].status = "ok"
    with patch("muster.api.phase_of", return_value="transient"):
        text = grant_summary(grant)
    assert text == ("The access to eng did not arrive yet. Root cause: Push channel. "
                    "It stops this step: App state.")


def test_drawer_names_the_same_root_cause_as_the_root_cause_list(client):
    client.post("/api/v1/reconcile")
    groups = client.get("/api/v1/finding-groups").json()["groups"]
    for group in groups[:8]:
        member = group["members"][0]
        if not member["grant_id"]:
            continue
        detail = client.get(f"/api/v1/grants/{member['grant_id']}").json()
        if detail["result"] != "drifted" or not detail["finding"]:
            continue
        root_name = next((h["name"] for h in detail["hops"] if h["kind"] == group["root"]["kind"]), None)
        if root_name:
            assert f"Root cause: {root_name}." in detail["summary"], (group["id"], detail["summary"])


def test_root_cause_page_has_summary_fix_and_related(client):
    """Root cause page (design critique, Next 10)."""
    client.post("/api/v1/reconcile")
    groups = client.get("/api/v1/finding-groups").json()["groups"]
    push = next(g for g in groups if g["root"]["kind"] == "push")
    d = client.get(f"/api/v1/finding-groups/{push['id']}").json()
    assert "push this group" in d["summary"].lower()
    assert d["remedy"]["plugin"] == "demo_data"
    assert d["remedy"]["steps"][-1].startswith("Select Retest now")
    assert any("Push Now" in step for step in d["remedy"]["steps"])
    assert d["remedy"]["console_url"].startswith("https://")
    assert all(m["person"].get("email") for m in d["members"])
    for other in d["related"]:
        assert other["id"] != d["id"]
    # The list stays light: no remedy in the list.
    assert "remedy" not in push


def test_remedy_comes_from_plugins_and_links_are_https_only(client, monkeypatch):
    from muster import groups as groups_mod
    from muster.connectors import plugin as plugin_mod
    from muster.connectors.okta import admin_url
    from muster.connectors.plugin import Remedy

    assert admin_url("https://acme.okta.com") == "https://acme-admin.okta.com"
    assert admin_url("https://acme.oktapreview.com/") == "https://acme-admin.oktapreview.com"
    assert admin_url("https://login.example.com") is None  # custom domain: no link

    client.post("/api/v1/reconcile")
    gid = client.get("/api/v1/finding-groups").json()["groups"][0]["id"]
    real = plugin_mod.discover_plugins

    def patched(bad):
        def discover():
            specs = real()
            from dataclasses import replace
            specs["demo_data"] = replace(specs["demo_data"], remedy=lambda ctx: bad)
            return specs
        return discover

    monkeypatch.setattr(plugin_mod, "discover_plugins", patched(Remedy(steps=("x",), console_url="javascript:alert(1)", console_label="y")))
    d = client.get(f"/api/v1/finding-groups/{gid}").json()
    assert d["remedy"]["console_url"] is None and d["remedy"]["console_label"] is None

    def boom(ctx):
        raise RuntimeError("plugin bug")
    monkeypatch.setattr(plugin_mod, "discover_plugins", lambda: {**real(), "demo_data": __import__("dataclasses").replace(real()["demo_data"], remedy=boom)})
    assert client.get(f"/api/v1/finding-groups/{gid}").status_code == 200
    assert groups_mod.LAST_STEP


def test_list_counts_ignore_their_own_filters(client):
    """Filter counts (design critique, Next 11): before severity and app."""
    client.post("/api/v1/reconcile")
    for path, key in (("/api/v1/finding-groups", "groups"), ("/api/v1/findings", "findings")):
        everything = client.get(path).json()
        assert sum(everything["counts"]["severity"].values()) == len(everything[key])
        assert sum(everything["counts"]["app"].values()) == len(everything[key])
        sev = next(iter(everything["counts"]["severity"]))
        narrowed = client.get(path, params={"severity": sev}).json()
        assert narrowed["counts"] == everything["counts"]
        assert len(narrowed[key]) == everything["counts"]["severity"][sev]
