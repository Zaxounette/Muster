"""Structured baselines editor (design critique, Later 12)."""

from __future__ import annotations

import yaml

from muster.spec_api import conditions_of


def test_conditions_fit_only_a_plain_and_of_text_comparisons():
    assert conditions_of('department == "Support" and jobLevel == "L1"') == [
        {"attribute": "department", "op": "is", "value": "Support"},
        {"attribute": "jobLevel", "op": "is", "value": "L1"},
    ]
    assert conditions_of('region in ["EMEA", "APAC"] and team != "x"') == [
        {"attribute": "region", "op": "is_one_of", "value": ["EMEA", "APAC"]},
        {"attribute": "team", "op": "is_not", "value": "x"},
    ]
    # Anything else stays YAML: or, not, numbers, chains, broken text.
    for when in ('a == "x" or b == "y"', 'not a == "x"', "level == 3", '"a" < b < "c"', "a ==="):
        assert conditions_of(when) is None


def test_list_has_conditions_people_and_open_findings(client):
    client.post("/api/v1/reconcile")
    rows = {b["id"]: b for b in client.get("/api/v1/baselines").json()["baselines"]}
    support = rows["support-l1"]
    assert support["conditions"][0] == {"attribute": "department", "op": "is", "value": "Support"}
    assert support["people"] > 0
    assert isinstance(support["open_findings"], int)
    # Table user counts must match live baseline match counts (excluding movers/removed grants).
    for row in rows.values():
        matched = client.post("/api/v1/baselines/match", json={"when": row["when"]}).json()
        assert matched["valid"]
        assert row["people"] == matched["count"], f"mismatch for {row['id']}: {row['people']} != {matched['count']}"


def test_match_counts_people_and_suggests_values(client):
    m = client.post("/api/v1/baselines/match", json={"when": 'department == "Support" and jobLevel == "L1"'}).json()
    assert m["valid"] and m["count"] == len(m["people"]) > 0
    assert "Support" in m["attributes"]["department"]
    # A person without the attribute simply does not match.
    none = client.post("/api/v1/baselines/match", json={"when": 'noSuchAttribute == "x"'}).json()
    assert none["valid"] and none["count"] == 0
    broken = client.post("/api/v1/baselines/match", json={"when": "department ==="}).json()
    assert broken["valid"] is False and broken["error"]
    # Empty: only the suggestions.
    empty = client.post("/api/v1/baselines/match", json={"when": ""}).json()
    assert empty["count"] is None and empty["attributes"]


def test_draft_changes_one_baseline_and_publishes_nothing(client):
    before = client.get("/api/v1/spec").json()["version"]
    body = {"when": 'department == "Support"', "grant": [{"app": "workspace", "group": "app-support-l1",
                                                           "role": "member", "binding": ""}],
            "previous_id": "support-l1"}
    draft = yaml.safe_load(client.post("/api/v1/baselines/support-l1/draft", json=body).json()["yaml"])
    support = next(b for b in draft["baselines"] if b["id"] == "support-l1")
    assert support["when"] == 'department == "Support"'
    assert support["grant"] == [{"app": "workspace", "group": "app-support-l1", "role": "member"}]  # empty fields go
    assert client.get("/api/v1/spec").json()["version"] == before  # nothing published

    # A rename keeps the place; a new name that exists is refused.
    renamed = yaml.safe_load(client.post("/api/v1/baselines/support-tier1/draft", json=body).json()["yaml"])
    assert [b["id"] for b in renamed["baselines"]].count("support-tier1") == 1
    assert "support-l1" not in [b["id"] for b in renamed["baselines"]]
    clash = client.post("/api/v1/baselines/finance/draft", json=body)
    assert clash.status_code == 422

    # Remove, and the checks on a new baseline.
    removed = yaml.safe_load(client.post("/api/v1/baselines/finance/draft",
                                         json={"remove": True, "previous_id": "finance"}).json()["yaml"])
    assert "finance" not in [b["id"] for b in removed["baselines"]]
    assert client.post("/api/v1/baselines/new-one/draft", json={"when": "", "grant": []}).status_code == 422
    assert client.post("/api/v1/baselines/Bad Name/draft", json=body).status_code == 422
    bad_when = client.post("/api/v1/baselines/new-one/draft", json={**body, "previous_id": None, "when": "a ==="})
    assert bad_when.status_code == 422


def test_preview_one_baseline_says_who_gains_and_loses_and_publishes_nothing(client):
    """The Terraform provider asks this while it plans (v0.49.0)."""
    before = client.get("/api/v1/spec/versions").json()
    current = client.get("/api/v1/baselines/support-l1").json()

    narrowed = client.post("/api/v1/baselines/support-l1/preview", json={
        "when": 'department == "Support" and jobLevel == "L2"', "grant": current["grant"]}).json()
    assert narrowed["summary"]["losses"] > 0 and narrowed["summary"]["gains"] == 0
    assert narrowed["losses"][0]["person"]["email"]
    assert narrowed["publish"]["needs_reason"] is True and narrowed["publish"]["blocked"] == []

    same = client.post("/api/v1/baselines/support-l1/preview", json={
        "when": current["when"], "grant": current["grant"]}).json()
    assert same["summary"]["changed"] is False and same["publish"]["needs_reason"] is False

    added = client.post("/api/v1/baselines/support-l1/preview", json={
        "when": current["when"], "grant": current["grant"] + [{"app": "slack", "group": "support-chat"}]}).json()
    assert added["summary"]["gains"] > 0 and added["summary"]["losses"] == 0

    removed = client.post("/api/v1/baselines/support-l1/preview", json={"remove": True}).json()
    assert removed["summary"]["losses"] > 0 and removed["publish"]["needs_reason"] is True

    # An app that no connector covers cannot publish: the preview says so.
    blocked = client.post("/api/v1/baselines/new-one/preview", json={
        "when": 'department == "Support"', "grant": [{"app": "nosuchapp", "group": "x"}]}).json()
    assert blocked["publish"]["blocked"]

    assert client.post("/api/v1/baselines/x/preview", json={"remove": True}).status_code == 404
    assert client.post("/api/v1/baselines/support-l1/preview",
                       json={"when": "x == 1", "grant": [], "previous_id": "a"}).status_code == 422
    # Nothing was published.
    assert client.get("/api/v1/spec/versions").json() == before
