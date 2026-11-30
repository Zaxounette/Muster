"""In-memory world used by the skeleton and tests.

Mirrors the synthetic tenant from the mock dashboard so the API returns the
same story the UI tells. Replace with real connectors one at a time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ...config import Settings
from ...models import utcnow
from ...spec import GrantTarget, Spec
from ...status import Incident, StatusSource
from ...textkeys import email_key
from ..base import Observation, Person, PushMapping
from ..plugin import (
    DIRECTORY,
    GROUP_DIRECTORY,
    GROUP_EXPANSION,
    Account,
    CapabilityInfo,
    ConfigAuditContext,
    ConfigIssue,
    PluginSpec,
    Remedy,
    RemedyContext,
    TestCheck,
    TestReadContext,
    TestReadResult,
)
from .data import (
    APP_GROUPS,
    DEMO_DATA_FINDING_TYPES,
    MOVER_BEFORE,
    MOVERS,
    settings_demo_data_leavers,
)
from .world import DemoDataWorld


class DemoDataPlugin:
    """The zero-credential plugin: identity source plus all demo data app probes."""

    apps = frozenset({"workspace", "slack", "gcp"})

    def __init__(self, world: DemoDataWorld | None = None) -> None:
        self._world = world or DemoDataWorld()

    def people(self) -> list[Person]:
        return self._world.people()

    def accounts(self) -> list[Account]:
        return self._world.accounts()

    def person_groups(self) -> dict[str, list[str]]:
        return self._world.person_groups()

    def groups_of(self, person: Person) -> list[str]:
        return self._world.person_groups().get(person.id, [])

    def idp_group(self, group: str) -> set[str]:
        return self._world.idp_group(group)

    def push_mapping(self, group: str, app: str | None = None) -> PushMapping:
        return self._world.push_mapping(group, app)

    def app_members(self, target: GrantTarget) -> set[str] | None:
        return self._world.app_members(target)

    def app_assignments(self, app: str) -> Any:
        from ..plugin import AppAssignment, AppAssignments

        if app != "workspace":
            return None
        return AppAssignments(
            app=app,
            users=tuple(
                AppAssignment(user_id=p.id, email=email_key(p.email), status="PROVISIONED")
                for p in self._world.people() if p.status == "active" and p.email
            ),
        )

    def rule_status(self, baseline_id: str, group: str | None = None) -> str:
        return self._world.rule_status(baseline_id, group)

    def config_issues(self, context: ConfigAuditContext) -> list[ConfigIssue]:
        return self._world.config_issues(context)

    def attribute_names(self) -> list[str]:
        """#61: the demo tenant's profile schema: every attribute its people have, plus a custom one
        that nobody has a value for yet (as a new Okta attribute would be)."""
        names = {k for p in self._world.people() for k in (p.attributes or {})}
        return sorted(names | {"costCenterCode"}, key=str.casefold)

    # IAM-style plugins ask for group email/membership; the synthetic tenant has
    # no separate Google directory, so these are inert but well-formed.
    def group_email(self, group: str) -> str:
        return group if "@" in group else f"{group}@acme.test"

    def group_members(self, group: str) -> set[str]:
        return set()

    def expand_members(self, group: str) -> set[str]:
        # The synthetic IAM group is the same object the GCP path reads.
        return set(APP_GROUPS.get(("gcp", group), set()))

    def observe(self, target: GrantTarget, person: Person) -> Observation:
        return self._world.observe(target, person.id)

    def observe_exit(self, target: GrantTarget, person: Person) -> Observation:
        return self._world.observe_exit(target, person.id)

    def test_read(self, context: TestReadContext) -> TestReadResult:
        """Deterministic self test that mirrors the synthetic outage story."""
        people = [p for p in self.people() if p.status == "active"]
        group = context.groups[0] if context.groups else "eng-platform"
        return TestReadResult(
            checks=(
                TestCheck("Read people", "ok", f"{len(people)} active people", "directory"),
                TestCheck("Read push mapping", "ok",
                          f"{group}: {self.push_mapping(group).detail}", "push_status"),
                TestCheck("Expand nested groups", "ok", "derived membership readable", "group_expansion"),
                TestCheck("Workspace group membership", "ok", "group members readable", "workspace"),
                TestCheck("GCP IAM policy", "ok",
                          f"{len(context.resource_scopes) or 1} scope(s) readable", "gcp"),
                TestCheck("Slack users.list", "error",
                          "timed out after 20s (simulated Slack Web API outage)", "slack"),
            ),
            granted_scopes=None,
            rate_limit="simulated: unlimited",
        )


def _build(_settings: Settings, _capabilities: Mapping[str, object]) -> DemoDataPlugin:
    return DemoDataPlugin()


def _seed_movers(session: Session, spec: Spec, now: datetime) -> int:
    """Record each scripted mover's earlier access, as earlier passes would have.

    The next pass sees that the rule no longer matches and checks that the old
    access is gone. Idempotent: a grant that exists is left alone.
    """
    from ...models import Grant
    from ..plugin import chain_label

    if not settings_demo_data_leavers():
        return 0
    touched = 0
    for person in MOVERS:
        baseline_id, ago = MOVER_BEFORE[person.id]
        baseline = next((b for b in spec.baselines if b.id == baseline_id), None)
        if baseline is None:
            continue
        for target in baseline.grants:
            from ...evaluate import grant_id

            gid = grant_id(spec.tenant, baseline, target, person.id)
            if session.get(Grant, gid) is not None:
                continue
            session.add(Grant(
                id=gid, tenant=spec.tenant, baseline_id=baseline.id, person_id=person.id,
                person_name=person.name, person_email=person.email, app=target.app,
                group_name=target.group, chain=chain_label(target), result="conformant",
                verification="verified_at_app", expected="as declared", actual="as declared",
                lifecycle="mover", lifecycle_since=now - ago,
            ))
            touched += 1
    session.commit()
    return touched


def _seed_history(session: Session, spec: Spec, now: datetime) -> int:
    # Imported lazily: history imports models, which this module also uses.
    from ...outages import attribute_outages
    from ..demo_data_changes import seed_changes
    from ..demo_data_history import seed_history, seed_outages

    # Each part seeds once per database, independently. Outages are cut into
    # the generated history, then attributed exactly like real incidents.
    touched = seed_history(session, spec, now) + seed_changes(session, spec, now)
    touched += seed_outages(session, spec, now)
    touched += _seed_movers(session, spec, now)
    attribute_outages(session, spec.tenant, now)
    session.commit()
    return touched


# Outage scenario. Slack's Web API is unresponsive while its SCIM history is
# still readable; the status page explains why. Started just before startup so
# the incident is demonstrably "active" in the UI.
_SLACK_OUTAGE_STARTED = utcnow() - timedelta(minutes=25)

STATUS_SOURCES = (
    StatusSource(
        app="slack",
        format="inline",
        inline=(
            Incident(
                external_id="slack-api-timeouts-2026-11-13",
                title="Slack Web API: timeouts and elevated error rates",
                state="active",
                impact="major",
                started_at=_SLACK_OUTAGE_STARTED,
                updated_at=_SLACK_OUTAGE_STARTED,
                url="https://status.slack.com/",
                detail=(
                    "Slack is investigating elevated timeout rates on Web API "
                    "methods including users.list and usergroups.list. SCIM "
                    "provisioning traffic is unaffected."
                ),
            ),
            Incident(
                external_id="slack-login-errors-2026-11-12",
                title="Slack sign-in errors (resolved)",
                state="resolved",
                impact="minor",
                started_at=_SLACK_OUTAGE_STARTED - timedelta(days=1),
                updated_at=_SLACK_OUTAGE_STARTED - timedelta(hours=22),
                resolved_at=_SLACK_OUTAGE_STARTED - timedelta(hours=22),
                url="https://status.slack.com/",
                detail="A previous incident, already resolved; it must not be treated as active context.",
            ),
        ),
    ),
    StatusSource(app="workspace", format="inline"),
    StatusSource(app="gcp", format="inline"),
)


def _remedy(context: RemedyContext) -> Remedy | None:
    """The synthetic tenant reuses the real plugins' fix steps (pure functions).

    Its Okta org is a .test domain, so console links never reach a real org.
    """
    from types import SimpleNamespace

    from .. import gcp, okta, slack, workspace

    dev = replace(context, settings=SimpleNamespace(okta_org_url="https://acme.okta.test"))
    if context.hop_kind in okta.DIRECTORY_STEPS:
        return okta.remedy(dev)
    for plugin_remedy in (workspace.remedy, gcp.remedy, slack.remedy):
        remedy = plugin_remedy(dev)
        if remedy is not None:
            return remedy
    return None


def _demo_data_chain(target: GrantTarget) -> str:
    return {"workspace": "Google Workspace", "slack": "Slack"}.get(
        target.app, "GCP federation" if target.path == "federation" else "group → GCP IAM")


def _demo_data_pushed(target: GrantTarget) -> bool:
    return not (target.app == "gcp" and target.path == "federation")


PLUGIN = PluginSpec(
    id="demo_data",
    finding_types=DEMO_DATA_FINDING_TYPES,
    idp_label="Okta",
    app_labels={"okta": "Okta", "workspace": "Google Workspace", "gcp": "Google Cloud (GCP)", "slack": "Slack"},
    tiers={"workspace": "fast", "slack": "fast", "gcp": "medium"},
    chain_label=_demo_data_chain,
    pushed=_demo_data_pushed,
    gap_free_paths={"slack": frozenset({"seat", "usergroup"})},
    remedy=_remedy,
    provides=frozenset({
        DIRECTORY,
        GROUP_DIRECTORY,
        GROUP_EXPANSION,
        "app:workspace",
        "app:slack",
        "app:gcp",
    }),
    description="Demo data for local dev and tests; no credentials.",
    label="Demo data",
    factory=_build,
    dev_seed=_seed_history,
    status_sources=STATUS_SOURCES,
    capabilities=(
        CapabilityInfo("directory", "People and groups", "who should have access"),
        CapabilityInfo("push_status", "Push mapping status", "whether the identity provider's push is set up and active"),
        CapabilityInfo("group_expansion", "Nested group expansion", "effective membership, not just direct"),
        CapabilityInfo("workspace", "Workspace app state", "the account and group exist in the app"),
        CapabilityInfo("gcp", "GCP IAM bindings", "the binding exists for the group or principal"),
        CapabilityInfo("slack", "Slack seat and groups", "the seat and user group exist in Slack"),
    ),
)
