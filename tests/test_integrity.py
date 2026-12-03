"""S1: Okta rule integrity (user decision, 2026-11-16).

Unexplained members (core, vendor-neutral) and the directory configuration
audit that a plugin reports about its own setup.
"""

from __future__ import annotations

import re

import httpx
from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext
from muster.db import get_session_factory
from muster.evaluate import evaluate, unexplained_results
from muster.models import Finding
from muster.service import reconcile


def test_a_member_no_baseline_expects_is_their_own_finding():
    spec, world = get_spec(), DemoDataWorld()
    results = unexplained_results(spec, world)
    assert [(r.person_id, r.group, r.lifecycle) for r in results] == [("u-ines", "people-ops", "unexplained")]
    step = results[0].hops[-1]
    # A finding type: general words on the step, the specifics on the row.
    assert step.status == "drift" and step.name == "Members that no baseline expects"
    assert "people-ops" not in step.detail and "people-ops" not in (step.note or "")
    assert results[0].actual == "in people-ops (granted by people-ops)"
    assert results[0].type_key == "unexplained"

    # The correct member's grant is no longer marked by someone else's extra membership.
    sam = [r for r in evaluate(spec, world) if r.person_id == "u-sam" and r.group == "people-ops"]
    assert sam and all(h.name != "Unexpected members" for r in sam for h in r.hops)


def test_a_stopped_rule_is_named_as_the_likely_cause():
    world = DemoDataWorld()
    world.rule_status = lambda baseline_id: "inactive"  # type: ignore[method-assign]
    result = unexplained_results(get_spec(), world)[0]
    assert result.actual.endswith("; the rule for people-ops is not active")
    assert "Stopped or deleted rules leave existing members behind" in result.hops[-1].detail


def test_config_issues_become_findings_and_a_failed_read_keeps_them():
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        from muster.models import Risk

        rows = session.execute(
            select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id)
            .where(Finding.status == "open", Finding.kind.in_(("directory_config", "unexplained_member")))
        ).all()
        found = {(f.kind, g.person_name, f.severity) for f, g in rows}
        assert ("unexplained_member", "Ines Moreau", "medium") in found
        assert ("directory_config", "Yui Tanaka", "high") in found  # user type without `region`
        assert any(
            f.kind == "directory_config" and f.severity == "medium" and "mapping Okta to Slack" in f"{g.person_name} {g.actual or ''}"
            for f, g in rows
        )
        assert all(g.phase is None for _, g in rows)  # no SLA for these kinds
        config_ids = {g.id for f, g in rows if f.kind == "directory_config"}

        class Broken(DemoDataWorld):
            def config_audits(self):
                class Fails:
                    def config_issues(self, context):
                        raise RuntimeError("okta down")
                return [("demo_data", Fails())]

        reconcile(session, get_spec(), Broken())
        kept = set(session.scalars(select(Risk.id).where(Risk.id.in_(config_ids))))
        assert kept == config_ids
        # #60: not judged, so their findings stay open (they used to close here).
        statuses = set(session.scalars(select(Finding.status).where(Finding.risk_id.in_(config_ids))))
        assert statuses == {"open"}
    finally:
        session.close()
        # Leave the shared database as the synthetic tenant expects.
        session = get_session_factory()()
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()


