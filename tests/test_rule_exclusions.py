"""A2: the rule exclusion trap (people that a group rule excludes)."""

from __future__ import annotations

from muster.connectors.base import Person
from muster.connectors.okta import exclusion_issues, rule_exclusions


def _rule(name: str, groups: list[str], exclude: list[str]) -> dict:
    return {"id": f"0pr-{name}", "name": name, "status": "ACTIVE",
            "conditions": {"people": {"users": {"exclude": exclude}},
                           "expression": {"value": 'user.department == "Engineering"'}},
            "actions": {"assignUserToGroups": {"groupIds": groups}}}


PEOPLE = [
    Person("00u-nora", "Nora Becker", "nora@acme.test", "active", {}),
    Person("00u-marco", "Marco Rossi", "marco@acme.test", "deprovisioned", {}),
]


def test_reads_the_exclusion_list():
    assert rule_exclusions(_rule("r", ["g1"], ["a", "", "b"])) == ["a", "b"]
    assert rule_exclusions({"conditions": None}) == []
    assert rule_exclusions({}) == []


def test_active_excluded_person_on_a_baseline_group():
    issues = exclusion_issues([_rule("eng", ["00g-eng"], ["00u-nora", "00u-marco", "00u-gone"])],
                              {"00g-eng": "eng-platform"}, PEOPLE)
    assert [(i.code, i.subject, i.people) for i in issues] == [
        ("rule_excluded_person", "nora@acme.test", ("00u-nora",))]
    assert "rule eng" in issues[0].item and "eng-platform" in issues[0].item
    assert issues[0].step_kind == "rule"


def test_rules_for_other_groups_are_left_out():
    assert exclusion_issues([_rule("other", ["00g-x"], ["00u-nora"])], {"00g-eng": "eng-platform"}, PEOPLE) == []


def test_near_the_limit():
    issues = exclusion_issues([_rule("big", ["00g-eng"], [f"00u-{n}" for n in range(95)])],
                              {"00g-eng": "eng-platform"}, PEOPLE)
    limit = [i for i in issues if i.code == "rule_exclusion_limit"]
    assert len(limit) == 1 and limit[0].item == "95 of 100 excluded people" and limit[0].severity == "low"
    assert not exclusion_issues([_rule("small", ["00g-eng"], [f"00u-{n}" for n in range(89)])],
                                {"00g-eng": "eng-platform"}, PEOPLE)


def test_types_are_in_the_okta_catalog():
    import yaml

    from muster.connectors.okta import OKTA_FINDING_TYPES, PLUGIN

    catalog = yaml.safe_load(open(PLUGIN.finding_catalog, encoding="utf-8"))
    for code in ("rule_excluded_person", "rule_exclusion_limit"):
        assert code in OKTA_FINDING_TYPES
        assert catalog["types"][code]["step"] == "rule"
