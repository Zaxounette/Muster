"""Tests for ``muster trace`` CLI (#37)."""

from __future__ import annotations

import json

from muster.cli import main
from muster.config import settings
from muster.db import get_session_factory
from muster.scheduler import _run_once


def _seed_demo(monkeypatch) -> None:
    monkeypatch.setattr(settings, "connectors", "demo_data")
    monkeypatch.setattr(settings, "plugins", "")
    assert _run_once("full", None, get_session_factory()) is not None


def test_trace_cli_text_json_app_filter_and_exit_codes(client, monkeypatch, capsys) -> None:
    _seed_demo(monkeypatch)

    people = client.get("/api/v1/people").json()["people"]
    email_by_pid = {p["person_id"]: p["email"] for p in people if p.get("person_id") and p.get("email")}
    grants = client.get("/api/v1/grants", params={"limit": 1000}).json()["grants"]

    # Pick a person with at least one drifted grant -> exit code 1.
    drifted_grant = next(g for g in grants if g["result"] == "drifted" and g["person"]["id"] in email_by_pid)
    drifted_email = email_by_pid[drifted_grant["person"]["id"]]
    rc_fail = main(["trace", drifted_email, "--url", str(client.base_url)], client=client)
    out_fail = capsys.readouterr().out
    assert rc_fail == 1
    assert drifted_email in out_fail
    assert "[FAIL]" in out_fail
    assert "Summary:" in out_fail

    # JSON format + --app filter.
    rc_json = main(
        ["trace", drifted_email, "--app", drifted_grant["app"], "--format", "json", "--url", str(client.base_url)],
        client=client,
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc_json == 1
    assert payload["person"]["email"] == drifted_email
    assert all(g["app"] == drifted_grant["app"] for g in payload["grants"])

    # Pick a person whose grants are all conformant -> exit code 0.
    by_pid: dict[str, list[dict]] = {}
    for g in grants:
        by_pid.setdefault(g["person"]["id"], []).append(g)
    conformant_email = next(
        email_by_pid[pid]
        for pid, gs in by_pid.items()
        if pid in email_by_pid and all(g["result"] == "conformant" for g in gs)
    )
    rc_ok = main(["trace", conformant_email, "--url", str(client.base_url)], client=client)
    out_ok = capsys.readouterr().out
    assert rc_ok == 0
    assert "[OK]" in out_ok
    assert "0 failing" in out_ok

    # Unknown person -> exit code 2.
    rc_missing = main(["trace", "nobody@acme.test", "--url", str(client.base_url)], client=client)
    err_missing = capsys.readouterr().err
    assert rc_missing == 2
    assert "404" in err_missing
