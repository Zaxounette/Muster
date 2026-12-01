from __future__ import annotations


def test_health(client):
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/readyz").json()["status"] == "ready"


def test_overview_matches_evaluated_tenant(client):
    body = client.get("/api/v1/overview").json()
    assert body["tenant"] == "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"
    assert body["sla_minutes"] == 60
    # M1: access only. The 5 S1 and S2 items are risks, not access.
    assert body["grants"]["total"] == 26
    assert body["grants"]["by_result"]["conformant"] > 0
    assert body["findings"]["open"] == 20
    assert body["findings"]["by_status"]["open"] == 20
    # Four new hires behind one push and two analysts behind one rename collapse;
    # the 5 S1 and S2 items are 5 more root causes.
    assert body["findings"]["open_groups"] == 12
    # Yui's Slack plan has no SCIM: a coverage gap, not a finding.
    assert body["coverage_gaps"] == {"grants": 1, "kinds": 1}
    assert body["findings"]["by_status"]["muted"] == 0
    assert len(body["chains"]) == 4
    assert [tier["scope"] for tier in body["tiers"]] == ["fast", "medium", "full"]


def test_grants_filters_and_detail(client):
    listing = client.get("/api/v1/grants", params={"app": "workspace"}).json()
    assert listing["total"] == 14  # access only (M1): the 2 S2 Workspace checks are risks

    drifted = client.get("/api/v1/grants", params={"result": "drifted"}).json()
    assert drifted["total"] == 12  # access only (M1): the 5 S1 and S2 items are risks
    risks = client.get("/api/v1/grants", params={"kind": "risk"}).json()
    assert risks["total"] == 0  # risks are not in the grants table at all

    grant_id = listing["grants"][0]["id"]
    detail = client.get(f"/api/v1/grants/{grant_id}").json()
    assert detail["hops"]
    assert {"kind", "status", "detail", "evidence"} <= set(detail["hops"][0])


def test_grant_detail_404(client):
    assert client.get("/api/v1/grants/nope").status_code == 404


def test_failing_hops_carry_root_cause_links(client):
    maya = client.get("/api/v1/grants/7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:support-l1:workspace:auto:app-support-l1:u-maya").json()
    app_state = next(h for h in maya["hops"] if h["kind"] == "app_state")
    assert app_state["caused_by"] == "push"
    assert any(h["kind"] == "push" for h in maya["hops"])

    dan = client.get("/api/v1/grants/7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:eng-platform:gcp:group:eng-platform:u-dan").json()
    members = next(h for h in dan["hops"] if h["kind"] == "group_expansion")
    assert members["caused_by"] == "push"

    priya = client.get("/api/v1/grants/7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e:sales-emea:slack:auto:sales-emea:u-priya").json()
    assert all(h["caused_by"] is None for h in priya["hops"])


def test_findings_filters(client):
    critical = client.get("/api/v1/findings", params={"severity": "critical"}).json()
    assert critical["total"] == 5  # maya/lena/omar/kofi (mapping miss) and dan (partial push)

    slack = client.get("/api/v1/findings", params={"app": "slack"}).json()
    assert slack["total"] == 1  # priya (deleted user); yui is a plan gap, not a finding


def test_manual_reconcile_is_idempotent_over_http(client):
    before = client.get("/api/v1/overview").json()
    result = client.post("/api/v1/reconcile").json()
    after = client.get("/api/v1/overview").json()
    assert result["status"] == "succeeded"
    assert result["grants"] == before["grants"]["total"]
    assert after["grants"]["total"] == before["grants"]["total"]


def test_scoped_reconcile_limits_the_tier(client):
    fast = client.post("/api/v1/reconcile", params={"scope": "fast"}).json()
    assert fast["scope"] == "fast"
    assert 0 < fast["grants"] < 31

    full = client.post("/api/v1/reconcile").json()
    assert full["scope"] == "full"
    assert full["grants"] == 26  # access only (M1), like the overview

    assert client.post(
        "/api/v1/reconcile", params={"scope": "hourly"}
    ).status_code == 422


def test_spec_endpoint_returns_raw_declaration(client):
    body = client.get("/api/v1/spec").json()
    assert body["tenant"] == "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e"
    assert len(body["spec"]["baselines"]) == 7
