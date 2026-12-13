from __future__ import annotations

import json

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from muster.connectors.base import ConnectorError, Person
from muster.connectors.gcp import GcpConnector
from muster.connectors.google_auth import GoogleTokenProvider
from muster.connectors.okta import OktaConnector
from muster.connectors.slack import SlackConnector, SlackPlugin
from muster.connectors.workspace import WorkspaceConnector
from muster.spec import GrantTarget


def client_for(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_okta_reads_people_groups_and_push_state():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/users":
            return httpx.Response(200, json=[{
                "id": "u1",
                "status": "ACTIVE",
                "profile": {"firstName": "Nyota", "lastName": "Uhura", "email": "uhura@acme.test",
                            "department": "Eng", "jobLevel": "L4", "region": "us"},
            }])
        if path == "/api/v1/groups":
            return httpx.Response(200, json=[{"id": "g1"}])
        # S7: users with an admin role, and the role (read-only).
        if path == "/api/v1/iam/assignees/users":
            return httpx.Response(200, json=[{"id": "u1", "orn": "orn:okta:directory:00o1:users:u1"}])
        if path == "/api/v1/users/u1/roles":
            return httpx.Response(200, json=[{"type": "SUPER_ADMIN", "label": "Super Administrator"}])
        if path == "/api/v1/groups/g1/users":
            return httpx.Response(200, json=[{"id": "u1"}, {"id": "u2"}])
        if path == "/api/v1/apps/app1/group-push/mappings":
            return httpx.Response(200, json=[{
                "status": "ERROR", "lastUpdated": "2026-11-01T00:00:00Z",
            }])
        raise AssertionError(f"unexpected Okta call: {path}")

    okta = OktaConnector("https://acme.okta.test", "token", "app1", client=client_for(handler))
    people = okta.people()
    assert [p.id for p in people] == ["u1"]
    assert people[0].name == "Nyota Uhura"
    assert people[0].status == "active"
    assert people[0].attributes["jobLevel"] == "L4"
    assert people[0].privilege == "Super Administrator"

    assert okta.idp_group("eng@acme.test") == {"u1", "u2"}
    mapping = okta.push_mapping("eng@acme.test")
    assert mapping.status == "drift"
    assert mapping.note  # a reactivation does not replay missed changes


def test_okta_follows_link_pagination():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("after") == "page2":
            return httpx.Response(200, json=[{"id": "u2", "status": "ACTIVE", "profile": {}}])
        return httpx.Response(
            200,
            json=[{"id": "u1", "status": "ACTIVE", "profile": {}}],
            headers={"Link": '<https://acme.okta.test/api/v1/users?after=page2>; rel="next"'},
        )

    okta = OktaConnector("https://acme.okta.test", "token", client=client_for(handler))
    assert [p.id for p in okta.people()] == ["u1", "u2"]


def test_workspace_group_members_and_missing_group():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/missing@acme.test/members"):
            return httpx.Response(404)
        body = {"members": [{"email": "Maya@Acme.test"}]}
        if request.url.params.get("pageToken") == "p2":
            body = {"members": [{"email": "dan@acme.test"}]}
        else:
            body["nextPageToken"] = "p2"
        return httpx.Response(200, json=body)

    workspace = WorkspaceConnector(lambda: "tok", "acme.test", client=client_for(handler))
    assert workspace.group_members("eng") == {"maya@acme.test", "dan@acme.test"}
    assert workspace.group_members("missing") == set()
    assert workspace.group_email("eng") == "eng@acme.test"


def test_gcp_reads_bindings_without_writing():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        assert request.url.path == "/v1/projects/acme-prod:getIamPolicy"
        return httpx.Response(200, json={"bindings": [
            {"role": "roles/editor", "members": ["group:eng@acme.test", "user:x@acme.test"]},
        ]})

    gcp = GcpConnector(lambda: "tok", client=client_for(handler))
    assert "group:eng@acme.test" in gcp.binding_members("projects/acme-prod", "roles/editor")
    assert "group:eng@acme.test" not in gcp.binding_members("projects/acme-prod", "roles/owner")
    assert calls and set(calls) == {"POST"}  # getIamPolicy reads via POST; nothing is mutated


def _slack_users(*members: dict) -> httpx.Response:
    return httpx.Response(200, json={
        "ok": True,
        "members": list(members),
        "response_metadata": {"next_cursor": ""},
    })


def test_slack_seat_check_uses_the_web_api_on_any_plan():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/users.list"
        return _slack_users(
            {"id": "U1", "deleted": False, "profile": {"email": "Maya@Acme.test"}},
            {"id": "U2", "deleted": False, "profile": {"email": "sam@acme.test"}},
        )

    slack = SlackConnector("xoxb-token", client=client_for(handler))
    assert slack.find_user("maya@acme.test")["id"] == "U1"
    assert slack.find_user("nobody@acme.test") is None
    assert slack.scim_available() is False  # no SCIM token configured, no probe


def test_slack_web_api_errors_are_loud():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})

    with pytest.raises(ConnectorError, match="rejected the bot token"):
        SlackConnector("bad", client=client_for(handler)).users()


