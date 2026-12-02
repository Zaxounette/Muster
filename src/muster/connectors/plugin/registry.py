"""Plugin registry and the composed runtime world.

Everything vendor-specific lives behind a plugin. The core only knows the narrow
contracts in this module, so adding Microsoft Graph, Jamf, GitHub or an in-house
tool means adding a plugin, not editing the evaluator or the scheduler.

Built-in plugins are compiled in. Third-party plugins are discovered through the
``muster.plugins`` entry-point group, which keeps installation to a
normal ``pip install`` and leaves the core package free of vendor imports.

Plugins run in-process and are trusted code. Only install plugins you would run
as part of the service itself; an out-of-process sandbox is future work.
"""

from __future__ import annotations

from typing import Any

from ...config import Settings
from ...status import StatusSource
from ..base import ConnectorError, World
from .protocols import (
    CompositeWorld,
)
from .types import (
    DIRECTORY,
    ENTRY_POINT_GROUP,
    PluginSpec,
)


def builtin_plugins() -> dict[str, PluginSpec]:
    # Imported lazily so plugin modules can import this module for PluginSpec.
    from ..demo_data import PLUGIN as demo_data
    from ..gcp import PLUGIN as gcp
    from ..okta import PLUGIN as okta
    from ..slack import PLUGIN as slack
    from ..workspace import PLUGIN as workspace

    return {spec.id: spec for spec in (demo_data, okta, workspace, gcp, slack)}


def core_setting_names(spec: PluginSpec) -> list[str]:
    """The plugin's setting names that are core settings (Q5, #9): none is allowed."""
    names = set(spec.requires_settings) | set(spec.optional_settings) | set(spec.secret_settings)
    names |= set(spec.settings_defaults)
    names |= {alt for _, alt in spec.setting_alternatives}
    if spec.mapping and spec.mapping.setting:
        names.add(spec.mapping.setting)
    return sorted(names & set(Settings.model_fields))


def discover_plugins() -> dict[str, PluginSpec]:
    import muster.connectors.plugin as _plugin_pkg
    """Built-ins plus whatever is installed under the entry-point group."""
    plugins = builtin_plugins()
    for entry_point in _plugin_pkg.metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            spec = entry_point.load()
        except Exception as exc:
            raise ConnectorError(
                f"plugin entry point '{entry_point.name}' failed to load: {exc}"
            ) from exc
        if not isinstance(spec, PluginSpec):
            raise ConnectorError(
                f"plugin entry point '{entry_point.name}' must expose a PluginSpec"
            )
        taken = core_setting_names(spec)
        if taken:
            # Q5 (#9): the dashboard saves plugin settings with the connector
            # role; a core name would let that role change or read the core.
            raise ConnectorError(
                f"plugin '{spec.id}' names a core setting ({', '.join(taken)}); "
                "a plugin setting needs its own name, for example with the plugin id as a prefix"
            )
        if spec.id in plugins:
            raise ConnectorError(f"duplicate plugin id '{spec.id}'")
        plugins[spec.id] = spec
    return plugins


def selected_ids(settings: Settings) -> list[str]:
    import muster.connectors.plugin as _plugin_pkg
    explicit = [p.strip() for p in settings.plugins.split(",") if p.strip()]
    if explicit == ["none"]:
        return []
    if explicit:
        return explicit
    # MUSTER_CONNECTORS is the pre-plugin switch; keep it working.
    if settings.connectors == "demo_data":
        return ["demo_data"]
    if settings.connectors == "none":
        return []
    return [pid for pid, spec in _plugin_pkg.discover_plugins().items() if spec.live_preset]


def _check_settings(spec: PluginSpec, settings: Settings) -> None:
    alternatives = dict(spec.setting_alternatives)
    missing = [
        f"MUSTER_{name.upper()}"
        for name in spec.requires_settings
        if not plugin_setting(settings, name)
        and not (name in alternatives and plugin_setting(settings, alternatives[name]))
    ]
    if missing:
        raise ConnectorError(
            f"plugin '{spec.id}' requires: " + ", ".join(missing)
        )