def _okta(handler) -> OktaConnector:
    return OktaConnector("https://acme.okta.test", "token", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_okta_reads_types_rules_and_mappings():
    base = "https://acme.okta.test"
    schema = lambda props: {"definitions": {"base": {"properties": {"login": {}, "email": {}}},  # noqa: E731
                                            "custom": {"properties": {p: {} for p in props}}}}
    routes = {
        "/api/v1/users": [
            {"id": "00u1", "status": "ACTIVE", "type": {"id": "oty_default"},
             "profile": {"email": "ana@acme.test", "firstName": "Ana", "department": "Support", "region": "AMER"}},
            {"id": "00u2", "status": "ACTIVE", "type": {"id": "oty_contractor"},
             "profile": {"email": "yui@acme.test", "firstName": "Yui", "department": "Support"}},
        ],
        "/api/v1/meta/types/user": [
            {"id": "oty_default", "default": True, "displayName": "User",
             "_links": {"schema": {"href": f"{base}/api/v1/meta/schemas/user/osc_default"}}},
            {"id": "oty_contractor", "default": False, "displayName": "Contractor",
             "_links": {"schema": {"href": f"{base}/api/v1/meta/schemas/user/osc_contractor"}}},
        ],
        "/api/v1/meta/schemas/user/osc_default": schema(["department", "region", "jobLevel"]),
        "/api/v1/meta/schemas/user/osc_contractor": schema(["department"]),
        "/api/v1/groups/rules": [
            {"id": "r1", "name": "emea", "status": "ACTIVE",
             "conditions": {"expression": {"value": 'user.region == "EMEA"'}},
             "actions": {"assignUserToGroups": {"groupIds": ["g1"]}}},
            {"id": "r2", "name": "broken", "status": "INVALID",
             "conditions": {"expression": {"value": "user.gone == 1"}},
             "actions": {"assignUserToGroups": {"groupIds": ["g2"]}}},
            {"id": "r3", "name": "nested", "status": "ACTIVE",
             "conditions": {"expression": {"value": 'isMemberOfAnyGroup("g1")'}},
             "actions": {"assignUserToGroups": {"groupIds": ["g3"]}}},
        ],
        "/api/v1/mappings": [{"id": "prm1", "source": {"name": "Okta"}, "target": {"name": "Slack"}}],
        "/api/v1/mappings/prm1": {"properties": {
            "title": {"expression": 'isMemberOfGroupName("eng") ? "Engineer" : "Staff"'},
            "email": {"expression": "user.email"}}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        path = request.url.path
        if path == "/api/v1/users" and "SUSPENDED" in str(request.url.params.get("filter", "")):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=routes[path]) if path in routes else httpx.Response(404, json={})

    okta = _okta(handler)
    okta.people()  # remembers each person's user type
    issues = {i.code: i for i in okta.config_issues(ConfigAuditContext(
        attributes=frozenset({"department", "jobLevel"}), groups=frozenset({"g1"})))}

    custom = issues["custom_type_attribute"]
    assert custom.subject == "user type Contractor" and custom.people == ("00u2",) and custom.severity == "high"
    assert custom.item == "no jobLevel, region (rules: emea)"
    assert issues["rule_invalid"].subject == "rule broken" and issues["rule_invalid"].severity == "high"
    assert issues["rule_cascade"].subject == "rule nested" and issues["rule_cascade"].severity == "low"
    mapping = issues["mapping_group_expression"]
    assert mapping.subject == "mapping Okta to Slack" and mapping.item == "properties: title"
    # Issues carry ids and items only; the words come from the catalogs.
    assert not any(hasattr(issue, "title") for issue in issues.values())
    assert "rule_capacity" not in issues and "rule_targets" not in issues


# -- S2: Google group classes and self-join -----------------------------------------


def _workspace(handler, settings: bool):
    from muster.connectors.workspace import WorkspaceConnector

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return WorkspaceConnector(lambda: "dir-token", "acme.test", client=client,
                              settings_token=(lambda: "settings-token") if settings else None)


def _google_handler(seen: list[httpx.Request], who_can_join: str = "ALL_IN_DOMAIN_CAN_JOIN"):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET"  # read-only, also with the settings scope
        path = request.url.path
        if path.endswith("/users"):
            return httpx.Response(200, json={"users": [
                {"primaryEmail": "ana@acme.test", "aliases": ["ana@acme-labs.test"]}]})
        if path.endswith("/groups/eng-platform@acme.test/members"):
            return httpx.Response(200, json={"members": [
                {"email": "ana@acme.test", "type": "USER"},
                {"email": "bob@acme-labs.test", "type": "USER"},  # an alias domain is internal
                {"email": "jo@partner.example", "type": "USER"},
                {"email": "nested@partner.example", "type": "GROUP"},  # a group, not a person
            ]})
        if path.endswith("/members"):
            return httpx.Response(200, json={"members": [{"email": "ana@acme.test", "type": "USER"}]})
        if path.startswith("/groups/v1/groups/"):
            assert request.headers["authorization"] == "Bearer settings-token"
            return httpx.Response(200, json={"email": path.rsplit("/", 1)[1], "whoCanJoin": who_can_join,
                                             "allowExternalMembers": "true"})
        return httpx.Response(404, json={})
    return handler


def test_external_members_need_only_the_read_only_scopes():
    seen: list[httpx.Request] = []
    context = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), grants=frozenset({
        ("gcp", "group", "eng-platform"), ("workspace", "auto", "eng-platform"),
        ("workspace", "auto", "emea-oncall"), ("gcp", "federation", "fin-analysts")}))
    issues = _workspace(_google_handler(seen), settings=False).config_issues(context)
    # One row per external account or external nested group; the group and its GCP binding are the row's specifics.
    assert [(i.code, i.subject, i.item, i.severity, i.app) for i in issues] == [
        ("group_external_members", "jo@partner.example",
         "in eng-platform@acme.test · the group has a GCP binding · Google classifies the group as external (since Q2 2026); adding more external members fails", "high", "workspace"),
        ("group_external_members", "nested@partner.example",
         "external group in eng-platform@acme.test · the group has a GCP binding · Google classifies the group as external (since Q2 2026); adding more external members fails", "high", "workspace"),
    ]
    assert not any(r.url.path.startswith("/groups/v1/") for r in seen)  # settings not read when off
    assert not any("fin-analysts" in r.url.path for r in seen)  # federation groups are IdP groups


