"""B2: baseline unit tests (personas with the expected access)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from muster.spec import SpecError, load_spec
from muster.spec_test import main, parse_personas, run

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "acme.yaml"


def _one(**persona):
    return run(load_spec(SPEC), parse_personas({"personas": [{"name": "p", **persona}]}))[0]


def test_the_example_personas_pass():
    assert main([str(SPEC), str(ROOT / "specs" / "acme.tests.yaml")]) == 0


def test_missing_and_forbidden_access_fail():
    sales = {"department": "Sales", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"}
    result = _one(attributes=sales, gets=["Slack/Sales-EMEA", "gcp/eng-platform"], never=["workspace/emea-oncall"])
    assert result.problems == ["does not get gcp/eng-platform",
                               "gets workspace/emea-oncall, which it must never get"]


def test_only_and_baselines():
    sales = {"department": "Sales", "jobLevel": "L2", "region": "EMEA", "workerType": "Employee"}
    result = _one(attributes=sales, gets=["slack/sales-emea"], only=True, baselines=["sales-emea"])
    assert result.problems == ["gets more than the list: workspace/emea-oncall",
                               "matches sales-emea, emea-oncall, not sales-emea"]
    assert _one(attributes=sales, baselines=["nope"]).problems == ["no baseline with id nope"]


def test_a_grant_that_no_baseline_gives_is_a_typo():
    result = _one(attributes={"department": "Sales", "jobLevel": "L2", "region": "AMER", "workerType": "Employee"},
                  never=["slack/sales-emae"])
    assert result.problems == ["no baseline in the spec gives slack/sales-emae"]


def test_an_attribute_the_persona_does_not_set_fails_it():
    result = _one(attributes={"department": "Sales"})
    assert result.problems and all("set it in the persona's attributes" in p for p in result.problems)
    assert any("jobLevel" in p for p in result.problems)


@pytest.mark.parametrize("data, message", [
    ({}, "'personas' list"),
    ({"personas": [], "extra": 1}, "unknown keys: extra"),
    ({"personas": [{"name": "x", "attributes": {}, "get": []}]}, "unknown keys: get"),
    ({"personas": [{"attributes": {}}]}, "name is required"),
    ({"personas": [{"name": "x", "attributes": {}, "gets": ["slack"]}]}, "is not app/group"),
    ({"personas": [{"name": "x", "attributes": {}, "only": "yes"}]}, "true or false"),
])
def test_bad_files_are_errors(data, message):
    with pytest.raises(SpecError, match=message):
        parse_personas(data)


def test_exit_codes_and_json(tmp_path, capsys):
    failing = tmp_path / "t.yaml"
    failing.write_text("personas:\n  - name: x\n    attributes: {department: Sales, jobLevel: L2, region: AMER, workerType: Employee}\n"
                       "    gets: [slack/sales-emea]\n", encoding="utf-8")
    assert main([str(SPEC), str(failing), "--format", "json"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is False and report["personas"][0]["problems"] == ["does not get slack/sales-emea"]
    bad = tmp_path / "bad.yaml"
    bad.write_text("personas: 3\n", encoding="utf-8")
    assert main([str(SPEC), str(bad)]) == 1
