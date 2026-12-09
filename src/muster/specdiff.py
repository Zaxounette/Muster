"""Spec preview and diff: CI for access baselines.

Given the current spec, a proposed spec and the people in the directory,
compute what the change would do before it ships:

- **gains** and **losses**: access a person would get or lose, keyed by
  (person, app, path, group), so moving a grant from one baseline to another
  is reported as a **move**, not as a loss plus a gain;
- **baselines**: added, removed or modified, with matched-people counts;
- **chains**: expected grants per verification chain, before and after;
- **risks**: removals, removed baselines, broad ``when`` rules, large gains,
  apps no selected connector covers, plan-limited steps, empty IdP groups,
  tenant or SLA changes, and rules that cannot be evaluated.

The engine is pure: live facts (selected connectors, IdP group sizes, known
coverage gaps) come in through ``DiffContext`` so the CLI and tests run it
offline. Nothing here writes anywhere.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import yaml

from .connectors.base import Person, Usage
from .connectors.plugin import chain_label, gap_free
from .spec import Baseline, GrantTarget, Spec, SpecError, evaluate_when, parse_spec, when_attributes
from .wording import idp_title

RISK_ORDER = {"high": 0, "medium": 1, "low": 2}
BROAD_SHARE = 0.5
BROAD_MIN_PEOPLE = 5
LARGE_GAIN = 20


@dataclass
class DiffContext:
    """Live facts the diff may use; every field is optional."""

    supported_apps: set[str] | None = None
    idp_group_size: Callable[[str], int] | None = None
    # app -> requirements of open coverage gaps (for example a higher plan for SCIM)
    gap_requirements: dict[str, list[str]] = field(default_factory=dict)
    # C4 (#10): optional LastUse reader (target, person_id) -> Usage | None
    last_use: Callable[[GrantTarget, str], Usage | None] | None = None


def parse_yaml(text: str) -> Spec:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SpecError(f"the YAML is not valid: {exc}") from None
    return parse_spec(data)


def _access_key(person_id: str, target: GrantTarget) -> str:
    return "|".join((
        person_id,
        target.app,
        target.path,
        target.group,
        target.binding or "",
        target.scope or "",
        target.role or "",
        target.pool or "",
        target.principal_group or "",
        target.expected_ou or "",
    ))


def _matches(baseline: Baseline, people: list[Person], errors: dict[str, str]) -> list[Person]:
    # #61: a missing value is no match during a pass. An attribute that no
    # person in the directory has is most likely a wrong name: say so here.
    seen = {k for p in people for k, v in (p.attributes or {}).items() if v is not None and str(v).strip()}
    nobody = sorted(when_attributes(baseline.when) - seen) if people else []
    if nobody:
        errors.setdefault(baseline.id, f"unknown attribute: no person has {', '.join(nobody)}")
    out = []
    for person in people:
        try:
            if evaluate_when(baseline.when, person.attributes):
                out.append(person)
        except SpecError as exc:
            errors.setdefault(baseline.id, str(exc))
    return out


def _expected(spec: Spec, people: list[Person],
              errors: dict[str, str]) -> tuple[dict[str, dict[str, Any]], dict[str, list[Person]]]:
    """access key -> {baselines, target, person}; plus matched people per baseline."""
    access: dict[str, dict[str, Any]] = {}
    matched: dict[str, list[Person]] = {}
    for baseline in spec.baselines:
        people_in = _matches(baseline, people, errors)
        matched[baseline.id] = people_in
        for target in baseline.grants:
            for person in people_in:
                key = _access_key(person.id, target)
                entry = access.setdefault(key, {"baselines": [], "target": target, "person": person})
                entry["baselines"].append(baseline.id)
    return access, matched


def _person(person: Person) -> dict[str, Any]:
    return {"id": person.id, "name": person.name, "email": person.email}


def _usage_text(target: GrantTarget, person_id: str, context: DiffContext) -> str:
    """#10: non-verdict last-use label for a gained or lost grant."""
    if context.last_use is None:
        return "usage not read"
    try:
        usage = context.last_use(target, person_id)
    except Exception:
        return "usage not read"
    if usage is None:
        return "usage not read"
    if usage.at is not None:
        return f"last used {usage.at:%Y-%m-%d}"
    return "never used"