def test_slack_missing_scope_names_the_scope():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "ok": False, "error": "missing_scope", "needed": "users:read.email",
        })

    with pytest.raises(ConnectorError, match="users:read.email"):
        SlackConnector("token", client=client_for(handler)).users()


def test_slack_scim_availability_is_reported_not_guessed():
    def unavailable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "plan does not include SCIM"})

    slack = SlackConnector("token", scim_token="scim-token", client=client_for(unavailable))
    assert slack.scim_available() is False


def test_slack_scim_group_members():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/scim/v2/Users":
            return httpx.Response(200, json={"Resources": []})
        if request.url.path == "/scim/v2/Groups":
            return httpx.Response(200, json={"Resources": [{"id": "g1"}]})
        if request.url.path == "/scim/v2/Groups/g1":
            return httpx.Response(200, json={"members": [
                {"value": "Maya@acme.test"}, {"value": "dan@acme.test"},
            ]})
        raise AssertionError(request.url.path)

    slack = SlackConnector("token", scim_token="scim-token", client=client_for(handler))
    assert slack.scim_available() is True
    assert slack.group_members("eng") == {"maya@acme.test", "dan@acme.test"}


def _slack_plugin(handler, **kwargs) -> SlackPlugin:
    return SlackPlugin(SlackConnector("xoxb-token", client=client_for(handler), **kwargs))


def _person() -> Person:
    return Person("u-uhura", "Nyota Uhura", "maya@acme.test", "active", {})


def test_slack_plugin_degrades_to_seat_verification_without_scim():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/users.list"
        return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["app_presence"].status == "ok"
    assert stages["evidence"].status == "unk"  # coverage gap, not a drift


def test_slack_plugin_seat_path_never_touches_scim():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})

    _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea", path="seat"), _person()
    )
    assert calls == ["/api/users.list"]


def test_slack_group_path_is_unverifiable_without_scim():
    def handler(request: httpx.Request) -> httpx.Response:
        return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea", path="group"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["scim"].status == "unk"


def test_slack_plugin_reports_a_missing_or_deactivated_seat():
    def missing(request: httpx.Request) -> httpx.Response:
        return _slack_users()

    def deactivated(request: httpx.Request) -> httpx.Response:
        return _slack_users({"id": "U1", "deleted": True,
                             "profile": {"email": "maya@acme.test"}})

    for handler in (missing, deactivated):
        observation = _slack_plugin(handler).observe(
            GrantTarget(app="slack", group="sales-emea"), _person()
        )
        assert observation.stages[0].status == "drift"
        assert observation.actual == "missing"


def test_slack_user_groups_are_read_with_a_bot_token():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users(
                {"id": "U1", "profile": {"email": "Maya@acme.test"}},
                {"id": "U2", "profile": {"email": "dan@acme.test"}},
            )
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={"ok": True, "usergroups": [
                {
                    "id": "S1", "handle": "sales-emea", "name": "Sales EMEA",
                    "auto_type": None, "is_usergroup": True, "users": ["U1", "U2"],
                },
            ]})
        raise AssertionError(request.url.path)

    slack = SlackConnector("xoxb-token", client=client_for(handler))
    assert slack.user_group_members("sales-emea") == {"maya@acme.test", "dan@acme.test"}
    assert slack.user_group_members("@sales-emea") == {"maya@acme.test", "dan@acme.test"}
    assert slack.user_group_members("nope") is None