def instantiate(
    specs: list[PluginSpec], settings: Settings, require_directory: bool = True
) -> dict[str, object]:
    """Resolve capabilities, building providers before consumers."""
    from ...extensions import directory_aggregator

    for spec in specs:
        _check_settings(spec, settings)

    dir_specs = [s for s in specs if DIRECTORY in s.provides]
    aggregator = directory_aggregator() if len(dir_specs) >= 2 else None
    if len(dir_specs) >= 2 and aggregator is None:
        raise ConnectorError(
            f"multiple directory integrations require Muster Team (already enabled: {dir_specs[0].id})"
        )

    provided: dict[str, object] = {}
    directories: dict[str, object] = {}
    done: dict[str, object] = {}
    # Directory providers first (stable), so a plugin can use the directory as
    # an optional capability (C2: the GCP plugin counts a person's IdP groups).
    pending = sorted(specs, key=lambda s: DIRECTORY not in s.provides)

    while pending:
        progressed = False
        for spec in list(pending):
            missing = spec.requires - provided.keys()
            if missing:
                continue
            if spec.factory is None:
                raise ConnectorError(f"plugin '{spec.id}' has no factory")
            instance = spec.factory(settings, provided)
            done[spec.id] = instance
            for capability in spec.provides:
                if capability == DIRECTORY and aggregator is not None:
                    directories[spec.id] = instance
                    if len(directories) == len(dir_specs):
                        provided[DIRECTORY] = aggregator(directories, settings)
                    continue
                if capability in provided:
                    raise ConnectorError(
                        f"capability '{capability}' provided twice "
                        f"({_provider_of(specs, capability)} and {spec.id})"
                    )
                provided[capability] = instance
            pending.remove(spec)
            progressed = True

        if not progressed:
            unmet = sorted({cap for spec in pending for cap in spec.requires} - provided.keys())
            raise ConnectorError(
                "unresolved plugin dependencies: " + ", ".join(unmet)
                + "; enable a plugin that provides them"
            )

    if require_directory and DIRECTORY not in provided:
        raise ConnectorError(
            "no directory plugin selected; enable 'demo_data' or 'okta'"
        )
    return done


def _provider_of(specs: list[PluginSpec], capability: str) -> str:
    return next(spec.id for spec in specs if capability in spec.provides)


def collect_status_sources(settings: Settings) -> list[StatusSource]:
    """Status endpoints declared by the selected plugins, core-agnostic."""
    import muster.connectors.plugin as _plugin_pkg
    plugins = _plugin_pkg.discover_plugins()
    sources: list[StatusSource] = []
    for plugin_id in selected_ids(settings):
        spec = plugins.get(plugin_id)
        if spec is not None:
            sources.extend(spec.status_sources)
    return sources


def build_world(settings: Settings) -> World:
    import muster.connectors.plugin as _plugin_pkg
    plugins = _plugin_pkg.discover_plugins()
    ids = selected_ids(settings)

    unknown = [plugin_id for plugin_id in ids if plugin_id not in plugins]
    if unknown:
        raise ConnectorError(
            f"unknown plugin(s): {', '.join(unknown)}; available: "
            + ", ".join(sorted(plugins))
        )

    from ...extensions import directory_aggregator

    specs = [plugins[plugin_id] for plugin_id in ids]
    instances = instantiate(specs, settings)
    provided = {
        capability: instances[spec.id]
        for spec in specs
        for capability in spec.provides
    }

    dir_specs = [s for s in specs if DIRECTORY in s.provides]
    if len(dir_specs) >= 2:
        aggregator = directory_aggregator()
        if aggregator is None:
            raise ConnectorError(
                f"multiple directory integrations require Muster Team (already enabled: {dir_specs[0].id})"
            )
        directory: object = aggregator({s.id: instances[s.id] for s in dir_specs}, settings)
    else:
        directory = provided[DIRECTORY]
    app_probes = {
        capability.removeprefix("app:"): instance
        for capability, instance in provided.items()
        if capability.startswith("app:")
    }
    owners = {
        (DIRECTORY if capability == DIRECTORY else capability.removeprefix("app:")): spec.id
        for spec in specs
        for capability in spec.provides
        if capability == DIRECTORY or capability.startswith("app:")
    }
    return CompositeWorld(directory, app_probes, owners, instances)  # type: ignore[arg-type]


