from __future__ import annotations

from ..config import settings as _settings
from .base import ConnectorError, Observation, Person, PushMapping, Stage, World
from .demo_data import DemoDataPlugin, DemoDataWorld
from .plugin import (
    ENTRY_POINT_GROUP,
    CompositeWorld,
    PluginSpec,
    build_world,
    collect_status_sources,
    discover_plugins,
    prefill_settings,
    selected_ids,
)

# Connector settings are declared by the plugins, not the core (v0.56.0).
prefill_settings(_settings)

__all__ = [
    "ConnectorError",
    "CompositeWorld",
    "ENTRY_POINT_GROUP",
    "DemoDataPlugin",
    "DemoDataWorld",
    "Observation",
    "Person",
    "PluginSpec",
    "PushMapping",
    "Stage",
    "World",
    "build_world",
    "collect_status_sources",
    "discover_plugins",
    "selected_ids",
]