def test_group_settings_are_opt_in_and_flag_open_joins():
    seen: list[httpx.Request] = []
    context = ConfigAuditContext(attributes=frozenset(), groups=frozenset(), grants=frozenset({
        ("gcp", "group", "eng-platform"), ("workspace", "auto", "emea-oncall")}))
    issues = {(i.code, i.subject): i for i in _workspace(_google_handler(seen), settings=True).config_issues(context)}
    assert issues[("group_self_join", "eng-platform@acme.test")].severity == "high"
    assert issues[("group_self_join", "emea-oncall@acme.test")].severity is None  # the type's default
    assert issues[("group_allows_external", "eng-platform@acme.test")].severity is None
    assert ("group_allows_external", "emea-oncall@acme.test") not in issues  # no GCP binding
    assert issues[("group_external_members", "jo@partner.example")].item.startswith(
        "in eng-platform@acme.test · the group has a GCP binding")

    seen.clear()
    approval = {i.code for i in _workspace(_google_handler(seen, "CAN_REQUEST_TO_JOIN"), settings=True)
                .config_issues(context)}
    assert "group_self_join" not in approval


def test_a_finding_type_is_one_root_cause_with_a_row_per_item(client):
    """User decision 2026-11-16: types in general words; the affected items listed."""
    client.post("/api/v1/reconcile")
    groups = [g for g in client.get("/api/v1/finding-groups").json()["groups"]
              if g["kind"] in ("directory_config", "unexplained_member")]
    by_title = {g["root"]["name"]: g for g in groups}
    assert set(by_title) == {"User types that lack attributes that rules read",
                             "Profile mappings that read group membership",
                             "Baseline groups with external members",
                             "Baseline groups that people can join without approval",
                             "Members that no baseline expects"}
    external = client.get(f"/api/v1/finding-groups/{by_title['Baseline groups with external members']['id']}").json()
    assert "eng-platform" not in external["root"]["detail"] and "partner" not in external["root"]["detail"]
    assert [(m["person"]["name"], m["detail"]) for m in external["members"]] == [
        ("jo@partner.example", "In eng-platform@acme.test · the group has a GCP binding · Google classifies the group as external (since Q2 2026); adding more external members fails")]
    assert external["blast_radius"] == {"affected": 1, "expected": 1}
    unexplained = client.get(f"/api/v1/finding-groups/{by_title['Members that no baseline expects']['id']}").json()
    assert [(m["person"]["name"], m["detail"]) for m in unexplained["members"]] == [
        ("Ines Moreau", "in people-ops (granted by people-ops)")]


def test_the_synthetic_tenant_gives_ids_only_and_imports_no_connector():
    """Architecture (user, 2026-11-16): a connector's findings live in its own code."""
    import inspect

    from muster.connectors import demo_data

    source = inspect.getsource(demo_data)
    assert "from .okta" not in source and "from .workspace" not in source and "from .slack" not in source
    assert not hasattr(demo_data, "DEMO_DATA_TYPES")  # no copy of the words


# -- the finding-type catalog (v0.57.0) ---------------------------------------------


def test_the_core_catalog_names_no_vendor():
    from muster.connectors.plugin import discover_plugins
    from muster.finding_types import catalog

    plugins = discover_plugins()
    names = {spec.label for spec in plugins.values()} | {spec.idp_label for spec in plugins.values()}
    names |= {label for spec in plugins.values() for label in spec.app_labels.values()}
    names = {n for n in names if n and n != "Demo data"} | {"Okta", "Google", "Slack", "GCP", "Workday"}
    core = [t for t in catalog().values() if t.source == "core"]
    assert core
    for ftype in core:
        text = " ".join([ftype.title, ftype.description, *ftype.fix])
        assert not [n for n in names if n in text], ftype.id
    # Every type that a plugin uses is defined; each type has its words.
    for spec in plugins.values():
        assert set(spec.finding_types) <= set(catalog())