def _row(entry: dict[str, Any], baselines: list[str], usage: str | None = None) -> dict[str, Any]:
    target: GrantTarget = entry["target"]
    row: dict[str, Any] = {
        "person": _person(entry["person"]),
        "app": target.app,
        "path": target.path,
        "group": target.group,
        "chain": chain_label(target),
        "baselines": baselines,
    }
    if usage is not None:
        row["usage"] = usage
    return row


# (app, path, group, binding, scope, role, pool, principal_group)
_TargetKey = tuple[str, str, str, str | None, str | None, str | None, str | None, str | None]


def _targets(baseline: Baseline) -> set[_TargetKey]:
    return {(t.app, t.path, t.group, t.binding, t.scope, t.role, t.pool, t.principal_group) for t in baseline.grants}


def _target_text(t: _TargetKey) -> str:
    app, path, group, binding, scope, _role, pool, _principal = t
    text = f"{app}:{group}"
    if path != "auto":
        text += f" ({path})"
    if binding:
        text += f" {binding} on {scope}"
    if pool:
        text += f" via pool {pool}"
    return text


def diff_specs(current: Spec, proposed: Spec, people: list[Person],
               context: DiffContext | None = None) -> dict[str, Any]:
    context = context or DiffContext()
    active = [p for p in people if p.status == "active"]
    errors_now: dict[str, str] = {}
    errors_next: dict[str, str] = {}
    before, matched_before = _expected(current, active, errors_now)
    after, matched_after = _expected(proposed, active, errors_next)

    gains = [
        _row(after[k], after[k]["baselines"], _usage_text(after[k]["target"], after[k]["person"].id, context))
        for k in sorted(after.keys() - before.keys())
    ]
    losses = [
        _row(before[k], before[k]["baselines"], _usage_text(before[k]["target"], before[k]["person"].id, context))
        for k in sorted(before.keys() - after.keys())
    ]
    moved = []
    for key in sorted(before.keys() & after.keys()):
        if sorted(before[key]["baselines"]) != sorted(after[key]["baselines"]):
            row = _row(after[key], after[key]["baselines"])
            row["from_baselines"] = before[key]["baselines"]
            moved.append(row)

    cur = {b.id: b for b in current.baselines}
    nxt = {b.id: b for b in proposed.baselines}
    baselines = []
    for bid in list(dict.fromkeys([*cur, *nxt])):
        old, new = cur.get(bid), nxt.get(bid)
        entry: dict[str, Any] = {"id": bid}
        if old is None:
            entry["change"] = "added"
        elif new is None:
            entry["change"] = "removed"
        elif old.when != new.when or _targets(old) != _targets(new):
            entry["change"] = "modified"
        else:
            entry["change"] = "unchanged"
        entry["when"] = {"from": old.when if old else None, "to": new.when if new else None}
        old_t, new_t = (_targets(old) if old else set()), (_targets(new) if new else set())
        entry["targets_added"] = sorted(_target_text(t) for t in new_t - old_t)
        entry["targets_removed"] = sorted(_target_text(t) for t in old_t - new_t)
        entry["matched"] = {
            "from": len(matched_before.get(bid, [])) if old else None,
            "to": len(matched_after.get(bid, [])) if new else None,
        }
        baselines.append(entry)

    chains: dict[str, dict[str, Any]] = {}
    for side, access in (("from", before), ("to", after)):
        for entry in access.values():
            chain = chain_label(entry["target"])
            chains.setdefault(chain, {"chain": chain, "from": 0, "to": 0})[side] += 1

    risks = _risks(current, proposed, active, gains, losses, baselines, matched_after,
                   errors_next, context)
    return {
        "tenant": {"from": current.tenant, "to": proposed.tenant},
        "sla_minutes": {"from": current.sla_minutes, "to": proposed.sla_minutes},
        "summary": {
            "people": len(active),
            "grants": {"from": len(before), "to": len(after)},
            "gains": len(gains),
            "losses": len(losses),
            "moved": len(moved),
            "people_gaining": len({g["person"]["id"] for g in gains}),
            "people_losing": len({g["person"]["id"] for g in losses}),
            "baselines_changed": sum(1 for b in baselines if b["change"] != "unchanged"),
            "risks": {level: sum(1 for r in risks if r["level"] == level) for level in RISK_ORDER},
            "changed": bool(gains or losses or moved
                            or any(b["change"] != "unchanged" for b in baselines)
                            or current.sla_minutes != proposed.sla_minutes
                            or current.leaver_sla_minutes != proposed.leaver_sla_minutes
                            or current.connector_grace_minutes != proposed.connector_grace_minutes
                            or current.tenant != proposed.tenant),
        },
        "baselines": baselines,
        "gains": gains,
        "losses": losses,
        "moved": moved,
        "chains": sorted(chains.values(), key=lambda c: c["chain"]),
        "risks": risks,
    }


