from __future__ import annotations

import pytest

from muster.config import Settings
from muster.connectors import (
    CompositeWorld,
    ConnectorError,
    build_world,
    discover_plugins,
    selected_ids,
)
from muster.connectors.plugin import DIRECTORY, PluginSpec


def test_demo_data_preset_builds_a_composite_world():
    world = build_world(Settings(connectors="demo_data"))
    assert isinstance(world, CompositeWorld)
    assert world.supported_apps() == {"workspace", "slack", "gcp"}
    assert len(world.people()) == 14
    assert "u-geordi" in world.idp_group("eng-platform")


def test_explicit_plugins_beat_the_preset():
    assert selected_ids(Settings(connectors="demo_data", plugins="okta,slack")) == ["okta", "slack"]
    assert selected_ids(Settings(connectors="demo_data", plugins="")) == ["demo_data"]
    assert selected_ids(Settings(connectors="live", plugins="")) == [
        "okta", "workspace", "gcp", "slack",
    ]


def test_unknown_plugin_lists_what_is_available():
    with pytest.raises(ConnectorError) as excinfo:
        build_world(Settings(plugins="jamf"))
    message = str(excinfo.value)
    assert "jamf" in message
    assert "okta" in message and "demo_data" in message


def test_missing_credentials_name_the_plugin_and_variables():
    with pytest.raises(ConnectorError) as excinfo:
        build_world(Settings(
            plugins="okta", okta_org_url="", okta_token="",
        ))
    message = str(excinfo.value)
    assert "okta" in message
    assert "MUSTER_OKTA_ORG_URL" in message and "MUSTER_OKTA_TOKEN" in message


def test_plugin_dependencies_are_resolved_or_reported():
    with pytest.raises(ConnectorError) as excinfo:
        build_world(Settings(
            plugins="okta,gcp",
            okta_org_url="https://acme.okta.test",
            okta_token="token",
            google_service_account_file="sa.json",
        ))
    assert "group_directory" in str(excinfo.value)


def test_two_plugins_cannot_own_the_same_capability():
    with pytest.raises(ConnectorError) as excinfo:
        build_world(Settings(
            plugins="demo_data,okta",
            okta_org_url="https://acme.okta.test",
            okta_token="token",
        ))
    message = str(excinfo.value)
    assert "directory" in message and "Muster Team" in message


def test_partial_selection_limits_the_supported_apps():
    world = build_world(Settings(
        plugins="okta,slack",
        okta_org_url="https://acme.okta.test",
        okta_token="token",
        slack_token="token",
    ))
    assert world.supported_apps() == {"slack"}


def test_observing_an_uncovered_app_fails_loudly():
    world = build_world(Settings(plugins="demo_data"))
    from muster.spec import GrantTarget

    target = GrantTarget(app="github", path="group", group="eng")
    with pytest.raises(ConnectorError) as excinfo:
        world.observe(target, "u-geordi")
    assert "github" in str(excinfo.value)


class _AcmeProbe:
    def observe(self, target, person):
        from muster.connectors import Observation, Stage

        return Observation(
            stages=(Stage("app_state", "App state", "ok", "acme ok", "test"),),
            expected="present", actual="present",
        )


class _EntryPoint:
    name = "acme"

    def load(self):
        return PluginSpec(
            id="acme",
            provides=frozenset({"app:acme"}),
            description="test-only plugin",
            factory=lambda settings, capabilities: _AcmeProbe(),
        )


def test_entry_points_extend_the_registry(monkeypatch):
    monkeypatch.setattr(
        "muster.connectors.plugin.metadata.entry_points",
        lambda group: [_EntryPoint()] if group else [],
    )
    plugins = discover_plugins()
    assert "acme" in plugins

    world = build_world(Settings(plugins="demo_data,acme"))
    assert "acme" in world.supported_apps()


def test_duplicate_entry_point_id_is_rejected(monkeypatch):
    class _DuplicateEntryPoint:
        name = "demo_data"

        def load(self):
            return PluginSpec(id="demo_data", provides=frozenset({DIRECTORY}))

    monkeypatch.setattr(
        "muster.connectors.plugin.metadata.entry_points",
        lambda group: [_DuplicateEntryPoint()] if group else [],
    )
    with pytest.raises(ConnectorError):
        discover_plugins()