def test_slack_user_group_lookup_ignores_built_in_groups():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={"ok": True, "usergroups": [
                {"id": "S0", "handle": "admins", "name": "Admins",
                 "auto_type": "admin", "users": ["U1"]},
            ]})
        raise AssertionError(request.url.path)

    slack = SlackConnector("xoxb-token", client=client_for(handler))
    assert slack.find_user_group("admins") is None


def test_slack_usergroup_path_verifies_membership_without_scim():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={"ok": True, "usergroups": [
                {"id": "S1", "handle": "sales-emea", "name": "Sales EMEA",
                 "auto_type": None, "users": ["U1"]},
            ]})
        raise AssertionError(request.url.path)

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea", path="usergroup"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["usergroup"].status == "ok"
    assert stages["usergroup"].name == "Slack user group"
    assert observation.actual == "present"


def test_slack_usergroup_path_reports_membership_drift():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={"ok": True, "usergroups": [
                {"id": "S1", "handle": "sales-emea", "name": "Sales EMEA",
                 "auto_type": None, "users": []},
            ]})
        raise AssertionError(request.url.path)

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea", path="usergroup"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["usergroup"].status == "drift"
    assert observation.actual == "missing"


def test_slack_usergroup_path_is_a_coverage_gap_without_the_scope():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={
                "ok": False, "error": "missing_scope", "needed": "usergroups:read",
            })
        raise AssertionError(request.url.path)

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="sales-emea", path="usergroup"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["usergroup"].status == "unk"
    assert "usergroups:read" in stages["usergroup"].detail
    assert observation.actual == "unknown"


def test_slack_usergroup_path_points_idp_groups_at_scim():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/users.list":
            return _slack_users({"id": "U1", "profile": {"email": "maya@acme.test"}})
        if request.url.path == "/api/usergroups.list":
            return httpx.Response(200, json={"ok": True, "usergroups": []})
        raise AssertionError(request.url.path)

    observation = _slack_plugin(handler).observe(
        GrantTarget(app="slack", group="eng-platform", path="usergroup"), _person()
    )
    stages = {stage.kind: stage for stage in observation.stages}
    assert stages["usergroup"].status == "unk"
    assert "path: group" in stages["usergroup"].note
    assert observation.actual == "unknown"


def _service_account_file(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    path = tmp_path / "sa.json"
    path.write_text(json.dumps({
        "client_email": "svc@acme.iam.gserviceaccount.com",
        "private_key": pem,
        "private_key_id": "kid",
        "token_uri": "https://oauth2.googleapis.com/token",
    }), encoding="utf-8")
    return path


def test_google_assertion_claims_and_token_uri_is_google_only(tmp_path):
    """#39: the RFC 7523 claims are right, and the signed assertion goes only to Google."""
    import jwt as pyjwt

    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})

    path = _service_account_file(tmp_path)
    GoogleTokenProvider(str(path), client=client_for(handler))()
    form = dict(item.split("=", 1) for item in sent[0].read().decode().split("&"))
    claims = pyjwt.decode(form["assertion"], options={"verify_signature": False})  # only reading our own claims
    assert sent[0].url.host == "oauth2.googleapis.com"
    assert claims["aud"] == "https://oauth2.googleapis.com/token"
    assert claims["iss"] == "svc@acme.iam.gserviceaccount.com"
    assert 0 < claims["exp"] - claims["iat"] <= 3600

    info = json.loads(path.read_text(encoding="utf-8"))
    for bad in ("https://attacker.example/token", "http://oauth2.googleapis.com/token",
                "https://oauth2.googleapis.com.attacker.example/token", "https://oauth2.googleapis.com:8443/token"):
        with pytest.raises(ValueError):
            GoogleTokenProvider(info={**info, "token_uri": bad}, client=client_for(handler))
    assert GoogleTokenProvider(info={k: v for k, v in info.items() if k != "token_uri"},
                               client=client_for(handler))._info["token_uri"] == "https://oauth2.googleapis.com/token"


def test_google_jwt_bearer_flow_caches_the_access_token(tmp_path):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"access_token": "ya29.test", "expires_in": 3600})

    provider = GoogleTokenProvider(
        str(_service_account_file(tmp_path)), client=client_for(handler)
    )
    assert provider() == "ya29.test"
    assert provider() == "ya29.test"
    assert len(requests) == 1
    assert "jwt-bearer" in requests[0].read().decode()


