"""#60: one failed Okta read no longer silences every Okta configuration check.

Each part of the Okta configuration check (group rules, user types and their
schema, profile mappings, HR imports, app provisioning) reads on its own. A
part whose read fails (after the transport's retries) says so through
``config_unread()``; the core keeps the last risks of that part only, and shows
a "Configuration not read" risk with the error.
"""

from __future__ import annotations

import httpx
from sqlalchemy import select

from muster.api import get_spec
from muster.connectors import DemoDataWorld
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import ConfigAuditContext, ConfigUnread
from muster.db import get_session_factory
from muster.models import Finding, Risk
from muster.service import reconcile

BASE = "https://acme.okta.test"
REFUSED = {"errorCode": "E0000006", "errorSummary": "You do not have permission to perform the requested action"}


def _schema(props):
    return {"definitions": {"base": {"properties": {"login": {}, "email": {}}},
                            "custom": {"properties": {p: {} for p in props}}}}


ROUTES = {
    "/api/v1/users": [
        {"id": "00u1", "status": "ACTIVE", "type": {"id": "oty_default"},
         "profile": {"email": "ana@acme.test", "firstName": "Ana", "department": "Support", "region": "AMER"}},
        {"id": "00u2", "status": "ACTIVE", "type": {"id": "oty_contractor"},
         "profile": {"email": "yui@acme.test", "firstName": "Yui", "department": "Support"}},
    ],
    "/api/v1/meta/types/user": [
        {"id": "oty_default", "default": True, "displayName": "User",
         "_links": {"schema": {"href": f"{BASE}/api/v1/meta/schemas/user/osc_default"}}},
        {"id": "oty_contractor", "default": False, "displayName": "Contractor",
         "_links": {"schema": {"href": f"{BASE}/api/v1/meta/schemas/user/osc_contractor"}}},
    ],
    "/api/v1/meta/schemas/user/osc_default": _schema(["department", "region", "jobLevel"]),
    "/api/v1/meta/schemas/user/osc_contractor": _schema(["department"]),
    "/api/v1/groups/rules": [
        {"id": "r2", "name": "broken", "status": "INVALID",
         "conditions": {"expression": {"value": "user.gone == 1"}},
         "actions": {"assignUserToGroups": {"groupIds": ["g2"]}}},
    ],
    "/api/v1/mappings": [{"id": "prm1", "source": {"name": "Okta"}, "target": {"name": "Slack"}}],
    "/api/v1/mappings/prm1": {"properties": {"title": {"expression": 'isMemberOfGroupName("eng") ? "E" : "S"'}}},
    "/api/v1/logs": [],
    "/api/v1/apps": [],
    "/api/v1/groups": [],
}


def _okta(refuse: tuple[str, ...] = (), status: int = 403) -> OktaConnector:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        path = request.url.path
        if any(path.startswith(p) for p in refuse):
            return httpx.Response(status, json=REFUSED)
        if path == "/api/v1/users" and "SUSPENDED" in str(request.url.params.get("filter", "")):
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=ROUTES[path]) if path in ROUTES else httpx.Response(404, json={})

    okta = OktaConnector(BASE, "token", client=httpx.Client(transport=httpx.MockTransport(handler)))
    okta.people()  # remembers each person's user type
    return okta


def _context() -> ConfigAuditContext:
    return ConfigAuditContext(attributes=frozenset({"department", "jobLevel"}), groups=frozenset({"g1"}))


def test_every_read_works_and_nothing_is_unread():
    okta = _okta()
    codes = {i.code for i in okta.config_issues(_context())}
    assert {"custom_type_attribute", "rule_invalid", "mapping_group_expression"} <= codes
    assert okta.config_unread() == []


