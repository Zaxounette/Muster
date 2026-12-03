"""Short CLI for Muster (`muster`).

Usage:
    muster diff <spec.yaml> [--base <file>] [--url <muster url>] [--format markdown|json]
    muster trace <email> [--app <app>] [--url <muster url>] [--format text|json]
    muster mcp [--url <muster url>]

Reads the API token from ``MUSTER_TOKEN`` (or ``MUSTER_API_TOKEN``).
Exit codes: 0 = ok / no changes, 1 = changes / failing trace, 2 = errors.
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


def _post_preview(
    url: str,
    proposed: str,
    base: str | None,
    fmt: str,
    token: str,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    endpoint = f"{url.rstrip('/')}/api/v1/spec/preview"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    payload = {"proposed": proposed, "current": base}
    if client is not None:
        response = client.post(endpoint, params={"format": fmt}, json=payload, headers=headers)
    else:
        response = bounded_http.post(
            endpoint, params={"format": fmt}, json=payload, headers=headers, timeout=60,
        )
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = response.text[:300]
        raise RuntimeError(f"server returned HTTP {response.status_code}: {detail}")
    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("server returned a non-object JSON response")
    return data


def _run_diff(args: argparse.Namespace, *, client: httpx.Client | None = None) -> int:
    try:
        proposed = Path(args.spec).read_text(encoding="utf-8")
        base = Path(args.base).read_text(encoding="utf-8") if args.base else None
        url = args.url or os.environ.get("MUSTER_URL") or "http://127.0.0.1:8080"
        token = os.environ.get("MUSTER_TOKEN") or os.environ.get("MUSTER_API_TOKEN") or ""
        data = _post_preview(url, proposed, base, args.format, token, client=client)
    except (OSError, RuntimeError, httpx.HTTPError, ValueError) as exc:
        print(f"muster diff error: {exc}", file=sys.stderr)
        return 2

    if args.format == "markdown":
        print(data.get("markdown") or "")
    else:
        print(json.dumps(data, indent=2))
    changed = bool((data.get("summary") or {}).get("changed"))
    return 1 if changed else 0


def _run_trace(args: argparse.Namespace, *, client: httpx.Client | None = None) -> int:
    from .trace_cli import fetch_person_trace, format_trace_text

    try:
        url = args.url or os.environ.get("MUSTER_URL") or "http://127.0.0.1:8080"
        token = os.environ.get("MUSTER_TOKEN") or os.environ.get("MUSTER_API_TOKEN") or ""
        trace = fetch_person_trace(url, args.email, app=args.app, token=token, client=client)
    except (RuntimeError, httpx.HTTPError, ValueError) as exc:
        print(f"muster trace error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(trace, indent=2))
    else:
        print(format_trace_text(trace))
    failing = int((trace.get("summary") or {}).get("failing") or 0)
    return 1 if failing > 0 else 0


def _run_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import run_stdio_server

    url = args.url or os.environ.get("MUSTER_URL") or "http://127.0.0.1:8080"
    token = os.environ.get("MUSTER_TOKEN") or os.environ.get("MUSTER_API_TOKEN") or ""
    return run_stdio_server(url=url, token=token)


def main(argv: list[str] | None = None, *, client: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(prog="muster", description="Muster CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    diff_parser = sub.add_parser("diff", help="Diff a proposed spec against the current spec")
    diff_parser.add_argument("spec", help="Path to the proposed spec YAML")
    diff_parser.add_argument("--base", help="Optional path to the base spec YAML")
    diff_parser.add_argument("--url", help="Muster URL (default: MUSTER_URL or http://127.0.0.1:8080)")
    diff_parser.add_argument("--format", choices=("markdown", "json"), default="markdown")

    trace_parser = sub.add_parser("trace", help="Trace a person's access chains hop by hop")
    trace_parser.add_argument("email", help="Person's email address")
    trace_parser.add_argument("--app", help="Optional app filter (e.g. slack, gcp, workspace)")
    trace_parser.add_argument("--url", help="Muster URL (default: MUSTER_URL or http://127.0.0.1:8080)")
    trace_parser.add_argument("--format", choices=("text", "json"), default="text")

    mcp_parser = sub.add_parser("mcp", help="Run the built-in read-only MCP server over stdio")
    mcp_parser.add_argument("--url", help="Muster URL (default: MUSTER_URL or http://127.0.0.1:8080)")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    if args.command == "diff":
        return _run_diff(args, client=client)
    if args.command == "trace":
        return _run_trace(args, client=client)
    if args.command == "mcp":
        return _run_mcp(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
