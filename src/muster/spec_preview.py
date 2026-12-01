"""Spec preview from the command line, for CI and pull requests.

    python -m muster.spec_preview proposed.yaml [--base current.yaml]
        [--api https://baseline.example.com | --people people.json | --live]
        [--format markdown|json] [--fail-on high,removal] [--output out.md]

People come from one of three places:

- ``--api URL``: a running Muster server computes the preview with its live
  directory (the token comes from MUSTER_API_TOKEN, a static or tenant API token
  with ``spec:read``). Best for CI: no vendor credentials in the pipeline.
- ``--people FILE``: a JSON list of {id, name, email, status, attributes}.
- ``--live`` (default): the connectors configured by MUSTER_* settings.

Exit code 0 when the preview has no risk listed in ``--fail-on`` (levels such
as ``high`` or codes such as ``removal``), 2 when it has one, 1 on an error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from . import bounded_http
from .connectors.base import Person
from .spec import SpecError
from .specdiff import DiffContext, diff_specs, parse_yaml, to_markdown


def _people(path: str) -> list[Person]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    return [
        Person(str(r["id"]), r.get("name", r["id"]), r.get("email", ""), r.get("status", "active"),
               dict(r.get("attributes") or {}))
        for r in rows
    ]


def _via_api(url: str, proposed: str, base: str | None) -> dict[str, Any]:
    token = os.environ.get("MUSTER_API_TOKEN", "")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = bounded_http.post(
        f"{url.rstrip('/')}/api/v1/spec/preview",
        json={"proposed": proposed, "current": base},
        headers=headers,
        timeout=60,
    )
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = response.text[:300]
        raise RuntimeError(f"the server answered HTTP {response.status_code}: {detail}")
    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("the server answered with a JSON value that is not an object")
    return data


def _local(proposed_text: str, base_text: str, people_file: str | None) -> dict[str, Any]:
    proposed = parse_yaml(proposed_text)
    current = parse_yaml(base_text)
    if people_file:
        return diff_specs(current, proposed, _people(people_file), DiffContext())
    from .config import settings
    from .connectors import build_world

    world = build_world(settings)
    context = DiffContext(
        supported_apps=world.supported_apps(),
        idp_group_size=lambda group: len(world.idp_group(group)),
        last_use=getattr(world, "last_use", None),
    )
    return diff_specs(current, proposed, world.people(), context)


def failing(diff: dict[str, Any], fail_on: list[str]) -> list[dict[str, Any]]:
    wanted = {item.strip() for item in fail_on if item.strip()}
    return [r for r in diff["risks"] if r["level"] in wanted or r["code"] in wanted]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="muster.spec_preview", description=__doc__.split("\n\n")[0])
    parser.add_argument("proposed", help="the proposed spec YAML")
    parser.add_argument("--base", help="the current spec YAML (default: MUSTER_SPEC_PATH)")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--api", help="a Muster URL that computes the preview")
    source.add_argument("--people", help="a JSON file of people")
    source.add_argument("--live", action="store_true", help="read people with the configured connectors")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--fail-on", default="", help="comma-separated risk levels or codes")
    parser.add_argument("--output", help="write the report to this file as well")
    args = parser.parse_args(argv)

    try:
        proposed = Path(args.proposed).read_text(encoding="utf-8")
        base_path = args.base or os.environ.get("MUSTER_SPEC_PATH", "specs/acme.yaml")
        base = Path(base_path).read_text(encoding="utf-8") if (args.base or not args.api) else None
        diff = _via_api(args.api, proposed, base) if args.api else _local(proposed, base or "", args.people)
    except (OSError, SpecError, RuntimeError, httpx.HTTPError, KeyError, ValueError) as exc:
        print(f"spec preview failed: {exc}", file=sys.stderr)
        return 1

    report = to_markdown(diff) if args.format == "markdown" else json.dumps(diff, indent=2)
    print(report)
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
    hits = failing(diff, args.fail_on.split(",")) if args.fail_on else []
    if hits:
        print(f"\n{len(hits)} risk(s) match --fail-on {args.fail_on}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
