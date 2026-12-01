"""Read-only validation against a real tenant.

    python -m muster.validate <connector id> [<connector id> ...] [--out reports]

Builds each named connector from the environment (or .env), runs every read
the product makes, and checks the response fields our code parses against
the real responses: mocks can hold fields a vendor never sends. Writes a
Markdown and a JSON report with counts, field presence and timings only: no
names, emails, ids or tokens (errors are redacted, emails masked).

Read-only: it calls the same read methods as a pass and writes nothing to the
vendor or to the database.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import settings
from .connectors.base import NON_VERDICT_KINDS, Person
from .connectors.plugin import (
    Account,
    AccountSource,
    ChangeLog,
    ResponseContract,
    TestReadable,
    TestReadContext,
    discover_plugins,
    instance_for,
)
from .redaction import redact
from .spec import GrantTarget

# #38: a match starts only where a word starts, so a long run of address characters is linear, not quadratic.
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _safe(text: object, limit: int = 300) -> str:
    return EMAIL.sub("{email}", redact(str(text), limit))


@dataclass
class Check:
    name: str
    state: str  # ok | warn | fail | skip
    detail: str
    ms: int = 0


@dataclass
class FieldResult:
    endpoint: str
    field: str
    required: bool
    present: int
    total: int

    @property
    def ratio(self) -> float:
        return self.present / self.total if self.total else 0.0


def _has(row: dict[str, Any], dotted: str) -> bool:
    node: object = row
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


@dataclass
class Report:
    plugin: str
    started: str
    checks: list[Check] = field(default_factory=list)
    fields: list[FieldResult] = field(default_factory=list)
    facts: dict[str, object] = field(default_factory=dict)

    @property
    def state(self) -> str:
        states = {c.state for c in self.checks}
        if "fail" in states or any(f.required and f.ratio < 1 for f in self.fields):
            return "fail"
        return "warn" if "warn" in states else "ok"


def _timed(report: Report, name: str, fn: Callable[[], tuple[str, str]]) -> None:
    start = time.perf_counter()
    try:
        state, detail = fn()
    except Exception as exc:
        state, detail = "fail", f"{type(exc).__name__}: {exc}"
    report.checks.append(Check(name, state, _safe(detail), int((time.perf_counter() - start) * 1000)))


def validate_plugin(plugin_id: str, instance: object, groups: Iterable[str] = ()) -> Report:
    """Every read the product makes with this connector, read-only."""
    report = Report(plugin_id, datetime.now(UTC).isoformat(timespec="seconds"))

    if isinstance(instance, TestReadable):
        def test_read() -> tuple[str, str]:
            result = instance.test_read(TestReadContext(groups=tuple(groups)))
            states = Counter(c.state for c in result.checks)
            for c in result.checks:
                report.checks.append(Check(f"test read · {c.name}",
                                           {"ok": "ok", "error": "fail", "unavailable": "warn"}.get(c.state, "skip"),
                                           _safe(c.detail)))
            if result.missing_scopes:
                report.facts["missing_scopes"] = list(result.missing_scopes)
            return ("fail" if states.get("error") else "ok"), ", ".join(f"{n} {s}" for s, n in states.items())
        _timed(report, "test read", test_read)

    spec = discover_plugins().get(plugin_id)
    for contract in (spec.contracts if spec is not None else ()):
        def run_contract(contract: ResponseContract = contract) -> tuple[str, str]:
            rows = [r for r in contract.sample(instance) if contract.keep(r)]
            for dotted, required in contract.fields:
                present = sum(1 for r in rows if _has(r, dotted))
                report.fields.append(FieldResult(contract.endpoint, dotted, required, present, len(rows)))
            missing = [f.field for f in report.fields
                       if f.endpoint == contract.endpoint and f.required and f.ratio < 1]
            if not rows:
                return "warn", "no rows to check"
            if missing:
                return "fail", f"{len(rows)} rows; required fields missing in some rows: {', '.join(missing)}"
            return "ok", f"{len(rows)} rows; every required field present"
        _timed(report, f"fields · {contract.endpoint}", run_contract)

    # The synthetic connector's probes take a person id, not a person: its
    # seat and exit reads are not vendor reads, so they are not checked here.
    probes = plugin_id != "demo_data"

    if isinstance(instance, AccountSource):
        accounts: list[Account] = []

        def list_accounts() -> tuple[str, str]:
            accounts.extend(instance.accounts())
            statuses = Counter(a.status for a in accounts)
            with_email = sum(1 for a in accounts if a.email)
            groups_read = sum(1 for a in accounts if a.groups is not None)
            report.facts["accounts"] = dict(statuses)
            report.facts["accounts_with_email"] = with_email
            report.facts["groups_readable"] = bool(accounts) and groups_read == len(accounts)
            state = "ok" if accounts and with_email == len(accounts) else "warn"
            return state, (f"{len(accounts)} accounts ({', '.join(f'{n} {s}' for s, n in statuses.items())}); "
                           f"{with_email} with an email; groups "
                           + ("readable" if report.facts["groups_readable"] else "not readable (plan or scope)"))
        _timed(report, "accounts (people directory)", list_accounts)

        observe = getattr(instance, "observe", None) if probes else None
        active = next((a for a in accounts if a.status == "active" and a.email), None)
        if callable(observe) and active is not None:
            def seat() -> tuple[str, str]:
                person = Person("validation", "validation", active.email, "active", {})
                obs = observe(GrantTarget(app=plugin_id, group="validation-seat", path="seat"), person)
                # Evidence steps never decide a result; report the verdict steps.
                states = [f"{s.kind} {s.status}" for s in obs.stages if s.kind not in NON_VERDICT_KINDS]
                ok = all(s.status == "ok" for s in obs.stages if s.kind not in NON_VERDICT_KINDS)
                return ("ok" if ok and states else "warn"), f"seat check of one active account: {', '.join(states)}"
            _timed(report, "observe · seat of an active account", seat)

        # App-side groups (the plugin's group path): a member must read as
        # present and a non-member as missing, on real data.
        group_path = getattr(discover_plugins().get(plugin_id), "group_path", None)
        grouped = next((a for a in accounts if a.groups and a.email), None)
        if callable(observe) and group_path and grouped is not None and grouped.groups:
            handle = grouped.groups[0].lstrip("@")
            outsider = next((a for a in accounts if a.status == "active" and a.email
                             and handle not in [g.lstrip("@") for g in (a.groups or ())]), None)

            def usergroup() -> tuple[str, str]:
                target = GrantTarget(app=plugin_id, group=handle, path=group_path)

                def status(account: Account) -> str:
                    obs = observe(target, Person("validation", "validation", account.email, "active", {}))
                    return next((s.status for s in obs.stages if s.kind == group_path), "none")

                member = status(grouped)
                parts = [f"a member reads as {member}"]
                ok = member == "ok"
                if outsider is not None:
                    other = status(outsider)
                    parts.append(f"a non-member reads as {other}")
                    ok = ok and other == "drift"
                return ("ok" if ok else "fail"), "; ".join(parts)
            _timed(report, "observe · user group membership", usergroup)

        exit_probe = getattr(instance, "observe_exit", None) if probes else None
        gone = next((a for a in accounts if a.status != "active" and a.email), None)
        if callable(exit_probe):
            if gone is None:
                report.checks.append(Check("observe exit · a deactivated account", "skip",
                                           "no deactivated account in this tenant"))
            else:
                def exit_read() -> tuple[str, str]:
                    person = Person("validation", "validation", gone.email, "deprovisioned", {})
                    obs = exit_probe(GrantTarget(app=plugin_id, group="validation-seat", path="seat"), person)
                    states = [s.status for s in obs.stages]
                    return ("ok" if obs.actual == "removed" else "fail"), \
                        f"exit read of one deactivated account: {obs.actual} ({', '.join(states)})"
                _timed(report, "observe exit · a deactivated account", exit_read)

    people = getattr(instance, "people", None)
    if callable(people) and plugin_id != "demo_data":
        def read_people() -> tuple[str, str]:
            rows = people()
            statuses = Counter(p.status for p in rows)
            report.facts["people"] = dict(statuses)
            return ("ok" if rows else "warn"), f"{len(rows)} people ({', '.join(f'{n} {s}' for s, n in statuses.items())})"
        _timed(report, "directory · people", read_people)

    if isinstance(instance, ChangeLog):
        def changes() -> tuple[str, str]:
            until = datetime.now(UTC).replace(tzinfo=None)
            events = instance.changes(until - timedelta(hours=24), until)
            signals = Counter(e.signal for e in events if e.signal)
            report.facts["changes_24h"] = len(events)
            report.facts["change_signals_24h"] = dict(signals)
            return "ok", f"{len(events)} events in 24 h" + (f"; signals {dict(signals)}" if signals else "")
        _timed(report, "change log · last 24 h", changes)

    return report


def to_markdown(report: Report, version: str) -> str:
    icon = {"ok": "OK", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    lines = [
        f"# Validation: {report.plugin}",
        "",
        f"Muster {version} · {report.started} · result **{icon[report.state]}**",
        "",
        "Read-only. Counts, field presence and timings only: no names, emails, ids or tokens.",
        "",
        "## Checks",
        "",
        "| Check | Result | Detail | ms |",
        "|---|---|---|---|",
    ]
    for c in report.checks:
        lines.append(f"| {c.name} | {icon[c.state]} | {c.detail.replace('|', '/')} | {c.ms} |")
    if report.fields:
        lines += ["", "## Fields our code reads", "", "| Endpoint | Field | Required | Present |", "|---|---|---|---|"]
        for f in report.fields:
            mark = "" if not f.required or f.ratio == 1 else " **missing**"
            lines.append(f"| {f.endpoint} | `{f.field}` | {'yes' if f.required else 'no'} | "
                         f"{f.present}/{f.total}{mark} |")
    if report.facts:
        lines += ["", "## Facts", "", "```json", json.dumps(report.facts, indent=2, sort_keys=True), "```"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    from .api import get_spec

    parser = argparse.ArgumentParser(prog="muster.validate", description=__doc__.split("\n\n")[0])
    parser.add_argument("plugins", nargs="+", help="integration ids, as Settings > Integrations lists them")
    parser.add_argument("--out", default="reports", help="report directory (default: reports)")
    args = parser.parse_args(argv)

    eff = settings.model_copy(update={"plugins": ",".join(args.plugins)})
    try:
        spec_groups: dict[str, list[str]] = {t.app: [] for b in get_spec().baselines for t in b.grants}
        for b in get_spec().baselines:
            for t in b.grants:
                spec_groups[t.app].append(t.group)
    except Exception:
        spec_groups = {}

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    worst = "ok"
    for plugin_id in args.plugins:
        try:
            instance = instance_for(plugin_id, eff)
        except Exception as exc:
            print(f"{plugin_id}: cannot build the connector: {_safe(exc)}", file=sys.stderr)
            worst = "fail"
            continue
        report = validate_plugin(plugin_id, instance, spec_groups.get(plugin_id, []))
        base = out / f"validation-{plugin_id}-{stamp}"
        base.with_suffix(".md").write_text(to_markdown(report, __version__), encoding="utf-8")
        base.with_suffix(".json").write_text(json.dumps({
            "version": __version__, "plugin": report.plugin, "started": report.started, "result": report.state,
            "checks": [c.__dict__ for c in report.checks],
            "fields": [{**f.__dict__, "ratio": round(f.ratio, 3)} for f in report.fields],
            "facts": report.facts,
        }, indent=2), encoding="utf-8")
        print(f"{plugin_id}: {report.state.upper()} -> {base.with_suffix('.md')}")
        if report.state == "fail" or (report.state == "warn" and worst == "ok"):
            worst = report.state
    return 1 if worst == "fail" else 0


if __name__ == "__main__":
    raise SystemExit(main())
