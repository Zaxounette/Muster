from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from ..connectors.base import NON_VERDICT_KINDS, Observation, Person, Stage, World
from ..connectors.plugin import chain_label, idp_label, push_mapping_of, rule_status_of, uses_push
from ..models.base import sla_minutes_for
from ..spec import GrantTarget, Spec, evaluate_when
from ..wording import idp_title, the_idp
from .core import (
    STILL_ACTIVE_STATUSES,
    GrantResult,
    HopResult,
    _baseline_targets,
    _raw_error,
    _usage_hop,
    _verification,
    grant_id,
    make_grant_id,
)

log = logging.getLogger("muster.evaluate")


def evaluate(spec: Spec, world: World, apps: set[str] | None = None,
             usage_days: int = 90,
             skip_targets: set[tuple[str, str, str]] | None = None) -> list[GrantResult]:
    everyone = world.people()
    people = [p for p in everyone if p.status in STILL_ACTIVE_STATUSES]
    results: list[GrantResult] = []

    for baseline in spec.baselines:
        matched = [p for p in people if evaluate_when(baseline.when, p.attributes)]
        if not matched:
            continue

        for target in baseline.grants:
            if apps is not None and target.app not in apps:
                continue
            if skip_targets and (target.app, target.path, target.group) in skip_targets:
                continue
            idp_members = world.idp_group(target.group)
            rule = rule_status_of(world.rule_status, baseline.id, target.group)
            push = push_mapping_of(world.push_mapping, target.group, target.app)

            for person in matched:
                hops: list[HopResult] = [
                    HopResult(
                        "hr_attribute", "Profile attributes", "ok",
                        f"{len(matched)} {'person matches' if len(matched) == 1 else 'people match'} `{baseline.when}`",
                        f"{idp_title()} profile attributes",
                    ),
                    HopResult(
                        "idp_profile", f"{idp_label()} profile", "ok",
                        f"{person.email} · active",
                        "matched the baseline",
                        raw=person.raw,
                    ),
                    HopResult(
                        "rule", "Rule",
                        "ok" if rule == "active" else "drift",
                        f"{baseline.id} · {rule}",
                        f"rule state read from {the_idp()}",
                        None if rule == "active" else "A rule that is not active silently stops granting.",
                    ),
                    HopResult(
                        "idp_group", f"{idp_title()} group",
                        "ok" if person.id in idp_members else "drift",
                        f"{target.group} · {'present' if person.id in idp_members else 'missing'} "
                        f"({len(idp_members)} {'member' if len(idp_members) == 1 else 'members'})",
                        f"{idp_label()} directory read",
                    ),
                ]

                if uses_push(target):
                    hops.append(HopResult(
                        "push", "Push channel", push.status,
                        push.detail, push.evidence, push.note, raw=push.raw,
                    ))

                try:
                    observation = world.observe(target, person.id)
                except Exception as exc:
                    # An unresponsive API must not abort the pass or be read as
                    # drift: this grant is unverifiable until the vendor returns.
                    log.warning("observe failed for %s/%s: %s", target.app, person.id, exc)
                    observation = Observation(
                        stages=(Stage(
                            "app_state", f"{target.app} read", "unk",
                            f"{target.app} API did not respond: {str(exc)[:180]}",
                            "connector error; no statement about actual access",
                            "An unreachable API means not provable: never right, never not right.",
                            raw=_raw_error(exc),
                            proof_limit="read_failed",
                        ),),
                        expected="as declared",
                        actual="read failed",
                    )
                for stage in observation.stages:
                    hops.append(HopResult(
                        stage.kind, stage.name, stage.status,
                        stage.detail, stage.evidence, stage.note, stage.caused_by,
                        stage.gap, stage.raw, stage.proof_limit,
                    ))

                usage_hop = _usage_hop(world, target, person.id, usage_days)
                if usage_hop is not None:
                    hops.append(usage_hop)

                statuses = [h.status for h in hops if h.kind not in NON_VERDICT_KINDS]
                if "drift" in statuses or "warn" in statuses:
                    result = "drifted"
                elif "unk" in statuses:
                    result = "unverifiable"
                else:
                    result = "conformant"

                if result == "drifted":
                    age = observation.age_minutes
                    sla = sla_minutes_for("active", spec, app=target.app)
                    phase = "transient" if (sla is not None and age < sla) else "stuck"
                else:
                    phase = None

                results.append(GrantResult(
                    id=grant_id(spec.tenant, baseline, target, person.id),
                    baseline_id=baseline.id,
                    person_id=person.id,
                    person_name=person.name,
                    person_email=person.email,
                    app=target.app,
                    group=target.group,
                    chain=chain_label(target),
                    result=result,
                    phase=phase,
                    region=observation.cause,
                    verification=_verification(result, hops),
                    expected=observation.expected,
                    actual=observation.actual,
                    age_minutes=observation.age_minutes,
                    hops=tuple(hops),
                ))

    return results


