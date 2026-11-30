from __future__ import annotations

import hashlib
import json
import logging

from ..connectors.base import Person, World
from ..connectors.plugin import ConfigIssue, rule_status_of
from ..spec import GrantTarget, Spec, evaluate_when
from ..textkeys import email_key
from ..wording import idp_title
from .core import GrantResult, HopResult

log = logging.getLogger("muster.evaluate")

UNEXPLAINED = "unexplained"
CONFIG = "config"


def unexplained_results(spec: Spec, world: World) -> list[GrantResult]:
    """One result per member of a baseline-granted IdP group that no baseline expects.

    A rule that stops (deactivated or deleted with "keep members") does not
    remove the members it added, and a manual add is outside every rule.
    Leavers are left to the exit checks.
    """
    from ..models import NO_BASELINE

    everyone = world.people()
    by_id = {p.id: p for p in everyone}
    still_active = frozenset({"active", "locked_out", "recovery", "password_expired"})
    active = [p for p in everyone if p.status in still_active]
    expected: dict[str, set[str]] = {}
    granting: dict[str, list[str]] = {}
    for baseline in spec.baselines:
        matched = {p.id for p in active if evaluate_when(baseline.when, p.attributes)}
        for target in baseline.grants:
            expected.setdefault(target.group, set()).update(matched)
            if baseline.id not in granting.setdefault(target.group, []):
                granting[target.group].append(baseline.id)

    from ..finding_types import get as finding_type

    ftype = finding_type("unexplained_member")
    results: list[GrantResult] = []
    for group, baseline_ids in sorted(granting.items()):
        try:
            members = world.idp_group(group)
        except Exception as exc:
            log.warning("unexplained members: cannot read %s: %s", group, exc)
            continue
        extras = sorted(m for m in members - expected[group] if m in by_id and by_id[m].status in still_active)
        if not extras:
            continue
        if ftype is None or ftype.step is None:  # the shipped catalog has it; never skip the members silently
            raise LookupError("finding type unexplained_member is missing from the catalog")
        stopped = []
        for baseline_id in baseline_ids:
            try:
                if rule_status_of(world.rule_status, baseline_id, group) != "active":
                    stopped.append(baseline_id)
            except Exception as exc:
                log.warning("unexplained members: cannot read the rule of %s for %s: %s", baseline_id, group, exc)
                continue
        which = ", ".join(baseline_ids)
        why = f"; the rule for {', '.join(stopped)} is not active" if stopped else ""
        for person_id in extras:
            person = by_id[person_id]
            hops = (
                HopResult("idp_profile", f"{idp_title()} profile", "ok", f"{person.email} · active", "directory read",
                          raw=person.raw),
                HopResult(ftype.step, ftype.title, "drift", ftype.description,
                          f"{idp_title()} group read, compared with each baseline's `when`", ftype.note),
            )
            results.append(GrantResult(
                id=f"{spec.tenant}:unexplained:{group}:{person_id}"[:200],
                baseline_id=NO_BASELINE, person_id=person_id, person_name=person.name,
                person_email=person.email, app="idp", group=group, chain=f"{idp_title()} group",
                result="drifted", phase=None, region=None, verification="idp_signals_only",
                expected="not a member", actual=f"in {group} (granted by {which}){why}"[:200],
                age_minutes=0, hops=hops, lifecycle=UNEXPLAINED, type_key="unexplained",
            ))
    return results