def _risk(level: str, code: str, message: str, baseline: str | None = None) -> dict[str, Any]:
    return {"level": level, "code": code, "message": message, "baseline_id": baseline}


def _risks(current: Spec, proposed: Spec, people: list[Person], gains: list[dict[str, Any]],
           losses: list[dict[str, Any]], baselines: list[dict[str, Any]], matched: dict[str, list[Person]],
           errors: dict[str, str], context: DiffContext) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    if current.tenant != proposed.tenant:
        risks.append(_risk("high", "tenant_change",
                           f"The tenant changes from {current.tenant} to {proposed.tenant}."))
    for bid, message in errors.items():
        risks.append(_risk("high", "invalid_when",
                           f"The rule of {bid} cannot be evaluated: {message}.", bid))
    for entry in baselines:
        if entry["change"] == "removed":
            risks.append(_risk("high", "baseline_removed",
                               f"Baseline {entry['id']} is removed. Its people stop being checked.",
                               entry["id"]))
    if losses:
        people_losing = sorted({row["person"]["name"] for row in losses})
        shown = ", ".join(people_losing[:5]) + (" and others" if len(people_losing) > 5 else "")
        risks.append(_risk("high", "removal",
                           f"{len(people_losing)} {'person loses' if len(people_losing) == 1 else 'people lose'} "
                           f"{len(losses)} {'grant' if len(losses) == 1 else 'grants'}: {shown}."))
    if len(gains) > LARGE_GAIN:
        risks.append(_risk("medium", "large_gain",
                           f"{len(gains)} new grants. Make sure that the rules are not too broad."))
    total = len(people)
    for baseline in proposed.baselines:
        count = len(matched.get(baseline.id, []))
        if total and count >= BROAD_MIN_PEOPLE and count / total >= BROAD_SHARE:
            risks.append(_risk("medium", "broad_when",
                               f"Baseline {baseline.id} matches {count} of {total} people "
                               f"({round(100 * count / total)}%). Make sure that this is intended.",
                               baseline.id))
    old_targets = {(b.id, t) for b in current.baselines for t in b.grants}
    for baseline in proposed.baselines:
        for target in baseline.grants:
            new = (baseline.id, target) not in old_targets
            if context.supported_apps is not None and target.app not in context.supported_apps:
                risks.append(_risk("high", "no_connector",
                                   f"No selected connector reads {target.app}. Grants to "
                                   f"{target.group} cannot be verified.", baseline.id))
            if not new:
                continue
            requirements = context.gap_requirements.get(target.app, [])
            if requirements and not gap_free(target.app, target.path):
                risks.append(_risk("low", "coverage_gap",
                                   f"{target.app}:{target.group} has steps that the current plan "
                                   f"cannot read. To read them: {requirements[0]}.", baseline.id))
            if context.idp_group_size is not None and matched.get(baseline.id):
                try:
                    size = context.idp_group_size(target.group)
                except Exception:
                    size = None
                if size == 0:
                    risks.append(_risk("medium", "empty_group",
                                       f"{idp_title()} group {target.group} has no members now. A rule or a push "
                                       f"must add {len(matched[baseline.id])} people before the grant works.",
                                       baseline.id))
    if current.sla_minutes != proposed.sla_minutes:
        risks.append(_risk("low", "sla_change",
                           f"The SLA changes from {current.sla_minutes} to {proposed.sla_minutes} minutes."))
    # Same risk text once; most severe first.
    unique = {(r["level"], r["code"], r["message"]): r for r in risks}
    return sorted(unique.values(), key=lambda r: (RISK_ORDER[r["level"]], r["code"], r["message"]))


