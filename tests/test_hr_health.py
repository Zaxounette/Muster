"""S4: HR import health (2026-11-16; v0.62.0)."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx

from muster.connectors.base import Person
from muster.connectors.okta import OktaConnector
from muster.connectors.okta_hr import end_of_access, import_issues, termination_issues
from muster.connectors.plugin import ConfigAuditContext
from muster.finding_types import get as get_type

NOW = datetime(2026, 11, 16, 12, 0, 0)


def _event(kind: str, hours: float, result: str = "SUCCESS", app: str = "Workday") -> dict:
    return {"eventType": f"system.import.{kind}", "outcome": {"result": result},
            "published": (NOW - timedelta(hours=hours)).isoformat() + "Z",
            "target": [{"type": "AppInstance", "id": f"0oa-{app}", "displayName": app}]}


def test_import_health_per_app():
    events = [
        # Stopped by a safeguard after the last good import.
        _event("complete", 30, app="Workday"), _event("roadblock", 5, "DENY", app="Workday"),
        # Failed after a good import.
        _event("complete", 20, app="BambooHR"), _event("complete", 2, "FAILURE", app="BambooHR"),
        # Started 8 hours ago and did not end.
        _event("complete", 10, app="AD agent"), _event("start", 8, app="AD agent"),
        # Last good import 3 days ago.
        _event("complete", 72, app="CSV import"),
        # Healthy: a good import 1 hour ago, after an earlier roadblock.
        _event("roadblock", 26, "DENY", app="Rippling"), _event("complete", 1, app="Rippling"),
        # A started import that is still in its first hours is not late.
        _event("complete", 12, app="Gusto"), _event("start", 1, app="Gusto"),
    ]
    issues = {i.subject: i for i in import_issues(events, NOW)}
    assert set(issues) == {"app Workday", "app BambooHR", "app AD agent", "app CSV import"}
    assert issues["app Workday"].code == "import_safeguard_stop"
    assert issues["app Workday"].item == "stopped 5 hours ago by an import safeguard; last successful import 30 hours ago"
    assert issues["app BambooHR"].code == "import_failed"
    assert issues["app AD agent"].code == "import_stale" and "did not end" in issues["app AD agent"].item
    assert issues["app CSV import"].code == "import_stale" and issues["app CSV import"].item == \
        "last successful import 3 days ago"
    assert all(i.people == () and i.severity is None for i in issues.values())  # the type's severity
    assert import_issues([], NOW) == []  # no import events: nothing to say


def test_end_of_access_uses_the_profile_time_zone():
    # A date: the end of that day where the person is.
    assert end_of_access("2026-11-14", "Australia/Sydney") == (datetime(2026, 11, 14, 13, 0), "Australia/Sydney")
    assert end_of_access("2026-11-14", None) == (datetime(2026, 11, 15, 0, 0), "UTC")
    assert end_of_access("2026-11-14", "Not/AZone") == (datetime(2026, 11, 15, 0, 0), "UTC")
    # A date and time: exact; without an offset, local time.
    assert end_of_access("2026-11-14T17:00:00-05:00", "Asia/Tokyo")[0] == datetime(2026, 11, 14, 22, 0)
    assert end_of_access("2026-11-14T17:00:00", "America/New_York")[0] == datetime(2026, 11, 14, 22, 0)
    assert end_of_access("", "UTC") is None and end_of_access("soon", "UTC") is None and end_of_access(None, None) is None


def test_termination_timing_rows():
    def person(pid: str, status: str, end: str | None, tz: str | None = None, changed: datetime | None = None) -> Person:
        attributes = {k: v for k, v in (("terminationDate", end), ("timezone", tz)) if v is not None}
        return Person(pid, pid, f"{pid}@acme.test", status, attributes, status_changed=changed)

    people = [
        person("late", "active", "2026-11-14", "Asia/Singapore"),  # ended 2026-11-14 16:00 UTC
        person("today", "active", "2026-11-16", "UTC"),  # the last day is today: fine
        person("grace", "active", "2026-11-16T09:00:00+00:00"),  # 3 hours ago, inside the 4-hour grace
        person("sydney", "deprovisioned", "2026-11-14", "Australia/Sydney", changed=datetime(2026, 11, 15, 7, 0)),
        person("ontime", "deprovisioned", "2026-11-14", "Europe/Berlin", changed=datetime(2026, 11, 14, 23, 30)),
        person("none", "active", None),  # no end date: not checked
    ]
    issues = {i.subject: i for i in termination_issues(people, "terminationDate", NOW)}
    assert set(issues) == {"late@acme.test", "sydney@acme.test"}
    late = issues["late@acme.test"]
    assert late.code == "active_after_termination" and late.people == ("late",)
    assert late.item == "end date 2026-11-14 (Asia/Singapore); still active 44 hours after it"
    sydney = issues["sydney@acme.test"]
    assert sydney.code == "termination_lag" and sydney.item == \
        "end date 2026-11-14 (Australia/Sydney); deactivated 18 hours after it"
    # Another attribute name, from the plugin setting.
    moved = [Person("x", "x", "x@acme.test", "active", {"endDate": "2026-11-01"})]
    assert [i.code for i in termination_issues(moved, "endDate", NOW)] == ["active_after_termination"]


def test_okta_reads_import_events_and_tolerates_no_system_log():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        path = request.url.path
        if path == "/api/v1/logs":
            seen.append(str(request.url.params.get("filter")))
            now = datetime.utcnow()
            return httpx.Response(200, json=[
                {"eventType": "system.import.roadblock", "published": (now - timedelta(hours=1)).isoformat() + "Z",
                 "outcome": {"result": "DENY"}, "target": [{"type": "AppInstance", "id": "0oa1", "displayName": "HR"}]},
            ])
        if path == "/api/v1/users":
            if "SUSPENDED" in str(request.url.params.get("filter", "")):
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[{"id": "00u1", "status": "ACTIVE", "profile": {
                "email": "ana@acme.test", "firstName": "Ana", "hrEnd": "2026-01-02", "timezone": "Europe/Paris"}}])
        return httpx.Response(200, json=[])

    okta = OktaConnector("https://acme.okta.test", "token", termination_attribute="hrEnd",
                         client=httpx.Client(transport=httpx.MockTransport(handler)))
    issues = okta.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
    assert seen == ['eventType sw "system.import"']
    assert {(i.code, i.subject) for i in issues} == {("import_safeguard_stop", "app HR"),
                                                    ("active_after_termination", "ana@acme.test")}

    def no_log(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/logs":
            return httpx.Response(403, json={"errorCode": "E0000006"})
        return handler(request)

    okta = OktaConnector("https://acme.okta.test", "token", termination_attribute="hrEnd",
                         client=httpx.Client(transport=httpx.MockTransport(no_log)))
    codes = [i.code for i in okta.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))]
    assert codes == ["active_after_termination"]  # the other checks stay


def test_the_hr_types_are_in_the_okta_catalog():
    for type_id, severity in (("import_safeguard_stop", "high"), ("import_failed", "high"), ("import_stale", "medium"),
                              ("active_after_termination", "high"), ("termination_lag", "medium")):
        found = get_type(type_id)
        assert found is not None and found.severity == severity and found.fix


def test_okta_flags_apps_where_deactivation_is_off():
    """S10: Provisioning > To App > Deactivate Users (Application Features API)."""
    features = {
        "0oa-google": [{"name": "USER_PROVISIONING", "status": "ENABLED", "capabilities": {
            "update": {"lifecycleDeactivate": {"status": "DISABLED"}}}}],
        "0oa-slack": [{"name": "USER_PROVISIONING", "status": "ENABLED", "capabilities": {
            "update": {"lifecycleDeactivate": {"status": "ENABLED"}}}}],
        "0oa-zoom": [{"name": "USER_PROVISIONING", "status": "DISABLED"}],  # Okta does not provision it
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # read-only
        path = request.url.path
        if path == "/api/v1/apps":
            return httpx.Response(200, json=[
                {"id": "0oa-google", "name": "google", "label": "Google Workspace"},
                {"id": "0oa-slack", "name": "slack", "label": "Slack"},
                {"id": "0oa-zoom", "name": "zoomus", "label": "Zoom"},
                {"id": "0oa-office", "name": "office365", "label": "Microsoft 365"},  # no provisioning: 400
                {"id": "0oa-custom", "name": "acme_saml", "label": "Wiki"},  # no features API: not read
            ])
        if path.endswith("/features"):
            app_id = path.split("/")[4]
            assert app_id != "0oa-custom"
            if app_id in features:
                return httpx.Response(200, json=features[app_id])
            return httpx.Response(400, json={"errorCode": "E0000001"})
        if path == "/api/v1/users":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

    okta = OktaConnector("https://acme.okta.test", "token", client=httpx.Client(transport=httpx.MockTransport(handler)))
    issues = [i for i in okta.config_issues(ConfigAuditContext(attributes=frozenset(), groups=frozenset()))
              if i.code == "app_deactivation_off"]
    assert [(i.subject, i.item) for i in issues] == [
        ("app Google Workspace", "Okta provisions users to the app, but Deactivate Users is off")]
    assert get_type("app_deactivation_off").severity == "high"
