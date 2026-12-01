"""M2: issues are Breaks (access; an SLA runs) or Risks (configuration and accounts)."""

from __future__ import annotations


def test_two_tabs_with_their_own_counts(client):
    every = client.get("/api/v1/finding-groups", params={"issues": "all"}).json()
    breaks = client.get("/api/v1/finding-groups", params={"issues": "breaks"}).json()
    risks = client.get("/api/v1/finding-groups", params={"issues": "risks"}).json()
    assert breaks["groups"] and risks["groups"]
    assert all(g["issue"] == "break" for g in breaks["groups"])
    assert all(g["issue"] == "risk" for g in risks["groups"])
    assert breaks["total"] + risks["total"] == every["total"]
    # Each response gives both tab counts, the same in every call.
    assert every["issues"] == breaks["issues"] == risks["issues"] == {
        "breaks": breaks["total"], "risks": risks["total"]}
    # Risks have no SLA, so they are never past it.
    assert all(g["phase"] == "no_sla" for g in risks["groups"])
    # A break is about an access, a risk about a risk.
    assert all(m["grant_id"] for g in breaks["groups"] for m in g["members"])
    assert all(m["risk_id"] for g in risks["groups"] for m in g["members"])
    # The flat list follows the tab.
    rows = client.get("/api/v1/findings", params={"issues": "risks"}).json()["findings"]
    assert rows and all(r["risk_id"] for r in rows)


def test_one_number_for_breaks_past_the_sla(client):
    overview = client.get("/api/v1/overview").json()
    stuck = overview["needs_action"]["stuck"]
    breaks = client.get("/api/v1/finding-groups", params={"issues": "breaks"}).json()["groups"]
    assert stuck == sum(g["phase"] == "stuck" for g in breaks) > 0
    assert overview["needs_action"]["breaks_open"] == len(breaks)
    assert overview["needs_action"]["risks_open"] == client.get(
        "/api/v1/finding-groups", params={"issues": "risks"}).json()["total"]
