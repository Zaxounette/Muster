"""Tests for the in-process OPA/Rego v1 check engine and 1-file-per-check catalog."""

from __future__ import annotations

from pathlib import Path

import regopy

from muster.connectors.demo_data import DemoDataWorld
from muster.finding_types import build_catalog
from muster.rego.engine import BUILTIN_CHECKS_DIR, RegoEngine, build_inventory_input
from muster.rego.metadata import parse_rego_file
from muster.spec import load_spec


def test_all_builtin_rego_checks_parse_and_compile():
    rego_files = sorted(BUILTIN_CHECKS_DIR.rglob("*.rego"))
    assert len(rego_files) >= 100
    seen_ids: set[str] = set()
    for path in rego_files:
        meta = parse_rego_file(path)
        assert meta.id not in seen_ids, f"duplicate check id {meta.id}"
        seen_ids.add(meta.id)
        assert meta.title
        assert meta.description
        assert meta.fix
        interp = regopy.Interpreter()
        interp.add_module(str(path), path.read_text(encoding="utf-8"))


def test_executable_core_rego_checks_run_end_to_end():
    engine = RegoEngine((BUILTIN_CHECKS_DIR / "core",))
    assert "attribute_missing" in engine.checks
    assert "unused_grant" in engine.checks

    spec = load_spec(Path(__file__).resolve().parents[1] / "specs" / "acme.yaml")
    world = DemoDataWorld()
    inv = build_inventory_input(spec, world, [])
    issues = engine.evaluate(inv, only={"attribute_missing"})
    assert isinstance(issues, list)


def test_custom_rego_check_loads_into_catalog_and_evaluates(tmp_path: Path):
    custom_rego = tmp_path / "contractor_in_prod_gcp.rego"
    custom_rego.write_text(
        """# METADATA
# title: Contractors with production GCP access
# description: Active contractors should not hold production GCP groups without a waiver.
# custom:
#   id: contractor_in_prod_gcp
#   kind: type
#   short: Contractor in prod GCP
#   severity: high
#   step: app_state
#   app: gcp
#   updated: '2026-12-01'
#   fix:
#   - Remove the contractor from the production GCP group.
package muster.checks.contractor_in_prod_gcp

import rego.v1

deny contains finding if {
    some g in input.grants
    u := input.users[g.person_id]
    u.active == true
    u.attributes.workerType == "Contractor"
    g.app == "gcp"
    startswith(g.group, "prod-")
    finding := {
        "app": "gcp",
        "subject": sprintf("%s in %s", [u.email, g.group]),
        "item": "contractor holds production GCP group",
        "people": [u.id],
    }
}
""",
        encoding="utf-8",
    )

    # 1. Registers cleanly into finding_types catalog
    cat = build_catalog({}, custom_dir=tmp_path)
    assert "contractor_in_prod_gcp" in cat
    assert cat["contractor_in_prod_gcp"].source == "custom"
    assert cat["contractor_in_prod_gcp"].severity == "high"

    # 2. Evaluates via regopy and emits ConfigIssue
    engine = RegoEngine((tmp_path,))
    issues = engine.evaluate(
        {
            "users": {
                "u-1": {
                    "id": "u-1",
                    "email": "contractor@acme.test",
                    "active": True,
                    "attributes": {"workerType": "Contractor"},
                }
            },
            "grants": [
                {"person_id": "u-1", "app": "gcp", "group": "prod-admin"},
                {"person_id": "u-1", "app": "gcp", "group": "dev-viewers"},
            ],
        }
    )
    assert len(issues) == 1
    assert issues[0].code == "contractor_in_prod_gcp"
    assert issues[0].app == "gcp"
    assert issues[0].people == ("u-1",)
    assert "prod-admin" in issues[0].subject


def test_malformed_custom_rego_is_isolated(tmp_path: Path):
    (tmp_path / "broken.rego").write_text("not valid rego at all {{{", encoding="utf-8")
    engine = RegoEngine((tmp_path,))
    assert engine.checks == {}
    assert engine.evaluate({"users": {}, "grants": []}) == []
