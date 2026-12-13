from __future__ import annotations

import json
from pathlib import Path

import pytest

from muster.connectors import DemoDataWorld
from muster.spec_preview import main as cli
from muster.specdiff import DiffContext, diff_specs, parse_yaml, to_markdown

ROOT = Path(__file__).resolve().parents[1]
SPEC = (ROOT / "specs" / "acme.yaml").read_text(encoding="utf-8")
PEOPLE = DemoDataWorld().people()


def diff(proposed: str, context: DiffContext | None = None) -> dict:
    return diff_specs(parse_yaml(SPEC), parse_yaml(proposed), PEOPLE, context)


def codes(result: dict) -> set[str]:
    return {r["code"] for r in result["risks"]}


def test_identical_spec_changes_nothing():
    result = diff(SPEC)
    assert result["summary"]["changed"] is False
    assert result["gains"] == result["losses"] == result["moved"] == []
    assert "does not change" in to_markdown(result)


def test_narrower_rule_reports_losses_as_a_high_risk():
    proposed = SPEC.replace('department == "Support" && jobLevel == "L1"',
                            'department == "Support" && jobLevel == "L2"')
    result = diff(proposed)
    assert result["summary"]["losses"] == 5 and result["summary"]["people_losing"] == 5
    assert {row["person"]["name"] for row in result["losses"]} >= {"Nyota Uhura", "Hikaru Sulu"}
    removal = next(r for r in result["risks"] if r["code"] == "removal")
    assert removal["level"] == "high" and "5 people lose" in removal["message"]
    support = next(b for b in result["baselines"] if b["id"] == "support-l1")
    assert support["change"] == "modified" and support["matched"] == {"from": 5, "to": 0}


def test_renamed_baseline_is_a_move_not_a_loss():
    result = diff(SPEC.replace("id: support-l1", "id: support-team"))
    assert result["summary"]["gains"] == 0 and result["summary"]["losses"] == 0
    assert result["summary"]["moved"] == 5
    assert result["moved"][0]["from_baselines"] == ["support-l1"]
    assert {b["change"] for b in result["baselines"] if "support" in b["id"]} == {"added", "removed"}
    assert "baseline_removed" in codes(result)


def test_new_grant_flags_plan_gaps_and_empty_groups():
    anchor = "        binding: roles/viewer\n        scope: projects/platform-prod\n\n  - id: finance"
    assert anchor in SPEC
    proposed = SPEC.replace(anchor, "        binding: roles/viewer\n        scope: projects/platform-prod\n"
                                    "      - app: slack\n        group: eng-oncall\n        role: member\n\n"
                                    "  - id: finance")
    context = DiffContext(
        supported_apps={"workspace", "gcp", "slack"},
        idp_group_size=lambda group: 0 if group == "eng-oncall" else 4,
        gap_requirements={"slack": ["Slack Business+ or Enterprise Grid, with an opt-in SCIM token"]},
    )
    result = diff(proposed, context)
    assert {row["person"]["name"] for row in result["gains"]} >= {"Geordi La Forge", "B'Elanna Torres"}
    assert {"coverage_gap", "empty_group"} <= codes(result)
    gap = next(r for r in result["risks"] if r["code"] == "coverage_gap")
    assert gap["level"] == "low" and "Business+" in gap["message"]
    chains = {c["chain"]: c for c in result["chains"]}
    assert chains["Okta → Slack"]["to"] > chains["Okta → Slack"]["from"]


def test_broad_rules_unknown_apps_and_bad_rules():
    broad = SPEC.replace('when: \'workerType == "Contractor"\'', 'when: \'workerType == "Employee"\'')
    assert "broad_when" in codes(diff(broad))

    unknown_app = SPEC.replace("app: slack\n        group: contractors", "app: github\n        group: contractors")
    assert "no_connector" in codes(diff(unknown_app, DiffContext(supported_apps={"workspace", "gcp", "slack"})))

    bad_rule = SPEC.replace('department == "Finance"', 'title == "Analyst"')
    result = diff(bad_rule)
    assert any(r["code"] == "invalid_when" and r["baseline_id"] == "finance" for r in result["risks"])

    moved_tenant = SPEC.replace("tenant: 7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", "tenant: other").replace("sla_minutes: 60", "sla_minutes: 30")
    assert {"tenant_change", "sla_change"} <= codes(diff(moved_tenant))


def test_preview_routes(client):
    source = client.get("/api/v1/spec/source").json()
    assert "baselines:" in source["yaml"]

    proposed = source["yaml"].replace('jobLevel == "L1"', 'jobLevel == "L2"')
    response = client.post("/api/v1/spec/preview", json={"proposed": proposed})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["losses"] == 5 and "removal" in codes(body)

    markdown = client.post("/api/v1/spec/preview", params={"format": "markdown"},
                           json={"proposed": proposed}).json()
    assert markdown["markdown"].startswith("## Muster: spec preview")

    assert client.post("/api/v1/spec/preview", json={"proposed": "tenant: [unclosed"}).status_code == 422
    assert client.post("/api/v1/spec/preview", json={"proposed": "tenant: acme\nbaselines: []"}).status_code == 422


def test_cli_exit_codes(tmp_path, capsys):
    people = tmp_path / "people.json"
    people.write_text(json.dumps([
        {"id": p.id, "name": p.name, "email": p.email, "status": p.status, "attributes": p.attributes}
        for p in PEOPLE
    ]), encoding="utf-8")
    base = tmp_path / "base.yaml"
    base.write_text(SPEC, encoding="utf-8")
    proposed = tmp_path / "proposed.yaml"
    proposed.write_text(SPEC.replace('jobLevel == "L1"', 'jobLevel == "L2"'), encoding="utf-8")
    args = [str(proposed), "--base", str(base), "--people", str(people)]

    assert cli(args) == 0
    assert "5 losses" in capsys.readouterr().out
    assert cli([*args, "--fail-on", "removal"]) == 2
    assert cli([*args, "--fail-on", "medium", "--format", "json"]) == 0
    assert cli([str(tmp_path / "missing.yaml"), "--base", str(base), "--people", str(people)]) == 1
    with pytest.raises(SystemExit):
        cli(["--unknown"])
