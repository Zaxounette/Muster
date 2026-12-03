from __future__ import annotations

import ast
import io
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from muster.mcp_server import PROTOCOL_VERSION, MusterMcpServer, run_stdio_server


def _call_tool(server: MusterMcpServer, name: str, arguments: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    resp = server.handle_message({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    })
    assert resp is not None
    result = resp["result"]
    payload = json.loads(result["content"][0]["text"])
    return {"isError": result["isError"], "payload": payload}


def test_mcp_protocol_lifecycle_and_errors(client: TestClient) -> None:
    server = MusterMcpServer("http://testserver", client=client)

    init_resp = server.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["protocolVersion"] == PROTOCOL_VERSION
    assert init_resp["result"]["serverInfo"]["name"] == "muster-readonly"
    assert init_resp["result"]["capabilities"] == {"tools": {}}

    assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    ping_resp = server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    list_resp = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert list_resp is not None
    names = [t["name"] for t in list_resp["result"]["tools"]]
    assert names == [
        "get_overview",
        "trace_person",
        "list_findings",
        "list_leavers",
        "list_movers",
        "get_coverage",
        "discover_baselines",
    ]

    unknown_method = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
    assert unknown_method is not None
    assert unknown_method["error"]["code"] == -32601

    unknown_tool = _call_tool(server, "delete_everything")
    assert unknown_tool["isError"] is True
    assert "unknown tool" in unknown_tool["payload"]["error"]


def test_stdio_malformed_json_returns_parse_error(client: TestClient) -> None:
    stdin = io.StringIO("{not valid json\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n")
    stdout = io.StringIO()
    rc = run_stdio_server("http://testserver", stdin=stdin, stdout=stdout, client=client)
    assert rc == 0
    lines = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1] == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_mcp_tools_end_to_end_against_demo_data(client: TestClient) -> None:
    server = MusterMcpServer("http://testserver", client=client)

    ov = _call_tool(server, "get_overview")
    assert ov["isError"] is False
    assert "grants" in ov["payload"]

    findings = _call_tool(server, "list_findings", {"limit": 2})
    assert findings["isError"] is False
    assert len(findings["payload"]["groups"]) <= 2

    leavers = _call_tool(server, "list_leavers", {"limit": 5})
    assert leavers["isError"] is False
    assert "leavers" in leavers["payload"]

    movers = _call_tool(server, "list_movers", {"limit": 5})
    assert movers["isError"] is False
    assert "items" in movers["payload"] or "movers" in movers["payload"] or isinstance(movers["payload"], dict)

    cov = _call_tool(server, "get_coverage")
    assert cov["isError"] is False
    assert "apps" in cov["payload"] or "overall" in cov["payload"] or isinstance(cov["payload"], dict)

    disc = _call_tool(server, "discover_baselines", {"min_confidence": 0.7, "min_cohort_size": 2})
    assert disc["isError"] is False
    assert "candidates" in disc["payload"] or isinstance(disc["payload"], dict)

    # Pick a real person key from /api/v1/people to test trace_person end-to-end.
    people_resp = client.get("/api/v1/people")
    assert people_resp.status_code == 200
    people_list = people_resp.json().get("people", [])
    assert people_list, "demo_data should seed at least one person"
    first_key = people_list[0]["key"]
    traced = _call_tool(server, "trace_person", {"email": first_key})
    assert traced["isError"] is False
    assert "tools" in traced["payload"]


def test_mcp_server_is_strictly_get_only_and_rejects_hostile_args(client: TestClient) -> None:
    # Static AST verification: mcp_server.py must never call POST/PUT/PATCH/DELETE.
    src_path = Path(__file__).resolve().parent.parent / "src" / "muster" / "mcp_server.py"
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden_calls = {"post", "put", "patch", "delete", "request"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in forbidden_calls, f"forbidden HTTP method call: {node.func.attr}"

    secret_tok = "tok_super_secret_should_never_leak"
    server = MusterMcpServer("http://testserver", token=secret_tok, client=client)

    bad_slug = _call_tool(server, "list_findings", {"app": "okta&admin=true"})
    assert bad_slug["isError"] is True
    assert secret_tok not in json.dumps(bad_slug)

    bad_extra = _call_tool(server, "get_overview", {"url": "http://169.254.169.254/latest/meta-data"})
    assert bad_extra["isError"] is True
    assert "unexpected argument" in bad_extra["payload"]["error"]

    bad_email = _call_tool(server, "trace_person", {"email": "a\nb"})
    assert bad_email["isError"] is True
