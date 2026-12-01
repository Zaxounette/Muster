from __future__ import annotations


def _first_open_finding(client) -> str:
    listing = client.get("/api/v1/findings").json()
    assert listing["total"] > 0
    return listing["findings"][0]["id"]


def test_first_open_finding_carries_a_grant_summary(client):
    listing = client.get("/api/v1/findings").json()
    finding = listing["findings"][0]
    grant = finding["grant"]
    assert grant["id"] == finding["grant_id"]
    assert grant["person"]["name"]
    assert grant["chain"]
    assert {"app", "group", "result"} <= set(grant)


def test_acknowledge_mute_assign_and_reopen(client):
    finding_id = _first_open_finding(client)

    acked = client.post(
        f"/api/v1/findings/{finding_id}/acknowledge",
        json={"assignee": "kim", "note": "known vendor gap"},
    ).json()
    assert acked["status"] == "acknowledged"
    assert acked["assignee"] == "kim"
    assert acked["note"] == "known vendor gap"
    assert acked["grant"]["id"] == acked["grant_id"]

    muted = client.post(
        f"/api/v1/findings/{finding_id}/mute", json={"minutes": 60}
    ).json()
    assert muted["status"] == "muted"
    assert muted["muted_until"] is not None

    assigned = client.post(
        f"/api/v1/findings/{finding_id}/assign", json={"assignee": "ana"}
    ).json()
    assert assigned["assignee"] == "ana"

    # Muted findings leave the default open view but remain queryable.
    assert client.get("/api/v1/findings", params={"status": "muted"}).json()["total"] >= 1
    assert finding_id not in {
        f["id"] for f in client.get("/api/v1/findings").json()["findings"]
    }

    reopened = client.post(f"/api/v1/findings/{finding_id}/reopen").json()
    assert reopened["status"] == "open"
    assert reopened["muted_until"] is None


def test_finding_actions_404_for_unknown_or_foreign_ids(client):
    assert client.post("/api/v1/findings/nope/acknowledge", json={}).status_code == 404
    assert client.post("/api/v1/findings/nope/mute", json={"minutes": 5}).status_code == 404
    assert client.post("/api/v1/findings/nope/assign", json={"assignee": "x"}).status_code == 404
    assert client.post("/api/v1/findings/nope/reopen").status_code == 404


def test_mute_validation_rejects_absurd_durations(client):
    finding_id = _first_open_finding(client)
    assert client.post(
        f"/api/v1/findings/{finding_id}/mute", json={"minutes": 0}
    ).status_code == 422
    assert client.post(
        f"/api/v1/findings/{finding_id}/mute", json={"minutes": 60 * 24 * 60}
    ).status_code == 422
