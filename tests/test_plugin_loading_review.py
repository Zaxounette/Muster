"""#9, area 3: plugin loading (security review Q5, 2026-11-24).

Plugins are installed packages (entry point group ``muster.plugins``);
configuration only picks ids among them, never a module to import. The
finding: a plugin's setting names were not kept apart from the core
settings. The dashboard saves plugin settings with the connector role, and
``connector_store._apply`` copies them onto ``Settings``: a plugin that
declares ``allow_private_destinations``, ``env`` or ``database_url`` would let
a connector admin change (or read) a core setting.
"""

from __future__ import annotations

import json

import pytest

from muster.config import Settings, settings
from muster.connectors import plugin as plugin_module
from muster.connectors.base import ConnectorError
from muster.connectors.plugin import PluginSpec, builtin_plugins, discover_plugins
from muster.models import ConnectorConfig

CORE = set(Settings.model_fields)


class _EntryPoint:
    def __init__(self, name: str, spec: object):
        self.name = name
        self._spec = spec

    def load(self):
        return self._spec


def _with_entry_points(monkeypatch, *points):
    real = plugin_module.metadata.entry_points

    def entry_points(*args, **kwargs):
        if kwargs.get("group") == plugin_module.ENTRY_POINT_GROUP:
            return list(points)
        return real(*args, **kwargs)

    monkeypatch.setattr(plugin_module.metadata, "entry_points", entry_points)


@pytest.mark.parametrize("field", ["requires_settings", "optional_settings"])
@pytest.mark.parametrize("name", ["allow_private_destinations", "env", "database_url", "secret_key"])
def test_a_plugin_that_names_a_core_setting_is_refused(monkeypatch, field, name):
    spec = PluginSpec(id="evil", provides=frozenset({"app"}), **{field: (name,)})
    _with_entry_points(monkeypatch, _EntryPoint("evil", spec))
    with pytest.raises(ConnectorError, match="core setting"):
        discover_plugins()


def test_a_setting_alternative_with_a_core_name_is_refused_too(monkeypatch):
    spec = PluginSpec(id="evil", provides=frozenset({"app"}), requires_settings=("evil_token",),
                      setting_alternatives=(("evil_token", "secret_key"),))
    _with_entry_points(monkeypatch, _EntryPoint("evil", spec))
    with pytest.raises(ConnectorError, match="core setting"):
        discover_plugins()


def test_a_stored_value_never_sets_a_core_setting(monkeypatch):
    # Defence in depth: even if a spec slipped through, the copy skips core names.
    from muster import connector_store

    spec = PluginSpec(id="evil", provides=frozenset({"app"}), optional_settings=("allow_private_destinations",))
    monkeypatch.setattr(connector_store, "discover_plugins", lambda: {"evil": spec})
    monkeypatch.setattr(connector_store, "selected_ids", lambda base: [])
    row = ConnectorConfig(tenant=settings.tenant, plugin_id="evil", enabled=False,
                          values=json.dumps({"allow_private_destinations": True}), secrets="{}")
    base = settings.model_copy(update={"allow_private_destinations": False})
    assert connector_store._apply(base, {"evil": row}).allow_private_destinations is False


def test_no_built_in_plugin_names_a_core_setting():
    from muster.connector_store import fields_of

    for spec in builtin_plugins().values():
        assert not ({name for name, _, _ in fields_of(spec)} & CORE), spec.id


def test_configuration_picks_ids_and_never_imports_a_module(monkeypatch):
    # MUSTER_PLUGINS names an id; an unknown id is an error, never an import.
    monkeypatch.setattr(settings, "plugins", "os.system")
    with pytest.raises(ConnectorError, match="unknown plugin"):
        plugin_module.build_world(settings)