def _resolve_config_people(
    spec: Spec,
    world: World,
    issue: ConfigIssue,
    by_id: dict[str, Person],
) -> list[Person]:
    """Resolve affected users for a config issue (group, rule, binding, app-wide, or tenant-wide)."""
    if issue.people:
        return [by_id[p] for p in issue.people if p in by_id]
    if issue.code == "config_not_read":
        return []

    subj = issue.subject.strip()
    candidates = {subj} if subj else set()
    if "@" in subj:
        candidates.add(subj.split("@", 1)[0])
    for prefix in ("group ", "rule ", "binding ", "app "):
        if subj.lower().startswith(prefix):
            candidates.add(subj[len(prefix):].strip())

    still_active = frozenset({"active", "locked_out", "recovery", "password_expired"})
    active = [p for p in by_id.values() if p.status in still_active]

    # 1. Group / rule / binding match: check IdP group membership and matching baseline grants.
    matched_group_or_baseline = False
    resolved: dict[str, Person] = {}
    for candidate in sorted(candidates):
        try:
            members = world.idp_group(candidate)
        except Exception:  # noqa: BLE001 - best-effort group member resolution
            members = set()
        if members:
            matched_group_or_baseline = True
            for pid in members:
                if pid in by_id and by_id[pid].status in still_active:
                    resolved[pid] = by_id[pid]

    for baseline in spec.baselines:
        matched_target = baseline.id in candidates or any(
            t.group in candidates
            or (t.binding and t.binding in candidates)
            or (t.scope and t.scope in candidates)
            for t in baseline.grants
        )
        if not matched_target:
            continue
        matched_group_or_baseline = True
        for person in active:
            if evaluate_when(baseline.when, person.attributes):
                resolved[person.id] = person

    if resolved:
        return sorted(resolved.values(), key=lambda p: (p.name, p.id))
    # True 0-user group/binding object (e.g. empty group): do not expand to the whole tenant.
    if matched_group_or_baseline or "@" in subj or issue.code.startswith("group_"):
        return []

    # 2. App-wide config risk: active users covered by baselines targeting that app.
    target_app = issue.app if issue.app and issue.app != "idp" else ""
    if not target_app and subj.lower().startswith("app "):
        target_app = subj[4:].strip().lower()
    if target_app:
        for baseline in spec.baselines:
            if any(t.app.lower() == target_app.lower() for t in baseline.grants):
                for person in active:
                    if evaluate_when(baseline.when, person.attributes):
                        resolved[person.id] = person
        if resolved:
            return sorted(resolved.values(), key=lambda p: (p.name, p.id))

    # 3. Tenant-wide config risk: all active users.
    return sorted(active, key=lambda p: (p.name, p.id))


def config_results(spec: Spec, world: World, issues: list[tuple[str, ConfigIssue]]) -> list[GrantResult]:
    """Findings for configuration issues: one per affected person, or one for the subject."""
    from ..finding_types import get as finding_type
    from ..models import NO_BASELINE

    by_id = {p.id: p for p in world.people()}
    results: list[GrantResult] = []
    for plugin_id, issue in issues:
        ftype = finding_type(issue.code)
        if ftype is None:
            log.warning("plugin %s reported an unknown finding type %s", plugin_id, issue.code)
            continue
        step_kind = issue.step_kind or ftype.step
        if step_kind is None:  # an access kind, not a catalog type: it has no step
            log.warning("plugin %s reported %s, which is not a configuration type", plugin_id, issue.code)
            continue
        severity = issue.severity or ftype.severity
        key = f"{spec.tenant}:config:{plugin_id}:{issue.code}:{issue.subject}"
        step = HopResult(step_kind, ftype.title[:80],
                         "drift" if severity in ("critical", "high") else "warn",
                         ftype.description[:400], f"{plugin_id} configuration read", ftype.note, raw=issue.raw)
        item = issue.item or ""
        people: list[Person | None] = list(_resolve_config_people(spec, world, issue, by_id)) or [None]
        for person in people:
            if person:
                prefix = (
                    key if len(key) + 1 + len(person.id) <= 200
                    else f"{key[:140]}:{hashlib.sha256(key.encode()).hexdigest()[:12]}"
                )
                rid = f"{prefix}:{person.id}"[:200]
            else:
                rid = key[:200]
            results.append(GrantResult(
                id=rid,
                baseline_id=NO_BASELINE,
                person_id=person.id if person else f"config:{plugin_id}:{issue.code}:{issue.subject}"[:80],
                person_name=person.name if person else issue.subject,
                person_email=person.email if person else "",
                app=issue.app or "idp", group=issue.subject[:120], chain="Configuration",
                result="drifted", phase=None, region="config", verification="idp_signals_only",
                expected="a configuration that grants as declared",
                actual=(f"{issue.shown or issue.subject} · {item}" if person and item
                        else item or issue.shown or issue.subject)[:200],
                age_minutes=0, hops=(step,), lifecycle=CONFIG, severity=severity,
                type_key=f"config|{plugin_id}|{issue.code}",
            ))
    return results


