"""M6: the core's own checks say so; checks nothing installed can report are hidden."""

from __future__ import annotations

from muster.finding_types import CORE_USES


def test_core_checks_and_hidden_ones(client):
    shown = client.get("/api/v1/finding-types").json()
    every = client.get("/api/v1/finding-types", params={"all": "true"}).json()
    assert all(t["used_by"] for t in shown["types"])
    assert shown["hidden"] == len(every["types"]) - len(shown["types"]) == sum(
        1 for t in every["types"] if not t["used_by"])
    assert every["hidden"] == 0
    by_id = {t["id"]: t for t in every["types"]}
    for core in CORE_USES:
        assert by_id[core]["used_by"], core  # never "Nothing installed reports it"
    # A hidden check still opens by its URL.
    hidden = [t["id"] for t in every["types"] if not t["used_by"]]
    for type_id in hidden:
        assert client.get(f"/api/v1/finding-types/{type_id}").status_code == 200
