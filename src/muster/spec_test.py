"""Baseline unit tests: personas that state the expected access (B2).

    python -m muster.spec_test spec.yaml personas.yaml
        [--format markdown|json] [--output out.md]

No directory read, no connector, no server: only the spec's `when` rules.
A persona file:

    personas:
      - name: Sales rep in EMEA
        attributes: {department: Sales, region: EMEA, workerType: Employee}
        gets: [slack/sales-emea, workspace/emea-oncall]   # app/group
        never: [gcp/eng-platform]
        only: false          # true: gets is all the access, nothing more
        baselines: [sales-emea, emea-oncall]   # optional: exactly these match

Exit code 0 when every persona passes, 2 when one fails, 1 on an error.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .spec import Spec, SpecError, evaluate_when, load_spec, when_attributes

PERSONA_KEYS = {"name", "attributes", "gets", "never", "only", "baselines"}


@dataclass(frozen=True)
class Persona:
    name: str
    attributes: dict[str, Any]
    gets: tuple[str, ...] = ()
    never: tuple[str, ...] = ()
    only: bool = False
    baselines: tuple[str, ...] | None = None


@dataclass
class PersonaResult:
    name: str
    matched: list[str]
    access: list[str]
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems


def _grant_list(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SpecError(f"{where} must be a list of app/group")
    out = []
    for item in value:
        app, sep, group = item.strip().partition("/")
        if not sep or not app or not group:
            raise SpecError(f"{where}: '{item}' is not app/group")
        out.append(f"{app.strip().lower()}/{group.strip().lower()}")
    return tuple(out)


def parse_personas(data: Any) -> list[Persona]:
    if not isinstance(data, dict) or not isinstance(data.get("personas"), list):
        raise SpecError("the persona file must have a 'personas' list")
    if set(data) - {"personas"}:
        raise SpecError(f"unknown keys: {', '.join(sorted(set(data) - {'personas'}))}")
    personas = []
    for index, raw in enumerate(data["personas"], start=1):
        where = f"persona {index}"
        if not isinstance(raw, dict):
            raise SpecError(f"{where} must be a mapping")
        unknown = set(raw) - PERSONA_KEYS
        if unknown:
            raise SpecError(f"{where}: unknown keys: {', '.join(sorted(unknown))}")
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            raise SpecError(f"{where}: name is required")
        where = f"persona '{name}'"
        attributes = raw.get("attributes")
        if not isinstance(attributes, dict):
            raise SpecError(f"{where}: attributes must be a mapping")
        only = raw.get("only", False)
        if not isinstance(only, bool):
            raise SpecError(f"{where}: only must be true or false")
        baselines = raw.get("baselines")
        if baselines is not None and (not isinstance(baselines, list)
                                      or not all(isinstance(b, str) for b in baselines)):
            raise SpecError(f"{where}: baselines must be a list of baseline ids")
        personas.append(Persona(
            name=name.strip(), attributes=dict(attributes),
            gets=_grant_list(raw.get("gets"), f"{where}: gets"),
            never=_grant_list(raw.get("never"), f"{where}: never"),
            only=only, baselines=tuple(baselines) if baselines is not None else None))
    return personas


def _key(app: str, group: str) -> str:
    return f"{app.lower()}/{group.lower()}"


def run(spec: Spec, personas: list[Persona]) -> list[PersonaResult]:
    granted_by_spec = {_key(t.app, t.group) for b in spec.baselines for t in b.grants}
    baseline_ids = {b.id for b in spec.baselines}
    results = []
    for persona in personas:
        matched, unread = [], []
        for baseline in spec.baselines:
            # #61: a missing value is no match in a pass; a persona should set every attribute it is tested on.
            unset = sorted(n for n in when_attributes(baseline.when)
                           if persona.attributes.get(n) is None or str(persona.attributes.get(n)).strip() == "")
            if unset:
                unread.append(f"baseline {baseline.id}: unknown attribute: {', '.join(unset)}; "
                              "set it in the persona's attributes")
                continue
            try:
                if evaluate_when(baseline.when, persona.attributes):
                    matched.append(baseline)
            except SpecError as exc:
                # Most often an attribute that the persona does not set.
                unread.append(f"baseline {baseline.id}: {exc}; set it in the persona's attributes")
        access = sorted({_key(t.app, t.group) for b in matched for t in b.grants})
        result = PersonaResult(persona.name, [b.id for b in matched], access, list(unread))
        for grant in persona.gets:
            if grant not in granted_by_spec:
                result.problems.append(f"no baseline in the spec gives {grant}")
            elif grant not in access:
                result.problems.append(f"does not get {grant}")
        for grant in persona.never:
            if grant not in granted_by_spec:
                result.problems.append(f"no baseline in the spec gives {grant}")
            elif grant in access:
                result.problems.append(f"gets {grant}, which it must never get")
        if persona.only:
            extra = sorted(set(access) - set(persona.gets))
            if extra:
                result.problems.append("gets more than the list: " + ", ".join(extra))
        if persona.baselines is not None:
            unknown = sorted(set(persona.baselines) - baseline_ids)
            if unknown:
                result.problems.append("no baseline with id " + ", ".join(unknown))
            elif sorted(persona.baselines) != sorted(result.matched):
                result.problems.append(f"matches {', '.join(result.matched) or 'no baseline'}, "
                                       f"not {', '.join(persona.baselines) or 'no baseline'}")
        results.append(result)
    return results


def to_markdown(results: list[PersonaResult]) -> str:
    failed = [r for r in results if not r.passed]
    lines = ["## Baseline unit tests", "",
             f"{len(results) - len(failed)} of {len(results)} personas pass.", ""]
    for r in results:
        mark = "PASS" if r.passed else "FAIL"
        lines.append(f"- **{mark}** {r.name}: {', '.join(r.access) or 'no access'}")
        lines += [f"  - {p}" for p in r.problems]
    return "\n".join(lines) + "\n"


def to_json(results: list[PersonaResult]) -> str:
    return json.dumps({"passed": all(r.passed for r in results), "personas": [
        {"name": r.name, "passed": r.passed, "baselines": r.matched, "access": r.access, "problems": r.problems}
        for r in results]}, indent=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="muster.spec_test", description=__doc__.split("\n\n")[0])
    parser.add_argument("spec", help="the spec YAML")
    parser.add_argument("personas", help="the persona YAML")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--output", help="write the report to this file as well")
    args = parser.parse_args(argv)
    try:
        spec = load_spec(args.spec)
        personas = parse_personas(yaml.safe_load(Path(args.personas).read_text(encoding="utf-8")))
        results = run(spec, personas)
    except (OSError, SpecError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    report = to_json(results) if args.format == "json" else to_markdown(results)
    print(report)
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
    return 0 if all(r.passed for r in results) else 2


if __name__ == "__main__":
    sys.exit(main())
