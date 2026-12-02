"""Minimal extension hook for optional packages (e.g. private Team/Enterprise builds).

An installed distribution can advertise an entry point under the
``muster.extensions`` group. Each entry point resolves to a callable accepting
the ``FastAPI`` app (and optionally returning a dict of capability flags or
an object with ``register(app)`` / ``capabilities``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

if TYPE_CHECKING:
    from .config import Settings

DirectoryAggregator = Callable[[dict[str, Any], "Settings"], Any]

log = logging.getLogger("muster.extensions")

ENTRY_POINT_GROUP = "muster.extensions"

_registered_features: dict[str, bool] = {}
_registered_edition: str | None = None
_hooks: list[Callable[[FastAPI], Any]] = []
_directory_aggregator: DirectoryAggregator | None = None


def register_hook(hook: Callable[[FastAPI], Any]) -> None:
    """Programmatically register an extension hook before app creation."""
    if hook not in _hooks:
        _hooks.append(hook)


def register_directory_aggregator(aggregator: DirectoryAggregator) -> None:
    """Register an extension aggregator that merges multiple Directory instances."""
    global _directory_aggregator
    _directory_aggregator = aggregator


def directory_aggregator() -> DirectoryAggregator | None:
    """Return the registered multi-IdP directory aggregator, if any."""
    return _directory_aggregator


def register_capabilities(features: dict[str, bool], *, edition: str | None = None) -> None:
    """Merge extension-provided capability flags into ``/api/v1/capabilities``."""
    global _registered_edition
    _registered_features.update({k: bool(v) for k, v in features.items()})
    if edition:
        _registered_edition = edition


def extension_features() -> dict[str, bool]:
    """Return capability flags contributed by loaded extensions."""
    return dict(_registered_features)


def extension_edition() -> str | None:
    """Return an edition override contributed by an extension, if any."""
    return _registered_edition


def reset_extensions() -> None:
    """Clear registered extension state (intended for tests)."""
    global _registered_edition, _directory_aggregator
    _registered_features.clear()
    _registered_edition = None
    _hooks.clear()
    _directory_aggregator = None


def _apply_extension(app: FastAPI, ext: Any, name: str) -> None:
    if hasattr(ext, "register") and callable(ext.register):
        result = ext.register(app)
    elif callable(ext):
        result = ext(app)
    else:
        log.warning("extension %s is not callable and has no register(app) method", name)
        return

    if isinstance(result, dict):
        register_capabilities(result)
    elif hasattr(ext, "capabilities") and isinstance(ext.capabilities, dict):
        register_capabilities(ext.capabilities, edition=getattr(ext, "edition", None))


def register_extensions(app: FastAPI) -> None:
    """Discover and mount any installed ``muster.extensions`` entry points."""
    for hook in list(_hooks):
        _apply_extension(app, hook, getattr(hook, "__name__", repr(hook)))

    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            loaded = ep.load()
            _apply_extension(app, loaded, ep.name)
            log.info("loaded extension %s", ep.name)
        except Exception:
            log.exception("failed to load extension %s", ep.name)
