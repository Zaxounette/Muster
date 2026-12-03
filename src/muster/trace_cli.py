"""Traceroute-style CLI helpers for ``muster trace`` (#37)."""

from __future__ import annotations

import urllib.parse
from typing import Any

import httpx

from . import bounded_http

_HOP_TAG = {
    "ok": "OK",
    "pass": "OK",
    "drift": "FAIL",
    "bad": "FAIL",
    "fail": "FAIL",
    "drifted": "FAIL",
    "error": "FAIL",
    "warn": "WARN",
    "unk": "UNK",
    "unknown": "UNK",
    "unverifiable": "UNK",
    "gap": "GAP",
    "not_read": "GAP",
    "skipped": "GAP",
}


def _get_json(
    url: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    token: str = "",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    endpoint = f"{url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if client is not None:
        resp = client.get(endpoint, params=params, headers=headers)
    else:
        resp = bounded_http.get(endpoint, params=params, headers=headers, timeout=30)
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text[:300]
        raise RuntimeError(f"server returned HTTP {resp.status_code}: {detail}")
    data = resp.json()
    if not isinstance(data, dict):
        raise RuntimeError("server returned a non-object JSON response")
    return data


def fetch_person_trace(
    url: str,
    email: str,
    *,
    app: str | None = None,
    token: str = "",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch person details, matching grants, and hop-by-hop chains from Muster."""
    key = email.strip().lower()
    person = _get_json(url, "/api/v1/people/detail", params={"key": key}, token=token, client=client)

    grant_params: dict[str, Any] = {"limit": 1000}
    if app:
        grant_params["app"] = app
    grants_resp = _get_json(url, "/api/v1/grants", params=grant_params, token=token, client=client)

    person_id = str(person.get("person_id") or "")
    matched_grants: list[dict[str, Any]] = []
    for g in grants_resp.get("grants") or []:
        g_email = str(g.get("person_email") or "").strip().lower()
        g_pid = str((g.get("person") or {}).get("id") or g.get("person_id") or "")
        if g_email == key or (person_id and g_pid == person_id):
            matched_grants.append(g)

    detailed_grants: list[dict[str, Any]] = []
    for g in matched_grants:
        if isinstance(g.get("hops"), list) and g.get("hops"):
            detailed_grants.append(g)
            continue
        gid = str(g.get("id") or "")
        if not gid:
            detailed_grants.append(g)
            continue
        encoded_id = urllib.parse.quote(gid, safe="")
        detail = _get_json(url, f"/api/v1/grants/{encoded_id}", token=token, client=client)
        detailed_grants.append(detail)

    passing = sum(1 for g in detailed_grants if g.get("result") == "conformant")
    failing = sum(1 for g in detailed_grants if g.get("result") == "drifted")
    unverifiable = len(detailed_grants) - passing - failing

    return {
        "person": {
            "name": person.get("name") or key,
            "email": person.get("email") or key,
            "person_id": person_id,
            "status": person.get("idp_status") or "unknown",
            "tools": person.get("tools") or [],
        },
        "grants": detailed_grants,
        "summary": {
            "total": len(detailed_grants),
            "passing": passing,
            "failing": failing,
            "unverifiable": unverifiable,
        },
    }


def _person_attrs(person: dict[str, Any]) -> str:
    for tool in person.get("tools") or []:
        if tool.get("app") == "idp":
            attrs = {
                str(a.get("name")): str(a.get("value"))
                for a in (tool.get("attributes") or [])
                if a.get("name") and a.get("value")
            }
            interesting = [
                f"{k}={attrs[k]}"
                for k in ("department", "region", "workerType", "jobLevel")
                if k in attrs
            ]
            return ", ".join(interesting)
    return ""


def format_trace_text(trace: dict[str, Any]) -> str:
    """Format a person trace dict as a traceroute-style terminal report."""
    person = trace.get("person") or {}
    name = str(person.get("name") or "unknown")
    email = str(person.get("email") or "")
    status = str(person.get("status") or "unknown")
    attr_line = _person_attrs(person)

    lines: list[str] = [f"{name} <{email}> [{status}]"]
    if attr_line:
        lines.append(f"  attributes: {attr_line}")

    grants = trace.get("grants") or []
    if not grants:
        lines.append("  (no matching grants)")
    for g in grants:
        baseline = g.get("baseline") or g.get("baseline_id") or "baseline"
        app = g.get("app") or "?"
        group = g.get("group") or g.get("group_name") or "?"
        result = g.get("result") or "unknown"
        proof = g.get("proof") or g.get("proof_strength") or ""
        phase = g.get("phase") or ""
        meta = " | ".join(part for part in (result, proof, phase) if part)
        lines.append(f"\n  {baseline} -> {app}:{group} ({meta})")
        for hop in g.get("hops") or []:
            tag = _HOP_TAG.get(str(hop.get("status") or "").lower(), "UNK")
            h_name = hop.get("name") or hop.get("kind") or "hop"
            detail = hop.get("detail") or ""
            note = hop.get("note") or ""
            line = f"    [{tag}] {h_name}"
            if detail:
                line += f": {detail}"
            lines.append(line)
            if note:
                lines.append(f"           note: {note}")

    summary = trace.get("summary") or {}
    lines.append(
        f"\nSummary: {summary.get('passing', 0)} passing, "
        f"{summary.get('failing', 0)} failing, "
        f"{summary.get('unverifiable', 0)} unverifiable"
    )
    return "\n".join(lines)
