"""Tests for #46 Multi-IdP Core plumbing."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

import pytest
from sqlalchemy import delete, select

from muster import connector_store, extensions, inventory, staleness
from muster.capabilities import features_dict
from muster.config import settings
from muster.connectors import ConnectorError, build_world
from muster.connectors import plugin as plugin_mod
from muster.connectors.base import Person
from muster.connectors.plugin import DIRECTORY, PluginSpec, TestCheck, TestReadResult
from muster.db import get_session_factory
from muster.directory import refresh_directory
from muster.models import ConnectorConfig, DirectoryAccount, Watermark


class _FakeIdp:
    def __init__(self, source_name: str, people: list[Person]) -> None:
        self._source_name = source_name
        self._people = people

    def directory_source(self) -> str:
        return self._source_name

    def people(self) -> list[Person]:
        return list(self._people)

    def idp_group(self, group: str) -> set[str]:
        return set()

    def push_mapping(self, group: str, app: str | None = None):
        raise NotImplementedError

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        return "active"

    def observe(self, target, person: Person):
        raise NotImplementedError

    def test_read(self, _ctx) -> TestReadResult:
        return TestReadResult(checks=(TestCheck("ok", "ok", "ok"),))


class _MergedDir:
    def __init__(self, dirs: dict[str, object]) -> None:
        self._dirs = dirs

    def directory_source(self) -> str:
        return "multi"

    def people(self) -> list[Person]:
        out: list[Person] = []
        for pid, d in self._dirs.items():
            for p in d.people():  # type: ignore[attr-defined]
                out.append(Person(
                    id=p.id, name=p.name, email=p.email, status=p.status,
                    attributes=p.attributes, source_idp=p.source_idp or pid,
                ))
        return out

    def idp_group(self, group: str) -> set[str]:
        return set()

    def push_mapping(self, group: str, app: str | None = None):
        raise NotImplementedError

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        return "active"


@pytest.fixture(autouse=True)
def _reset_ext() -> Iterator[None]:
    extensions.reset_extensions()
    yield
    extensions.reset_extensions()


def test_capabilities_multi_idp_flag() -> None:
    assert features_dict()["multi_idp"] is False
    extensions.register_directory_aggregator(lambda dirs, _s: _MergedDir(dirs))  # type: ignore[arg-type]
    assert features_dict()["multi_idp"] is True


def test_build_world_guards_and_aggregates_multiple_directories(monkeypatch: pytest.MonkeyPatch) -> None:
    idp_a = PluginSpec(
        id="idp_a",
        provides=frozenset({DIRECTORY}),
        factory=lambda _s, _c: _FakeIdp("idp_a", [Person("1", "Alice", "alice@acme.test", "active", {})]),
    )
    idp_b = PluginSpec(
        id="idp_b",
        provides=frozenset({DIRECTORY}),
        factory=lambda _s, _c: _FakeIdp("idp_b", [Person("2", "Bob", "bob@acme.test", "active", {})]),
    )
    monkeypatch.setattr(plugin_mod, "discover_plugins", lambda: {"idp_a": idp_a, "idp_b": idp_b})

    cfg = settings.model_copy(update={"plugins": "idp_a,idp_b"})
    with pytest.raises(ConnectorError, match="Muster Team"):
        build_world(cfg)

    extensions.register_directory_aggregator(lambda dirs, _s: _MergedDir(dirs))  # type: ignore[arg-type]
    world = build_world(cfg)
    people = world.people()
    assert [(p.email, p.source_idp) for p in people] == [
        ("alice@acme.test", "idp_a"),
        ("bob@acme.test", "idp_b"),
    ]


def test_connector_store_409_when_enabling_second_directory_in_core(client, monkeypatch: pytest.MonkeyPatch) -> None:
    idp_a = PluginSpec(
        id="idp_a",
        provides=frozenset({DIRECTORY}),
        factory=lambda _s, _c: _FakeIdp("idp_a", []),
    )
    idp_b = PluginSpec(
        id="idp_b",
        provides=frozenset({DIRECTORY}),
        factory=lambda _s, _c: _FakeIdp("idp_b", []),
    )
    plugins = {**plugin_mod.discover_plugins(), "idp_a": idp_a, "idp_b": idp_b}
    for mod in (plugin_mod, connector_store, inventory, staleness):
        monkeypatch.setattr(mod, "discover_plugins", lambda: plugins)
    monkeypatch.setattr(settings, "connectors", "none")
    monkeypatch.setattr(settings, "plugins", "idp_a")

    try:
        resp_list = client.get("/api/v1/connectors")
        assert resp_resp_ok(resp_list)
        by_id = {c["id"]: c for c in resp_list.json()["connectors"]}
        assert by_id["okta"]["provides_directory"] is True
        assert by_id["gcp"]["provides_directory"] is False

        conflict = client.put("/api/v1/connectors/idp_b/config", json={"enabled": True})
        assert conflict.status_code == 409
        assert "Muster Team" in conflict.json()["detail"]

        extensions.register_directory_aggregator(lambda dirs, _s: _MergedDir(dirs))  # type: ignore[arg-type]
        allowed = client.put("/api/v1/connectors/idp_b/config", json={"enabled": True})
        assert allowed.status_code == 200 and allowed.json()["saved"] is True
    finally:
        session = get_session_factory()()
        session.execute(delete(ConnectorConfig).where(ConnectorConfig.plugin_id.in_(("idp_a", "idp_b"))))
        session.execute(delete(Watermark).where(Watermark.key == connector_store.VERSION_KEY))
        session.commit()
        session.close()


def resp_resp_ok(resp) -> bool:
    return resp.status_code == 200


def test_refresh_directory_persists_source_idp_and_exposes_in_api(client) -> None:
    from types import SimpleNamespace

    class _AppProbe:
        def accounts(self):
            return [SimpleNamespace(
                app="slack", external_id="U1", email="alice@acme.test",
                name="Alice", status="active", raw=None, attributes=(), groups=None,
            )]

    class _World:
        def directory_source(self) -> str:
            return "multi"

        def people(self) -> list[Person]:
            return [
                Person("1", "Alice", "alice@acme.test", "active", {}, source_idp="okta"),
                Person("2", "Bob", "bob@acme.test", "active", {}),
            ]

        def account_sources(self):
            return [("slack", _AppProbe())]

    session = get_session_factory()()
    try:
        refresh_directory(session, _World(), settings.tenant, now=datetime(2026, 12, 2, 12, 0))  # type: ignore[arg-type]
        session.commit()

        rows = list(session.scalars(select(DirectoryAccount).where(DirectoryAccount.tenant == settings.tenant)))
        by_ext = {(r.app, r.external_id): r for r in rows}
        assert by_ext[("idp", "1")].source_idp == "okta"
        assert by_ext[("idp", "2")].source_idp == "multi"
        assert by_ext[("slack", "U1")].source_idp is None

        people_resp = client.get("/api/v1/people").json()
        alice = next(p for p in people_resp["people"] if p["email"] == "alice@acme.test")
        idp_acc = next(a for a in alice["accounts"] if a["app"] == "idp")
        slack_acc = next(a for a in alice["accounts"] if a["app"] == "slack")
        assert idp_acc["source_idp"] == "okta"
        assert "source_idp" not in slack_acc

        detail_resp = client.get("/api/v1/people/detail", params={"key": "alice@acme.test"}).json()
        idp_tool = next(t for t in detail_resp["tools"] if t["app"] == "idp")
        assert idp_tool["source_idp"] == "okta"
    finally:
        session.execute(delete(DirectoryAccount).where(DirectoryAccount.tenant == settings.tenant))
        session.execute(delete(Watermark).where(Watermark.key.like("accounts:%")))
        session.commit()
        session.close()
