"""#10: `muster diff` CLI and usage flags on spec preview gains/losses."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from muster import cli
from muster.connectors.base import Observation, Person, Stage, Usage
from muster.connectors.plugin import CompositeWorld
from muster.spec import GrantTarget
from muster.specdiff import DiffContext, diff_specs, parse_yaml, to_markdown

BASE_YAML = """\
tenant: acme
sla_minutes: 60
baselines:
  - id: eng
    when: department == "Engineering"
    grant:
      - app: workspace
        group: eng-team
      - app: slack
        group: eng-slack
"""

PROPOSED_YAML = """\
tenant: acme
sla_minutes: 60
baselines:
  - id: eng
    when: department == "Engineering"
    grant:
      - app: workspace
        group: eng-new
"""


def _app_client(monkeypatch):
    from muster.main import app

    monkeypatch.setenv("MUSTER_SECRET_KEY", "test-secret-key-for-bw-diff-cli-32b")
    monkeypatch.setenv("MUSTER_AUTH_DISABLED", "true")
    return TestClient(app)


def test_bw_diff_cli_no_change_returns_0(tmp_path: Path, monkeypatch, capsys) -> None:
    spec_file = tmp_path / "spec.yaml"
    spec_file.write_text(BASE_YAML, encoding="utf-8")
    client = _app_client(monkeypatch)

    code = cli.main(
        ["diff", str(spec_file), "--base", str(spec_file), "--url", "http://testserver"],
        client=client,
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "does not change" in out


def test_bw_diff_cli_changes_returns_1_and_json_format(tmp_path: Path, monkeypatch, capsys) -> None:
    base_file = tmp_path / "base.yaml"
    proposed_file = tmp_path / "proposed.yaml"
    base_file.write_text(BASE_YAML, encoding="utf-8")
    proposed_file.write_text(PROPOSED_YAML, encoding="utf-8")
    client = _app_client(monkeypatch)

    code = cli.main(
        ["diff", str(proposed_file), "--base", str(base_file), "--url", "http://testserver", "--format", "json"],
        client=client,
    )
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["changed"] is True


def test_bw_diff_cli_error_returns_2(tmp_path: Path, monkeypatch, capsys) -> None:
    client = _app_client(monkeypatch)
    missing = tmp_path / "missing.yaml"

    assert cli.main(["diff", str(missing), "--url", "http://testserver"], client=client) == 2
    assert "muster diff error:" in capsys.readouterr().err

    bad_file = tmp_path / "bad.yaml"
    bad_file.write_text("not: [valid", encoding="utf-8")
    assert cli.main(["diff", str(bad_file), "--url", "http://testserver"], client=client) == 2
    assert "HTTP 422" in capsys.readouterr().err


def test_specdiff_usage_flags_with_and_without_last_use() -> None:
    class _Directory:
        def people(self) -> list[Person]:
            return [
                Person("u1", "Ada", "ada@acme.test", "active", {"department": "Engineering"}),
                Person("u2", "Bob", "bob@acme.test", "active", {"department": "Engineering"}),
            ]

        def group_members(self, group: str) -> set[str]:
            return set()

        def push_mapping(self, group: str, app: str | None = None):
            raise NotImplementedError

        def rule_status(self, baseline_id: str, group: str | None = None) -> str:
            return "active"

    class _WorkspaceWithLastUse:
        def observe(self, target: GrantTarget, person: Person) -> Observation:
            return Observation(stages=(Stage("app_state", "ok", "ok", "ok", "test"),))

        def last_use(self, target: GrantTarget, person: Person) -> Usage | None:
            if person.id == "u1":
                return Usage(at=datetime(2026, 11, 10, 9, 0, tzinfo=UTC), since=None, source="test")
            return Usage(at=None, since=datetime(2026, 1, 1, 0, 0, tzinfo=UTC), source="test")

    class _SlackWithoutLastUse:
        def observe(self, target: GrantTarget, person: Person) -> Observation:
            return Observation(stages=(Stage("app_state", "ok", "ok", "ok", "test"),))

    world = CompositeWorld(
        _Directory(),
        {"workspace": _WorkspaceWithLastUse(), "slack": _SlackWithoutLastUse()},
    )
    context = DiffContext(
        supported_apps=world.supported_apps(),
        last_use=world.last_use,
    )
    diff = diff_specs(parse_yaml(BASE_YAML), parse_yaml(PROPOSED_YAML), world.people(), context)

    losses = {(r["person"]["id"], r["app"]): r["usage"] for r in diff["losses"]}
    assert losses[("u1", "workspace")] == "last used 2026-11-10"
    assert losses[("u2", "workspace")] == "never used"
    assert losses[("u1", "slack")] == "usage not read"
    assert losses[("u2", "slack")] == "usage not read"

    gains = {(r["person"]["id"], r["app"]): r["usage"] for r in diff["gains"]}
    assert gains[("u1", "workspace")] == "last used 2026-11-10"
    assert gains[("u2", "workspace")] == "never used"

    md_text = to_markdown(diff)
    assert "last used 2026-11-10" in md_text
    assert "never used" in md_text
    assert "usage not read" in md_text
