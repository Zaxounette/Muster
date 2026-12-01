"""Tests for C4 Okta SSO usage per app, including federation grants (#11)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx

from muster.connectors.base import Person
from muster.connectors.gcp import GcpConnector, GcpPlugin
from muster.connectors.okta import OktaConnector
from muster.connectors.plugin import CompositeWorld
from muster.evaluate import _usage_hop
from muster.spec import GrantTarget

NOW = datetime.now(UTC)


def _iso(days_ago: int) -> str:
    return (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _person(email: str) -> Person:
    return Person(email.split("@")[0], email, email, "active", {})


def _okta(
    *,
    apps: list[dict[str, object]],
    logs_by_filter: dict[str, tuple[int, list[dict[str, object]]]],
    push_apps: str = "",
    users: list[dict[str, object]] | None = None,
) -> tuple[OktaConnector, list[httpx.Request]]:
    seen_requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(request)
        if request.url.path == "/api/v1/users":
            return httpx.Response(200, json=users or [])
        if request.url.path == "/api/v1/apps":
            return httpx.Response(200, json=apps)
        if request.url.path == "/api/v1/logs":
            flt = request.url.params.get("filter", "")
            for key, (status, body) in logs_by_filter.items():
                if key in flt:
                    return httpx.Response(status, json=body)
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={})

    conn = OktaConnector(
        "https://acme.okta.com",
        "tok",
        push_apps=push_apps,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return conn, seen_requests


def test_okta_sso_usage_batches_per_app_and_picks_newest():
    conn, seen = _okta(
        apps=[{"id": "0oa-slack", "name": "slack", "label": "Slack"}],
        logs_by_filter={
            "0oa-slack": (200, [
                {
                    "eventType": "user.authentication.sso",
                    "published": _iso(10),
                    "actor": {"alternateId": "ana@acme.test"},
                    "target": [{"id": "0oa-slack"}],
                },
                {
                    "eventType": "user.authentication.sso",
                    "published": _iso(3),
                    "actor": {"alternateId": "ana@acme.test"},
                    "target": [{"id": "0oa-slack"}],
                },
            ]),
        },
    )
    target = GrantTarget(app="slack", group="eng", role="member", path="usergroup")
    ana = _person("ana@acme.test")
    bob = _person("bob@acme.test")

    used = conn.last_use(target, ana)
    assert used is not None and used.at is not None
    assert (NOW.replace(tzinfo=None) - used.at).days == 3
    assert "user.authentication.sso" in used.source
    assert json.loads(used.raw or "{}")["actor"]["alternateId"] == "ana@acme.test"

    unused = conn.last_use(target, bob)
    assert unused is not None and unused.at is None and unused.lookback_days == 90

    # Batching: only one /api/v1/logs query was issued for both users.
    log_calls = [r for r in seen if r.url.path == "/api/v1/logs"]
    assert len(log_calls) == 1

    # _usage_hop wording for bounded 90-day lookback.
    class _W:
        def last_use(self, t, pid):
            return unused if pid == "bob" else used

    hop_used = _usage_hop(_W(), target, "ana", 90)
    assert hop_used is not None and hop_used.status == "ok" and hop_used.detail == "last use 3 days ago"
    hop_unused = _usage_hop(_W(), target, "bob", 90)
    assert hop_unused is not None and hop_unused.status == "warn" and hop_unused.detail == "not used in 90 days"


def test_federation_grant_falls_back_to_okta_sso_in_composite_world():
    conn, _seen = _okta(
        apps=[{"id": "0oa-gcp-wf", "name": "oidc_client", "label": "Google Cloud Workforce"}],
        users=[{"id": "ana", "status": "ACTIVE", "profile": {"email": "ana@acme.test", "login": "ana@acme.test"}}],
        logs_by_filter={
            "0oa-gcp-wf": (200, [
                {
                    "eventType": "user.authentication.sso",
                    "published": _iso(2),
                    "actor": {"alternateId": "ana@acme.test"},
                    "target": [{"id": "0oa-gcp-wf"}],
                },
            ]),
        },
    )

    gcp_plugin = GcpPlugin(
        GcpConnector(lambda: "t", client=httpx.Client(transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={})
        ))),
        groups=None,
    )
    world = CompositeWorld(directory=conn, app_probes={"gcp": gcp_plugin})
    fed = GrantTarget(app="gcp", group="eng", role="roles/viewer", path="federation", scope="projects/p1")

    usage = world.last_use(fed, "ana")
    assert usage is not None and usage.at is not None
    assert (NOW.replace(tzinfo=None) - usage.at).days == 2
    assert "Okta SSO" in usage.source


def test_okta_sso_403_returns_none_without_error():
    conn, _seen = _okta(
        apps=[{"id": "0oa-slack", "name": "slack", "label": "Slack"}],
        logs_by_filter={"0oa-slack": (403, [])},
    )
    target = GrantTarget(app="slack", group="eng", role="member", path="usergroup")
    assert conn.last_use(target, _person("ana@acme.test")) is None
