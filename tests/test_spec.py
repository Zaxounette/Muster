from __future__ import annotations

import pytest
from conftest import ROOT

from muster.config import DEFAULT_DEV_TENANT
from muster.spec import SpecError, evaluate_when, load_spec, parse_spec

SPEC_PATH = ROOT / "specs" / "acme.yaml"


def test_load_spec_shape():
    spec = load_spec(SPEC_PATH)
    assert spec.tenant == DEFAULT_DEV_TENANT
    assert spec.sla_minutes == 60
    assert len(spec.baselines) == 7
    assert {b.id for b in spec.baselines} == {
        "support-l1", "eng-platform", "finance", "sales-emea", "people-ops", "contractors",
        "emea-oncall",
    }


def test_when_matches_attributes():
    attrs = {"department": "Support", "jobLevel": "L1", "region": "AMER", "tier": 2}
    # Legacy Python-subset syntax
    assert evaluate_when('department == "Support" and jobLevel == "L1"', attrs)
    assert not evaluate_when('department == "Sales" and region == "EMEA"', attrs)
    assert evaluate_when('department in ["Support", "Sales"]', attrs)
    assert evaluate_when('department not in ["Sales", "Finance"]', attrs)
    assert evaluate_when('not (jobLevel == "L5")', attrs)
    assert evaluate_when('department == "Sales" or region == "AMER"', attrs)
    # CEL native syntax and operators
    assert evaluate_when('department == "Support" && jobLevel == "L1"', attrs)
    assert evaluate_when('department == "Sales" || region == "AMER"', attrs)
    assert evaluate_when('!(jobLevel == "L5")', attrs)
    assert evaluate_when('!(department in ["Sales", "Finance"])', attrs)
    assert evaluate_when('tier > 1 && tier >= 2 && tier < 3 && tier <= 2', attrs)
    assert evaluate_when('department.startsWith("Sup")', attrs)
    assert evaluate_when('department.endsWith("port")', attrs)
    assert evaluate_when('department.contains("upp")', attrs)


def test_a_missing_value_never_matches():
    """#61 (user decision): no value means no match, also under `not`; never an error during a pass."""
    attrs = {"department": "Support", "jobLevel": None, "region": "  "}
    assert evaluate_when('team == "Support"', attrs) is False
    assert evaluate_when('not (team == "Support")', attrs) is False
    assert evaluate_when('jobLevel != "L5"', attrs) is False
    assert evaluate_when('region in ["EMEA"]', attrs) is False
    assert evaluate_when('department == "Support" or team == "x"', attrs) is True
    assert evaluate_when('department == "Sales" or team == "x"', attrs) is False
    assert evaluate_when('department == "Support"', attrs) is True


def test_calls_are_rejected():
    with pytest.raises(SpecError):
        evaluate_when('__import__("os").system("id")', {})
    with pytest.raises(SpecError):
        evaluate_when('department.startswith("Sup")', {"department": "Support"})


def test_invalid_spec_rejected():
    with pytest.raises(SpecError):
        parse_spec({"tenant": "acme"})
    with pytest.raises(SpecError):
        parse_spec({"tenant": "acme", "baselines": [{"id": "x", "when": "a == 1"}]})
