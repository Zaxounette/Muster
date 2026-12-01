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

import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol, runtime_checkable

from ...spec import GrantTarget
from ..base import ConnectorError, Observation, Person, PushMapping, Stage, Usage
from .types import (
    DIRECTORY,
    AccountSource,
    AppAssignments,
    AppAssignmentSource,
    AttributeSchema,
    ChangeLog,
    ConfigAudit,
    PluginHealth,
    PrivilegeRead,
    T,
)


class Directory(Protocol):
    def people(self) -> list[Person]: ...
    def idp_group(self, group: str) -> set[str]: ...
    def push_mapping(self, group: str, app: str | None = None) -> PushMapping: ...
    def rule_status(self, baseline_id: str, group: str | None = None) -> str: ...


def _takes_two(fn: Callable[..., object], name: str) -> bool:
    import inspect

    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or len(params) >= 2 or any(
        p.kind is inspect.Parameter.VAR_POSITIONAL for p in params.values())


def rule_status_of(fn: Callable[..., str], baseline_id: str, group: str | None) -> str:
    """Call a directory's rule_status with the group when it takes one (D7).

    A plugin written before D7 takes the baseline id only.
    """
    return fn(baseline_id, group) if _takes_two(fn, "group") else fn(baseline_id)


def push_mapping_of(fn: Callable[..., PushMapping], group: str, app: str | None) -> PushMapping:
    """Call a directory's push_mapping with the target app when it takes one (D6)."""
    return fn(group, app) if _takes_two(fn, "app") else fn(group)


class GroupDirectory(Protocol):
    def group_email(self, group: str) -> str: ...
    def group_members(self, group: str) -> set[str]: ...


class GroupExpansion(Protocol):
    """Membership including nested groups. Direct membership undercounts access."""

    def expand_members(self, group: str) -> set[str]: ...


class AppProbe(Protocol):
    def observe(self, target: GrantTarget, person: Person) -> Observation: ...


# Optional app-probe methods (D2, C4, C3): a probe has them or not.
@runtime_checkable
class AppMembers(Protocol):
    def app_members(self, target: GrantTarget) -> set[str] | None: ...


@runtime_checkable
class LastUse(Protocol):
    def last_use(self, target: GrantTarget, person: Person) -> Usage | None: ...


@runtime_checkable
class AppMemberPath(Protocol):
    def app_member_path(self, target: GrantTarget, email: str) -> str | None: ...


@runtime_checkable
class RemovalProbe(Protocol):
    """Optional: an app probe that can prove a leaver's access is gone.

    Inverse meaning of ``observe``: a stage ``ok`` means no access remains,
    ``drift`` means access remains, ``unk`` means the read cannot tell. Stages
    of kind ``residual`` report other ways in (tokens, sessions). Read-only.
    """

    def observe_exit(self, target: GrantTarget, person: Person) -> Observation: ...


def removal_not_read(app: str) -> Observation:
    """What the core records when no plugin can prove a removal for an app."""
    return Observation(
        stages=(Stage(
            "app_state", f"{app} removal", "unk",
            f"the {app} connector cannot read whether this account still has access",
            "no removal read",
            "Without a removal read, the exit is not proven. Check the app by hand, or use a connector "
            "that reads accounts.",
            proof_limit="removal_not_read",
        ),),
        expected="removed", actual="unknown",
    )