def attribute_missing_issues(spec: Spec, world: World) -> list[tuple[str, ConfigIssue]]:
    """#61: active people with no value for an attribute that a baseline reads."""
    from ..spec import when_attributes

    readers: dict[str, list[str]] = {}
    for baseline in spec.baselines:
        for name in when_attributes(baseline.when):
            readers.setdefault(name, []).append(baseline.id)
    if not readers:
        return []
    active = [p for p in world.people() if p.status == "active"]
    issues: list[tuple[str, ConfigIssue]] = []
    for name, baselines in sorted(readers.items()):
        lacking = tuple(sorted(p.id for p in active
                               if (v := (p.attributes or {}).get(name)) is None or (isinstance(v, str) and not v.strip())))
        if not lacking:
            continue
        issues.append(("directory", ConfigIssue(
            code="attribute_missing", subject=f"attribute {name}",
            item=f"no {name} (read by {', '.join(sorted(baselines))})", people=lacking,
            raw=json.dumps({"attribute": name, "baselines": sorted(baselines), "people": len(lacking)}))))
    return issues


def downstream_extra_issues(spec: Spec, world: World) -> list[tuple[str, ConfigIssue]]:
    """D2: people who hold a target on the app side that no baseline or IdP group explains."""
    from ..connectors.plugin import app_label

    lister = getattr(world, "app_members", None)
    if not callable(lister):
        return []
    everyone = world.people()
    by_email = {email_key(p.email): p for p in everyone if p.email}
    by_pid = {p.id: p for p in everyone}
    active = [p for p in everyone if p.status == "active"]
    expected: dict[GrantTarget, set[str]] = {}
    for baseline in spec.baselines:
        matched = {email_key(p.email) for p in active if p.email and evaluate_when(baseline.when, p.attributes)}
        for target in baseline.grants:
            expected.setdefault(target, set()).update(matched)

    issues: list[tuple[str, ConfigIssue]] = []
    for target, wanted in sorted(expected.items(), key=lambda kv: (kv[0].app, kv[0].group, kv[0].path)):
        try:
            members = lister(target)
            if members is None:
                continue
            in_idp = {email_key(by_pid[pid].email) for pid in world.idp_group(target.group)
                      if pid in by_pid and by_pid[pid].email}
        except Exception as exc:  # noqa: BLE001 - a read error skips this target
            log.warning("extra app members: cannot read %s %s: %s", target.app, target.group, exc)
            continue
        for email in sorted(email_key(m) for m in members if m and "@" in m):
            person = by_email.get(email)
            if email in wanted or email in in_idp or (person is not None and person.status != "active"):
                continue
            via = getattr(world, "app_member_path", None)
            through = via(target, email) if callable(via) else None
            issues.append(("downstream", ConfigIssue(
                code="extra_app_member", subject=f"{email} in {target.group}", app=target.app,
                item=f"in {app_label(target.app)}" + (f" {through}" if through else "")
                + f"; no baseline expects it and the {idp_title()} group does not have it",
                people=(person.id,) if person is not None else (),
                raw=json.dumps({"app": target.app, "group": target.group, "path": target.path,
                                "scope": target.scope, "member": email}))))
    return issues