def _spec(**kw):
    from muster.connectors.plugin import PluginSpec

    return PluginSpec(id=kw.pop("id", "demo"), provides=frozenset(), **kw)


def test_a_bad_catalog_stops_the_start(tmp_path):
    import pytest

    from muster.finding_types import CatalogError, build_catalog

    good = tmp_path / "good.yaml"
    good.write_text("types:\n  demo_type:\n    title: Demo things\n    description: A demo.\n"
                    "    fix: [Fix it.]\n    severity: low\n    step: rule\n    updated: 2026-11-16\n", encoding="utf-8")
    assert "demo_type" in build_catalog({"demo": _spec(finding_catalog=str(good), finding_types=("demo_type",))})

    with pytest.raises(CatalogError, match="no catalog defines"):
        build_catalog({"demo": _spec(finding_types=("not_a_type",))})
    with pytest.raises(CatalogError, match="defined twice"):
        dup = tmp_path / "dup.yaml"
        dup.write_text(good.read_text(encoding="utf-8").replace("demo_type", "rule_invalid"), encoding="utf-8")
        build_catalog({"demo": _spec(finding_catalog=str(dup))})
    with pytest.raises(CatalogError, match="has no fix"):
        bad = tmp_path / "bad.yaml"
        bad.write_text("types:\n  x:\n    title: X\n    description: X.\n    severity: low\n    step: rule\n"
                       "    updated: 2026-11-16\n", encoding="utf-8")
        build_catalog({"demo": _spec(finding_catalog=str(bad))})
    with pytest.raises(CatalogError, match="severity must be"):
        bad = tmp_path / "sev.yaml"
        bad.write_text(good.read_text(encoding="utf-8").replace("severity: low", "severity: urgent"), encoding="utf-8")
        build_catalog({"demo": _spec(finding_catalog=str(bad))})


def test_finding_types_api_lists_every_type_and_who_uses_it(client):
    types = {t["id"]: t for t in client.get("/api/v1/finding-types").json()["types"]}
    assert types["group_external_members"]["defined_in"] == "core"
    assert "Google Workspace" in types["group_external_members"]["used_by"]
    assert types["custom_type_attribute"]["defined_in"] == "Okta"
    assert types["unexplained_member"]["used_by"][0] == "Muster"
    assert types["rule_capacity"]["fix"] and types["rule_capacity"]["severity"] == "low"


def test_every_type_and_access_kind_has_a_page(client):
    """User request 2026-11-16: a page per type with everything not about one finding."""
    client.post("/api/v1/reconcile")
    listing = client.get("/api/v1/finding-types").json()
    assert {k["id"] for k in listing["kinds"]} >= {"retained_access", "stale_access", "systemic", "connector_stale"}
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", t["updated"]) and t["updated"] >= "2026-11-16"
               for t in listing["types"] + listing["kinds"])
    assert all(k["severity"] is None for k in listing["kinds"])  # computed for each finding

    page = client.get("/api/v1/finding-types/unexplained_member").json()
    assert page["title"] == "Members that no baseline expects" and page["fix"] and page["severity"] == "medium"
    assert page["now"]["open_findings"] == 1 and page["now"]["root_cause_count"] == 1
    assert page["now"]["root_causes"][0]["affected"] == 1 and page["now"]["first_seen"]

    kind = client.get("/api/v1/finding-types/stuck").json()
    assert kind["kind"] == "access_kind" and kind["used_by"] == ["Muster"]
    assert client.get("/api/v1/finding-types/nope").status_code == 404


def test_a_tier_pass_keeps_the_full_pass_findings():
    """Bug found 2026-11-16: a fast pass closed the Workspace configuration findings
    (their app is in the fast tier, but only full passes make them), and the next
    full pass opened them again: flapping, and alerts sent again."""
    session = get_session_factory()()
    try:
        reconcile(session, get_spec(), DemoDataWorld())
        def open_config():
            return {f.id for f in session.scalars(select(Finding).where(
                Finding.status == "open", Finding.kind.in_(("directory_config", "unexplained_member"))))}
        before = open_config()
        assert any(f for f in before)
        reconcile(session, get_spec(), DemoDataWorld(), scope="fast")
        reconcile(session, get_spec(), DemoDataWorld(), scope="medium")
        assert open_config() == before
    finally:
        session.close()
