"""Short CLI for Muster (`muster`).

Usage:
    muster scan --once [--open] [--demo] [--output <file>] [--format html|json|markdown]
    muster diff <spec.yaml> [--base <file>] [--url <muster url>] [--format markdown|json]
    muster trace <email> [--app <app>] [--url <muster url>] [--format text|json]
    muster mcp [--url <muster url>]

Reads the API token from ``MUSTER_TOKEN`` (or ``MUSTER_API_TOKEN``).
Exit codes: 0 = ok / no changes, 1 = changes / failing tests, 2 = errors.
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


def _run_scan(args: argparse.Namespace) -> int:
    from .connectors import ConnectorError
    from .scan import open_report_in_browser, run_ephemeral_scan, write_html_report
    from .scan_report import render_markdown_report
    from .spec import SpecError

    try:
        snapshot = run_ephemeral_scan(
            demo=bool(args.demo),
            connectors=args.connectors,
            spec_path=args.spec,
        )
    except (ConnectorError, OSError, RuntimeError, SpecError, ValueError) as exc:
        print(f"muster scan error: {exc}", file=sys.stderr)
        return 2

    summary = snapshot.get("summary") or {}
    failing = int(summary.get("failing") or 0)
    pending = int(summary.get("pending") or 0)
    passing = int(summary.get("passing") or 0)
    total = int(summary.get("total") or 0)

    if args.format == "json":
        payload = json.dumps(snapshot, indent=2)
        if args.output:
            target = Path(args.output).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload, encoding="utf-8")
            print(f"Muster JSON report written to {target}")
        else:
            print(payload)
    elif args.format == "markdown":
        md = render_markdown_report(snapshot)
        if args.output:
            target = Path(args.output).expanduser().resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(md, encoding="utf-8")
            print(f"Muster Markdown report written to {target}")
        else:
            print(md)
    else:
        report_path = write_html_report(snapshot, args.output)
        print(
            f"Muster scan complete ({total} tests: {failing} failing, {pending} pending, {passing} passing) -> {report_path}"
        )
        if args.open:
            open_report_in_browser(report_path)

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

    scan_parser = sub.add_parser(
        "scan",
        help="Run a one-shot ephemeral scan and generate a self-contained HTML, Markdown, or JSON report",
    )
    scan_parser.add_argument(
        "--once",
        action="store_true",
        default=True,
        help="Run a single ephemeral pass and exit (default behavior)",
    )
    scan_parser.add_argument(
        "--open",
        action="store_true",
        help="Open the generated HTML report in your default browser",
    )
    scan_parser.add_argument(
        "--demo",
        action="store_true",
        help="Run against bundled Acme demo data (no credentials required)",
    )
    scan_parser.add_argument(
        "--connectors",
        help="Comma-separated connector IDs (overrides MUSTER_CONNECTORS)",
    )
    scan_parser.add_argument(
        "--spec",
        help="Optional path to a baseline spec YAML (zero-YAML discovery used if omitted)",
    )
    scan_parser.add_argument(
        "--output",
        "-o",
        help="Output file path (default: temporary HTML file or stdout for json/markdown)",
    )
    scan_parser.add_argument(
        "--format",
        choices=("html", "json", "markdown"),
        default="html",
        help="Output format (default: html)",
    )

    mcp_parser = sub.add_parser("mcp", help="Run the built-in read-only MCP server over stdio")
    mcp_parser.add_argument("--url", help="Muster URL (default: MUSTER_URL or http://127.0.0.1:8080)")

    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2

    if args.command == "scan":
        return _run_scan(args)
    if args.command == "diff":
        return _run_diff(args, client=client)
    if args.command == "trace":
        return _run_trace(args, client=client)
    if args.command == "mcp":
        return _run_mcp(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