def test_a_refused_schema_read_keeps_the_rule_and_mapping_checks():
    # The live case of #60: the user schema answered 403 and every Okta risk went stale.
    okta = _okta(refuse=("/api/v1/meta/schemas/",))
    codes = {i.code for i in okta.config_issues(_context())}
    assert "rule_invalid" in codes and "mapping_group_expression" in codes
    assert "custom_type_attribute" not in codes  # not judged: its read failed
    unread = okta.config_unread()
    assert [(u.what, u.codes) for u in unread] == [("user types", ("custom_type_attribute",))]
    assert "HTTP 403" in unread[0].reason and "/api/v1/meta/schemas/user/" in unread[0].reason
    assert "do not have permission" in unread[0].reason  # Okta's own words, no secret
    assert "token" not in unread[0].reason.lower()


def test_a_failed_rules_read_keeps_the_mappings_and_marks_what_needs_the_rules():
    okta = _okta(refuse=("/api/v1/groups/rules",), status=503)  # still failing after the retries
    codes = {i.code for i in okta.config_issues(_context())}
    assert codes == {"mapping_group_expression"}
    (rules,) = okta.config_unread()
    assert rules.what == "group rules" and "HTTP 503" in rules.reason
    # The user-type check reads the rules too, so it is not judged either.
    assert {"rule_invalid", "rule_capacity", "rule_excluded_person", "custom_type_attribute"} <= set(rules.codes)


def test_a_refused_system_log_is_said_not_hidden():
    okta = _okta(refuse=("/api/v1/logs",))
    okta.config_issues(_context())
    (logs,) = okta.config_unread()
    assert logs.what == "HR imports" and set(logs.codes) == {"import_safeguard_stop", "import_failed", "import_stale"}


def test_unread_is_reset_on_each_check():
    okta = _okta(refuse=("/api/v1/mappings",))
    okta.config_issues(_context())
    assert [u.what for u in okta.config_unread()] == ["profile mappings"]
    okta._client = _okta()._client  # the mappings read works again
    okta.config_issues(_context())
    assert okta.config_unread() == []


class _Partial:
    """A plugin whose mappings read failed: it reports the rest, and says what it could not read."""

    def __init__(self, issues):
        self._issues = issues

    def config_issues(self, context):
        return [i for i in self._issues if i.code != "mapping_group_expression"]

    def config_unread(self):
        return [ConfigUnread("profile mappings", "GET /api/v1/mappings: HTTP 403 (no permission)",
                             ("mapping_group_expression",))]


def test_the_core_keeps_only_the_unread_part_and_shows_why():
    session = get_session_factory()()
    try:
        world = DemoDataWorld()
        reconcile(session, get_spec(), world)
        rows = session.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id)
                               .where(Finding.status == "open", Finding.kind == "directory_config")).all()
        mapping_ids = {
            r.id for _, r in rows
            if "mapping Okta to Slack" in (r.actual or "") or r.person_name == "mapping Okta to Slack"
        }
        assert mapping_ids

        reported = world.config_issues(ConfigAuditContext(attributes=frozenset({"region", "department", "jobLevel"}),
                                                          groups=frozenset()))

        class PartWorld(DemoDataWorld):
            def config_audits(self):
                return [("demo_data", _Partial(reported))]

        reconcile(session, get_spec(), PartWorld())
        # The mapping risk was not judged this pass: kept, still open.
        kept = session.scalars(select(Finding.status).join(Risk, Risk.id == Finding.risk_id)
                               .where(Risk.id.in_(mapping_ids))).all()
        assert kept and set(kept) == {"open"}
        # And the failed part is a visible risk, with the error.
        unread = session.execute(select(Finding, Risk).join(Risk, Risk.id == Finding.risk_id).where(
            Finding.status == "open", Risk.id.like("%:config:demo_data:config_not_read:%"))).all()
        assert len(unread) == 1
        assert "profile mappings" in unread[0][1].id and "HTTP 403" in (unread[0][1].actual or "")

        reconcile(session, get_spec(), world)  # every read works again
        # Its risk is withdrawn (the row goes); its finding closes.
        gone = session.scalars(select(Finding.status).where(
            Finding.risk_id.like("%:config:demo_data:config_not_read:%"))).all()
        assert gone and set(gone) == {"closed"}
    finally:
        session.close()
        session = get_session_factory()()
        reconcile(session, get_spec(), DemoDataWorld())
        session.close()