def test_google_jwt_bearer_flow_surfaces_auth_failures(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_grant"})

    provider = GoogleTokenProvider(
        str(_service_account_file(tmp_path)), client=client_for(handler)
    )
    with pytest.raises(httpx.HTTPStatusError):
        provider()


def test_okta_refused_admin_read_is_not_reported_as_no_admins():
    """#46: a 403 on the admin-role read records why, instead of a silent empty list."""
    from muster.connectors.plugin import PrivilegeRead
    from muster.identity import privilege_unread_issues

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/users":
            return httpx.Response(200, json=[{"id": "u1", "status": "ACTIVE", "profile": {"email": "a@acme.test"}}])
        if request.url.path == "/api/v1/iam/assignees/users":
            return httpx.Response(403, json={"errorCode": "E0000006",
                                             "errorSummary": "You do not have permission to perform the requested action"})
        raise AssertionError(request.url.path)

    okta = OktaConnector("https://acme.okta.test", "token", client=client_for(handler))
    assert isinstance(okta, PrivilegeRead)
    assert okta.privilege_unread() is None  # nothing read yet
    people = okta.people()
    assert people[0].privilege is None
    reason = okta.privilege_unread()
    assert reason == ("GET /api/v1/iam/assignees/users: HTTP 403 "
                      "(You do not have permission to perform the requested action)")

    class World:
        def privilege_reads(self):
            return [("okta", okta)]

    [(plugin_id, issue)] = privilege_unread_issues(World())
    assert plugin_id == "okta" and issue.code == "admin_role_not_read" and issue.app == "idp"
    assert issue.item == reason and "token" not in (issue.raw or "")


def test_okta_admin_read_that_works_reports_nothing():
    from muster.identity import privilege_unread_issues

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/users":
            return httpx.Response(200, json=[])
        if request.url.path == "/api/v1/iam/assignees/users":
            return httpx.Response(200, json=[])
        raise AssertionError(request.url.path)

    okta = OktaConnector("https://acme.okta.test", "token", client=client_for(handler))
    okta.people()
    assert okta.privilege_unread() is None

    class World:
        def privilege_reads(self):
            return [("okta", okta)]

    assert privilege_unread_issues(World()) == []
    assert privilege_unread_issues(object()) == []  # a world without the capability


def test_admin_role_not_read_is_a_core_check_that_is_shown():
    """#46: the core reports it, so the Tests page never hides it as "nothing installed reports it"."""
    from muster.finding_types import CORE_USES, catalog

    assert "admin_role_not_read" in CORE_USES and "admin_role_not_read" in catalog()
    assert len(catalog()["admin_role_not_read"].short) <= 40


def test_okta_admin_roles_read_the_real_iam_response_shape():
    """Okta answers /api/v1/iam/assignees/users with {"value": [...]} and a body link to the next page."""
    def handler(request: httpx.Request) -> httpx.Response:
        path, after = request.url.path, request.url.params.get("after")
        if path == "/api/v1/users":
            return httpx.Response(200, json=[{"id": "u1", "status": "ACTIVE", "profile": {"email": "a@acme.test"}},
                                             {"id": "u2", "status": "ACTIVE", "profile": {"email": "b@acme.test"}}])
        if path == "/api/v1/iam/assignees/users" and not after:
            return httpx.Response(200, json={"value": [{"id": "u1", "orn": "orn:okta:u1", "_links": {}}],
                                             "_links": {"next": {"href": "https://acme.okta.test/api/v1/iam/assignees/users?after=u1"}}})
        if path == "/api/v1/iam/assignees/users":
            return httpx.Response(200, json={"value": [{"id": "u2", "orn": "orn:okta:u2", "_links": {}}], "_links": {}})
        if path in ("/api/v1/users/u1/roles", "/api/v1/users/u2/roles"):
            return httpx.Response(200, json=[{"type": "ORG_ADMIN", "label": "Organization Administrator"}])
        raise AssertionError(path)

    okta = OktaConnector("https://acme.okta.test", "token", client=client_for(handler))
    people = {p.id: p for p in okta.people()}
    assert people["u1"].privilege == people["u2"].privilege == "Organization Administrator"
    assert okta.privilege_unread() is None