# -- text output (CLI, pull request comments) ------------------------------------


# #43: names and groups come from vendors. In a Markdown cell, characters that
# start syntax (a link, an @mention, a table bar, HTML) become CommonMark
# character references, which show as the same text and do nothing.
_MD_SPECIAL = frozenset("\\`*_{}[]()<>#+!|~@&")


def md(text: object) -> str:
    """Text for a Markdown table cell or list item: shown as written, never as Markdown or HTML."""
    out = []
    for char in " ".join(str(text if text is not None else "").split()):
        out.append(f"&#{ord(char)};" if char in _MD_SPECIAL else char)
    return "".join(out)


def to_markdown(diff: dict[str, Any]) -> str:
    s = diff["summary"]
    lines = ["## Muster: spec preview", ""]
    if not s["changed"]:
        return "\n".join(lines + ["The proposed spec does not change any expected access."])
    lines.append(
        f"**{s['gains']} gains, {s['losses']} losses, {s['moved']} moves** for {s['people']} people · "
        f"grants {s['grants']['from']} → {s['grants']['to']} · "
        f"risks: {s['risks']['high']} high, {s['risks']['medium']} medium, {s['risks']['low']} low"
    )
    if diff["risks"]:
        lines += ["", "### Risks", ""]
        lines += [f"- **{md(r['level'])}** `{r['code']}`: {md(r['message'])}" for r in diff["risks"]]
    changed = [b for b in diff["baselines"] if b["change"] != "unchanged"]
    if changed:
        lines += ["", "### Baselines", "", "| Baseline | Change | Matched | Targets |", "| --- | --- | --- | --- |"]
        for b in changed:
            targets = ", ".join([f"+{md(t)}" for t in b["targets_added"]] + [f"-{md(t)}" for t in b["targets_removed"]])
            matched = f"{b['matched']['from']} → {b['matched']['to']}"
            lines.append(f"| {md(b['id'])} | {md(b['change'])} | {matched} | {targets or '—'} |")
    for title, rows in (("Losses", diff["losses"]), ("Gains", diff["gains"]), ("Moves", diff["moved"])):
        if not rows:
            continue
        show_usage = any("usage" in row for row in rows)
        if show_usage:
            lines += ["", f"### {title}", "", "| Person | App | Group | Chain | Baseline | Last use |", "| --- | --- | --- | --- | --- | --- |"]
        else:
            lines += ["", f"### {title}", "", "| Person | App | Group | Chain | Baseline |", "| --- | --- | --- | --- | --- |"]
        for row in rows[:200]:
            via = ", ".join(md(b) for b in row["baselines"])
            if "from_baselines" in row:
                via = f"{', '.join(md(b) for b in row['from_baselines'])} → {via}"
            if show_usage:
                lines.append(f"| {md(row['person']['name'])} | {md(row['app'])} | {md(row['group'])} | "
                             f"{md(row['chain'])} | {via} | {md(row.get('usage') or 'usage not read')} |")
            else:
                lines.append(f"| {md(row['person']['name'])} | {md(row['app'])} | {md(row['group'])} | "
                             f"{md(row['chain'])} | {via} |")
        if len(rows) > 200:
            lines.append(f"| … {len(rows) - 200} more | | | | |" if not show_usage else f"| … {len(rows) - 200} more | | | | | |")
    return "\n".join(lines)
