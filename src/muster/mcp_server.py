"""Strictly read-only MCP (Model Context Protocol) server over stdio (#37).

Exposes a fixed allowlist of read-only Muster GET endpoints as MCP tools using
pure Python stdlib JSON-RPC 2.0 over stdin/stdout (protocol version 2024-11-05).
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Callable
from collections.abc import Set as AbstractSet
from typing import Any, TextIO

import httpx

from . import bounded_http

log = logging.getLogger("muster.mcp_server")

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "muster-readonly", "version": "0.1.0"}
_MAX_TEXT_CHARS = 60_000
_SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

_ALLOWED_PATHS = frozenset({
    "/api/v1/overview",
    "/api/v1/people/detail",
    "/api/v1/grants",
    "/api/v1/finding-groups",
    "/api/v1/leavers",
    "/api/v1/movers",
    "/api/v1/coverage",
    "/api/v1/baselines/discover",
})

_TOOL_CATALOG: list[dict[str, Any]] = [
    {
        "name": "get_overview",
        "description": "Get overall baseline conformance, open issues, and sync cadence.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "trace_person",
        "description": "Trace a user's directory profile, access chains, and failing hops.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "email": {
                    "type": "string",
                    "description": "User email or directory key.",
                    "minLength": 1,
                    "maxLength": 400,
                },
                "app": {
                    "type": "string",
                    "description": "Optional app slug to filter grants/tools (e.g. okta, workspace, gcp, slack).",
                },
            },
            "required": ["email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_findings",
        "description": "List open issues / finding groups, optionally filtered by app or status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Optional app slug filter."},
                "status": {
                    "type": "string",
                    "description": "Issue status filter (e.g. open, acknowledged, muted, all).",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of finding groups to return (1-500).",
                    "minimum": 1,
                    "maximum": 500,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_leavers",
        "description": "List watched leavers, exit status, and any retained access.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of leavers to return (1-500).",
                    "minimum": 1,
                    "maximum": 500,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_movers",
        "description": "List movers whose attributes changed and any stale access.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of movers to return (1-500).",
                    "minimum": 1,
                    "maximum": 500,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_coverage",
        "description": "Get proof strength and coverage gaps by integration.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Optional app slug filter."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "discover_baselines",
        "description": "Discover candidate zero-YAML baselines from active directory memberships.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "min_confidence": {
                    "type": "number",
                    "description": "Minimum cohort confidence (0.5 to 1.0).",
                    "minimum": 0.5,
                    "maximum": 1.0,
                },
                "min_cohort_size": {
                    "type": "integer",
                    "description": "Minimum cohort size (1 to 50).",
                    "minimum": 1,
                    "maximum": 50,
                },
            },
            "additionalProperties": False,
        },
    },
]


class McpToolError(ValueError):
    """Raised when a tool call has invalid arguments or fails safely."""


def _validate_keys(
    args: dict[str, Any],
    allowed: AbstractSet[str],
    required: AbstractSet[str] = frozenset(),
) -> None:
    extra = set(args) - allowed
    if extra:
        raise McpToolError(f"unexpected argument(s): {', '.join(sorted(extra))}")
    missing = required - set(args)
    if missing:
        raise McpToolError(f"missing required argument(s): {', '.join(sorted(missing))}")


def _validate_slug(value: Any, name: str) -> str:
    if not isinstance(value, str) or not _SAFE_SLUG_RE.fullmatch(value):
        raise McpToolError(f"invalid {name}: expected 1-64 alphanumeric, underscore, or hyphen characters")
    return value


def _validate_int(value: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (lo <= value <= hi):
        raise McpToolError(f"invalid {name}: expected integer between {lo} and {hi}")
    return value


def _validate_float(value: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not (lo <= float(value) <= hi):
        raise McpToolError(f"invalid {name}: expected number between {lo} and {hi}")
    return float(value)


def _format_tool_payload(payload: Any, *, is_error: bool = False) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(text) > _MAX_TEXT_CHARS:
        text = json.dumps(
            {
                "truncated": True,
                "max_chars": _MAX_TEXT_CHARS,
                "preview": text[:_MAX_TEXT_CHARS],
            },
            ensure_ascii=False,
        )
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class MusterMcpServer:
    """Strictly read-only MCP server dispatching allowlisted GET calls to Muster."""

    def __init__(
        self,
        url: str,
        token: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = url.rstrip("/")
        self._token = token.strip()
        self._client = client
        self._tools: dict[str, Callable[[dict[str, Any]], Any]] = {
            "get_overview": self._tool_get_overview,
            "trace_person": self._tool_trace_person,
            "list_findings": self._tool_list_findings,
            "list_leavers": self._tool_list_leavers,
            "list_movers": self._tool_list_movers,
            "get_coverage": self._tool_get_coverage,
            "discover_baselines": self._tool_discover_baselines,
        }

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if path not in _ALLOWED_PATHS:
            raise McpToolError("disallowed endpoint path")
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            if self._client is not None:
                resp = self._client.get(path, params=params, headers=headers)
            else:
                resp = bounded_http.get(
                    f"{self._base_url}{path}",
                    params=params,
                    headers=headers,
                    timeout=15.0,
                )
        except httpx.HTTPError as exc:
            log.warning("Muster API request failed (%s)", type(exc).__name__)
            raise McpToolError(f"Muster API request failed ({type(exc).__name__})") from None

        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                if isinstance(body, dict) and isinstance(body.get("detail"), str):
                    detail = f": {body['detail']}"
            except ValueError:
                pass
            raise McpToolError(f"Muster API returned HTTP {resp.status_code}{detail}")
        try:
            return resp.json()
        except ValueError:
            raise McpToolError("Muster API returned non-JSON response") from None

    def _tool_get_overview(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, set())
        return self._get("/api/v1/overview")

    def _tool_trace_person(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"email", "app"}, required={"email"})
        raw_email = args["email"]
        if not isinstance(raw_email, str):
            raise McpToolError("invalid email: expected non-empty string")
        email = raw_email.strip()
        if not email or len(email) > 400 or any(ord(ch) < 32 for ch in email):
            raise McpToolError("invalid email: expected 1-400 printable characters")
        app: str | None = None
        if "app" in args and args["app"] is not None:
            app = _validate_slug(args["app"], "app")
        profile = self._get("/api/v1/people/detail", params={"key": email})
        if app is not None and isinstance(profile, dict):
            grants = self._get("/api/v1/grants", params={"q": email, "app": app, "limit": 200})
            if isinstance(profile.get("tools"), list):
                profile["tools"] = [t for t in profile["tools"] if isinstance(t, dict) and t.get("app") == app]
            profile["filtered_app"] = app
            profile["app_grants"] = grants.get("grants", []) if isinstance(grants, dict) else []
        return profile

    def _tool_list_findings(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"app", "status", "limit"})
        params: dict[str, Any] = {}
        if "app" in args and args["app"] is not None:
            params["app"] = _validate_slug(args["app"], "app")
        if "status" in args and args["status"] is not None:
            params["status"] = _validate_slug(args["status"], "status")
        limit = _validate_int(args["limit"], "limit", 1, 500) if "limit" in args and args["limit"] is not None else None
        data = self._get("/api/v1/finding-groups", params=params or None)
        if limit is not None and isinstance(data, dict) and isinstance(data.get("groups"), list):
            total = len(data["groups"])
            data["groups"] = data["groups"][:limit]
            if total > limit:
                data["truncated"] = True
                data["total_untruncated"] = total
        return data

    def _tool_list_leavers(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"limit"})
        limit = _validate_int(args["limit"], "limit", 1, 500) if "limit" in args and args["limit"] is not None else None
        data = self._get("/api/v1/leavers")
        if limit is not None and isinstance(data, dict) and isinstance(data.get("leavers"), list):
            total = len(data["leavers"])
            data["leavers"] = data["leavers"][:limit]
            if total > limit:
                data["truncated"] = True
                data["total_untruncated"] = total
        return data

    def _tool_list_movers(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"limit"})
        limit = _validate_int(args["limit"], "limit", 1, 500) if "limit" in args and args["limit"] is not None else None
        data = self._get("/api/v1/movers")
        if limit is not None and isinstance(data, dict) and isinstance(data.get("movers"), list):
            total = len(data["movers"])
            data["movers"] = data["movers"][:limit]
            if total > limit:
                data["truncated"] = True
                data["total_untruncated"] = total
        return data

    def _tool_get_coverage(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"app"})
        params: dict[str, Any] = {}
        if "app" in args and args["app"] is not None:
            params["app"] = _validate_slug(args["app"], "app")
        return self._get("/api/v1/coverage", params=params or None)

    def _tool_discover_baselines(self, args: dict[str, Any]) -> Any:
        _validate_keys(args, {"min_confidence", "min_cohort_size"})
        params: dict[str, Any] = {}
        if "min_confidence" in args and args["min_confidence"] is not None:
            params["min_confidence"] = _validate_float(args["min_confidence"], "min_confidence", 0.5, 1.0)
        if "min_cohort_size" in args and args["min_cohort_size"] is not None:
            params["min_cohort_size"] = _validate_int(args["min_cohort_size"], "min_cohort_size", 1, 50)
        return self._get("/api/v1/baselines/discover", params=params or None)

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
            return _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
        method = msg["method"]
        has_id = "id" in msg and msg["id"] is not None
        req_id = msg.get("id")

        if method == "notifications/initialized" or not has_id:
            return None
        if method == "initialize":
            return _rpc_result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            )
        if method == "ping":
            return _rpc_result(req_id, {})
        if method == "tools/list":
            return _rpc_result(req_id, {"tools": _TOOL_CATALOG})
        if method == "tools/call":
            params = msg.get("params")
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return _rpc_error(req_id, -32602, "Invalid params")
            tool_name = params["name"]
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return _rpc_result(
                    req_id,
                    _format_tool_payload({"error": "tool arguments must be an object"}, is_error=True),
                )
            handler = self._tools.get(tool_name)
            if handler is None:
                return _rpc_result(
                    req_id,
                    _format_tool_payload({"error": f"unknown tool: {tool_name}"}, is_error=True),
                )
            try:
                result = handler(arguments)
                return _rpc_result(req_id, _format_tool_payload(result, is_error=False))
            except McpToolError as exc:
                return _rpc_result(req_id, _format_tool_payload({"error": str(exc)}, is_error=True))
        return _rpc_error(req_id, -32601, f"Method not found: {method}")


def run_stdio_server(
    url: str,
    token: str = "",
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    client: httpx.Client | None = None,
) -> int:
    """Run line-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    server = MusterMcpServer(url=url, token=token, client=client)

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        response: dict[str, Any] | None
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            response = _rpc_error(None, -32700, "Parse error")
        else:
            if not isinstance(msg, dict):
                response = _rpc_error(None, -32600, "Invalid Request")
            else:
                response = server.handle_message(msg)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0