@dataclass(frozen=True)
class LeaverInput:
    person: Person
    left_at: datetime
    targets: tuple[tuple[str, GrantTarget], ...]


@runtime_checkable
class _ExitWorld(Protocol):
    """Optional on a world: reads whether a leaver's access is gone (RemovalProbe)."""

    def observe_exit(self, target: GrantTarget, person_id: str) -> Observation: ...


def _exit_observation(world: World, target: GrantTarget, person_id: str) -> Observation:
    if not isinstance(world, _ExitWorld):
        from ..connectors.plugin import removal_not_read

        return removal_not_read(target.app)
    try:
        return world.observe_exit(target, person_id)
    except Exception as exc:  # noqa: BLE001 - an outage is data, never a pass
        log.warning("observe_exit failed for %s/%s: %s", target.app, person_id, exc)
        return Observation(
            stages=(Stage(
                "app_state", f"{target.app} read", "unk",
                f"{target.app} API did not respond: {str(exc)[:180]}",
                "connector error; no statement about actual access",
                "An unreachable API means unverifiable, never removed and never retained.",
                raw=_raw_error(exc), proof_limit="read_failed",
            ),),
            expected="removed", actual="read failed",
        )


def evaluate_exits(spec: Spec, world: World, leavers: list[LeaverInput], now: datetime,
                   apps: set[str] | None = None) -> list[GrantResult]:
    """One result per (leaver, target): conformant means the access is gone."""
    results: list[GrantResult] = []
    for leaver in leavers:
        person = leaver.person
        age = max(0, int((now - leaver.left_at).total_seconds() // 60))
        for baseline_id, target in leaver.targets:
            if apps is not None and target.app not in apps:
                continue
            members = world.idp_group(target.group)
            listed = person.id in members
            hops: list[HopResult] = [
                HopResult(
                    "idp_profile", f"{idp_label()} profile", "ok",
                    f"{person.email} · {person.status} since {leaver.left_at:%Y-%m-%d %H:%M}Z",
                    "directory read · the account cannot sign in",
                    raw=person.raw,
                ),
                HopResult(
                    "idp_group", f"{idp_title()} group", "ok",
                    f"{target.group} · " + ("still listed" if listed else "removed"),
                    f"{idp_label()} directory read",
                    "The account is inactive, so this is not access now. Reactivation restores it: "
                    "remove the person from the group." if listed else None,
                ),
            ]
            observation = _exit_observation(world, target, person.id)
            for stage in observation.stages:
                hops.append(HopResult(
                    stage.kind, stage.name, stage.status, stage.detail, stage.evidence,
                    stage.note, stage.caused_by, stage.gap, stage.raw, stage.proof_limit,
                ))
            statuses = [h.status for h in hops if h.kind not in NON_VERDICT_KINDS]
            if "drift" in statuses or "warn" in statuses:
                result = "drifted"
                leaver_sla = sla_minutes_for("leaver", spec, app=target.app)
                phase = "transient" if (leaver_sla is not None and age < leaver_sla) else "stuck"
                actual = "access remains"
            elif "unk" in statuses:
                result, phase, actual = "unverifiable", None, observation.actual or "unknown"
            else:
                result, phase, actual = "conformant", None, "removed"
            results.append(GrantResult(
                id=make_grant_id(spec.tenant, baseline_id, _baseline_targets(spec, baseline_id), target, person.id),
                baseline_id=baseline_id,
                person_id=person.id,
                person_name=person.name,
                person_email=person.email,
                app=target.app,
                group=target.group,
                chain=chain_label(target),
                result=result,
                phase=phase,
                region=None,
                verification=_verification(result, hops),
                expected="removed",
                actual=actual,
                age_minutes=age,
                hops=tuple(hops),
                lifecycle="leaver",
            ))
    return results


PERSON_KINDS = {"app_state", "scim", "usergroup", "app_presence", "group_expansion", "google_group", "effective_access"}


@dataclass(frozen=True)
class MoverInput:
    person: Person
    baseline_id: str
    old_when: str
    target: GrantTarget
    since: datetime
    shares_app: bool = False


def _invert(stage: Stage, shares_app: bool) -> HopResult | None:
    if stage.kind in NON_VERDICT_KINDS:
        return HopResult(stage.kind, stage.name, stage.status, stage.detail, stage.evidence,
                         stage.note, None, stage.gap, stage.raw, stage.proof_limit)
    if stage.kind not in PERSON_KINDS:
        return None
    if stage.kind == "app_presence" and shares_app:
        return HopResult(
            stage.kind, stage.name, "unk",
            "the account also serves other access in this app; the old group cannot be read",
            stage.evidence,
            "A seat read cannot prove that one group's access is gone. Use a group read (SCIM or a "
            "user group) to prove it.",
            None, stage.gap, stage.raw, "seat_only",
        )
    if stage.status == "ok":
        status, note = "drift", "The old access is still present. Remove it, or accept it with a waiver."
    elif stage.status == "drift":
        if stage.proof_limit in ("no_group_expansion", "read_failed", "conditional_binding", "missing_scope", "seat_only"):
            status = "unk"
            note = "Cannot prove the old access is gone because the read was incomplete."
        else:
            status, note = "ok", None
    else:
        status, note = stage.status, stage.note
    return HopResult(stage.kind, stage.name, status, stage.detail, stage.evidence, note, None,
                     stage.gap, stage.raw, stage.proof_limit)


def evaluate_revocations(spec: Spec, world: World, movers: list[MoverInput], now: datetime) -> list[GrantResult]:
    """One result per old (baseline, target) of a mover: conformant means it is gone."""
    results: list[GrantResult] = []
    for mover in movers:
        person, target = mover.person, mover.target
        age = max(0, int((now - mover.since).total_seconds() // 60))
        listed = person.id in world.idp_group(target.group)
        hops: list[HopResult] = [
            HopResult(
                "hr_attribute", "Profile attributes", "ok",
                f"no longer matches `{mover.old_when}`",
                f"{idp_title()} profile attributes changed",
            ),
            HopResult(
                "idp_profile", f"{idp_label()} profile", "ok", f"{person.email} · active",
                "the person stays; only this access must go", raw=person.raw,
            ),
            HopResult(
                "idp_group", f"{idp_title()} group", "drift" if listed else "ok",
                f"{target.group} · " + ("still a member" if listed else "removed"),
                f"{idp_label()} directory read",
                "The rule or a manual add keeps the person in the group." if listed else None,
            ),
        ]
        try:
            observation = world.observe(target, person.id)
            stages = observation.stages
        except Exception as exc:
            log.warning("observe failed for mover %s/%s: %s", target.app, person.id, exc)
            stages = (Stage(
                "app_state", f"{target.app} read", "unk",
                f"{target.app} API did not respond: {str(exc)[:180]}",
                "connector error; no statement about actual access",
                raw=_raw_error(exc), proof_limit="read_failed",
            ),)
        for stage in stages:
            if stage.proof_limit == "read_failed" and stage.status == "unk":
                hops.append(HopResult(stage.kind, stage.name, "unk", stage.detail, stage.evidence,
                                      stage.note, None, stage.gap, stage.raw, stage.proof_limit))
                continue
            hop = _invert(stage, mover.shares_app)
            if hop is not None:
                hops.append(hop)

        statuses = [h.status for h in hops if h.kind not in NON_VERDICT_KINDS]
        if "drift" in statuses or "warn" in statuses:
            result = "drifted"
            mover_sla = sla_minutes_for("mover", spec, app=target.app)
            phase = "transient" if (mover_sla is not None and age < mover_sla) else "stuck"
            actual = "old access remains"
        elif "unk" in statuses:
            result, phase, actual = "unverifiable", None, "unknown"
        else:
            result, phase, actual = "conformant", None, "removed"
        results.append(GrantResult(
            id=make_grant_id(spec.tenant, mover.baseline_id, _baseline_targets(spec, mover.baseline_id),
                             target, person.id),
            baseline_id=mover.baseline_id,
            person_id=person.id,
            person_name=person.name,
            person_email=person.email,
            app=target.app,
            group=target.group,
            chain=chain_label(target),
            result=result,
            phase=phase,
            region=None,
            verification=_verification(result, hops),
            expected="removed",
            actual=actual,
            age_minutes=age,
            hops=tuple(hops),
            lifecycle="active",
        ))
    return results