class CompositeWorld:
    """The World the evaluator sees, assembled from the selected plugins."""

    def __init__(
        self,
        directory: Directory,
        app_probes: Mapping[str, AppProbe],
        owners: Mapping[str, str] | None = None,
        instances: Mapping[str, object] | None = None,
    ) -> None:
        self._directory = directory
        self._app_probes = dict(app_probes)
        self._people: dict[str, Person] | None = None
        self._people_at = 0.0
        # capability ("directory" or app name) -> plugin id, for health counts.
        self._owners = dict(owners or {})
        self._instances = dict(instances or {})
        self._health: dict[str, PluginHealth] = {}

    def supported_apps(self) -> set[str]:
        return set(self._app_probes)

    def account_sources(self) -> list[tuple[str, AccountSource]]:
        """Plugins that can list app accounts, by plugin id."""
        return [(pid, inst) for pid, inst in self._instances.items() if isinstance(inst, AccountSource)]

    def directory_source(self) -> str:
        """The plugin id that provides the IdP people."""
        return self._owners.get("directory", "idp")

    def person_groups(self) -> dict[str, list[str]] | None:
        """IdP groups by person id, when the directory plugin can list them."""
        fn = getattr(self._directory, "person_groups", None)
        return fn() if callable(fn) else None

    def config_audits(self) -> list[tuple[str, ConfigAudit]]:
        """Plugins that can check their own configuration, by plugin id."""
        return [(pid, inst) for pid, inst in self._instances.items() if isinstance(inst, ConfigAudit)]

    def attribute_schemas(self) -> list[tuple[str, AttributeSchema]]:
        """Plugins that read the identity provider's profile schema (#61)."""
        return [(pid, inst) for pid, inst in self._instances.items() if isinstance(inst, AttributeSchema)]

    def privilege_reads(self) -> list[tuple[str, PrivilegeRead]]:
        """Plugins that read admin roles and can say when they could not (#46)."""
        return [(pid, inst) for pid, inst in self._instances.items() if isinstance(inst, PrivilegeRead)]

    def change_sources(self) -> list[tuple[str, ChangeLog]]:
        """Plugins that can read administrative changes, by plugin id."""
        return [(pid, inst) for pid, inst in self._instances.items() if isinstance(inst, ChangeLog)]

    def app_assignments(self, app: str) -> AppAssignments | None:
        """#53: per-app user assignments from the directory plugin, if supported."""
        if isinstance(self._directory, AppAssignmentSource):
            return self._directory.app_assignments(app)
        return None

    def account_creator(self, app: str, email: str) -> tuple[str, str, Any, str | None] | None:
        """#54: creator attribution for an app account, if the app probe supports it."""
        probe = self._app_probes.get(app)
        fn = getattr(probe, "user_create_attribution", None)
        return fn(email) if callable(fn) else None

    # -- health accounting ---------------------------------------------------

    def _note(self, capability: str, error: BaseException | None) -> None:
        plugin_id = self._owners.get(capability)
        if plugin_id is None:
            return
        health = self._health.setdefault(plugin_id, PluginHealth())
        now = time.time()
        if error is None:
            health.ok += 1
            health.last_ok = now
        else:
            health.errors += 1
            health.last_error = now
            health.error = f"{type(error).__name__}: {error}"

    def drain_health(self) -> dict[str, PluginHealth]:
        """Per-plugin read outcomes since the last drain (one reconcile pass)."""
        health, self._health = self._health, {}
        return health

    def _directory_call(self, fn: Callable[..., T], *args: object) -> T:
        try:
            result = fn(*args)
        except Exception as exc:
            self._note(DIRECTORY, exc)
            raise
        self._note(DIRECTORY, None)
        return result

    # -- World ---------------------------------------------------------------

    def _people_by_id(self) -> dict[str, Person]:
        # Short TTL, not an indefinite cache: the scheduler keeps one world for
        # the process lifetime, so hires and leavers must still appear.
        if self._people is not None and time.monotonic() - self._people_at < 60.0:
            return self._people
        people = self._directory_call(self._directory.people)
        self._people = {p.id: p for p in people}
        self._people_at = time.monotonic()
        return self._people

    def people(self) -> list[Person]:
        return list(self._people_by_id().values())

    def idp_group(self, group: str) -> set[str]:
        return self._directory_call(self._directory.idp_group, group)

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
        # D6: the app lets the directory find the push app of that target.
        return self._directory_call(lambda: push_mapping_of(self._directory.push_mapping, group, app))

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        # D7: the group lets the directory find the rule by what it assigns.
        return self._directory_call(lambda: rule_status_of(self._directory.rule_status, baseline_id, group))

    def app_members(self, target: GrantTarget) -> set[str] | None:
        """D2: emails that hold the target on the app side; None when the app cannot list them."""
        probe = self._app_probes.get(target.app)
        if not isinstance(probe, AppMembers):
            return None
        return probe.app_members(target)

    def last_use(self, target: GrantTarget, person_id: str) -> Usage | None:
        """C4: the app's Usage for this person and target, or None (no source, or the read failed)."""
        import logging

        probe = self._app_probes.get(target.app)
        person = self._people_by_id().get(person_id)
        if person is None:
            return None
        if isinstance(probe, LastUse):
            try:
                usage = probe.last_use(target, person)
                if usage is not None:
                    return usage
            except Exception as exc:
                logging.getLogger(__name__).warning("last use: %s %s: %s", target.app, person_id, exc)
        if isinstance(self._directory, LastUse):
            try:
                return self._directory.last_use(target, person)
            except Exception as exc:
                logging.getLogger(__name__).warning("last use (directory): %s %s: %s", target.app, person_id, exc)
        return None

    def app_member_path(self, target: GrantTarget, email: str) -> str | None:
        """C3: how a member holds the target when not directly ("through eng-platform"), else None."""
        probe = self._app_probes.get(target.app)
        return probe.app_member_path(target, email) if isinstance(probe, AppMemberPath) else None

    def observe(self, target: GrantTarget, person_id: str) -> Observation:
        probe = self._app_probes.get(target.app)
        if probe is None:
            raise ConnectorError(
                f"no plugin covers app '{target.app}'; enable one of "
                f"{sorted(self._app_probes)} or install a plugin for it"
            )
        person = self._people_by_id().get(person_id)
        if person is None:
            return Observation(
                stages=(),
                expected="as declared",
                actual="unknown person",
            )
        try:
            observation = probe.observe(target, person)
        except Exception as exc:
            self._note(target.app, exc)
            raise
        self._note(target.app, None)
        return observation

    def observe_exit(self, target: GrantTarget, person_id: str) -> Observation:
        probe = self._app_probes.get(target.app)
        person = self._people_by_id().get(person_id)
        if probe is None or person is None:
            return removal_not_read(target.app)
        if not isinstance(probe, RemovalProbe):
            return removal_not_read(target.app)
        try:
            observation = probe.observe_exit(target, person)
        except Exception as exc:
            self._note(target.app, exc)
            raise
        self._note(target.app, None)
        return observation