def instance_for(plugin_id: str, settings: Settings) -> object:
    import muster.connectors.plugin as _plugin_pkg
    """Build the selected plugins and return one instance, for a test read.

    Providers are built too, because a consumer (e.g. GCP) needs its group
    directory. Construction is local; vendor calls only happen in test_read.
    """
    plugins = _plugin_pkg.discover_plugins()
    ids = selected_ids(settings)
    if plugin_id not in ids:
        raise ConnectorError(f"plugin '{plugin_id}' is not enabled")
    selected = [plugins[i] for i in ids if i in plugins]
    # Only this plugin and the providers it needs: an unrelated connector
    # that is not configured yet must not fail this one's test.
    needed = {plugin_id}
    queue = [plugins[plugin_id]]
    while queue:
        spec = queue.pop()
        for capability in spec.requires:
            provider = next((s for s in selected if capability in s.provides), None)
            if provider is not None and provider.id not in needed:
                needed.add(provider.id)
                queue.append(provider)
    specs = [s for s in selected if s.id in needed]
    return instantiate(specs, settings, require_directory=False)[plugin_id]


# -- Vendor words and decisions, from the plugins (v0.56.0) ---------------------------
# The core asks these; a third-party plugin that gives nothing gets the
# generic fallback. Selected plugins come first, so a tenant's own IdP names
# its chains.


_SPEC_CACHE: dict[tuple[int, str, str], list[PluginSpec]] = {}


def _ordered_specs() -> list[PluginSpec]:
    """Selected plugins first. Cached: these helpers run for every grant, and
    reading the installed entry points each time is slow."""
    import muster.connectors.plugin as _plugin_pkg

    from ...config import settings

    discover = _plugin_pkg.discover_plugins  # tests may replace it
    key = (id(discover), settings.plugins, settings.connectors)
    cached = _SPEC_CACHE.get(key)
    if cached is not None:
        return cached
    specs = discover()
    try:
        chosen = selected_ids(settings)
    except Exception:
        chosen = []
    ordered = [specs[i] for i in chosen if i in specs] + [s for i, s in specs.items() if i not in chosen]
    if len(_SPEC_CACHE) > 16:
        _SPEC_CACHE.clear()
    _SPEC_CACHE[key] = ordered
    return ordered


def idp_label() -> str:
    """The identity provider's name, from the directory plugin; "Identity provider" when none says."""
    for spec in _ordered_specs():
        if DIRECTORY in spec.provides and (spec.idp_label or spec.label):
            return spec.idp_label or spec.label
    return "Identity provider"


def _app_spec(app: str) -> PluginSpec | None:
    return next((spec for spec in _ordered_specs() if app in spec.apps), None)


def app_label(app: str) -> str:
    spec = _app_spec(app)
    if spec is not None and spec.app_labels.get(app):
        return spec.app_labels[app]
    return app or "unknown app"


def chain_label(target: Any) -> str:
    """"<IdP> → <app part>", with the app part from the app's plugin."""
    spec = _app_spec(target.app)
    part = spec.chain_label(target) if spec is not None and spec.chain_label else None
    return f"{idp_label()} → {part or app_label(target.app)}"


def uses_push(target: Any) -> bool:
    spec = _app_spec(target.app)
    return spec.pushed(target) if spec is not None and spec.pushed else True


def tier_apps(tier: str) -> set[str]:
    return {app for spec in _ordered_specs() for app, t in spec.tiers.items() if t == tier}


def gap_free(app: str, path: str) -> bool:
    return any(path in spec.gap_free_paths.get(app, ()) for spec in _ordered_specs())


# -- Plugin settings (v0.56.0) ---------------------------------------------------------


def _setting_default(name: str) -> Any:
    for spec in _ordered_specs():
        if name in spec.settings_defaults:
            return spec.settings_defaults[name]
    return None


def _coerce(value: Any, default: Any) -> Any:
    if isinstance(default, bool):
        return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int) and not isinstance(value, int):
        try:
            return int(str(value).strip())
        except ValueError:
            return default
    return value


def plugin_setting(settings: Any, name: str) -> Any:
    """A setting that a plugin reads: the stored or environment value, typed
    like the plugin's default; the default when it is not set."""
    default = _setting_default(name)
    value = getattr(settings, name, None)
    if value in (None, ""):
        return default if default is not None else value
    return _coerce(value, default)


def prefill_settings(target: Any) -> None:
    """Give a settings object every built-in plugin's settings as attributes
    (their value, or the default), so code and tests can read and set them."""
    extra = getattr(target, "__pydantic_extra__", None)
    if extra is None:
        return
    for spec in builtin_plugins().values():
        for name in spec.settings_defaults:
            if name not in extra and name not in type(target).model_fields:
                extra[name] = plugin_setting(target, name)
