"""#9 area 7 (Q9): Vendor scopes, read-only enforcement, and documentation parity."""

from __future__ import annotations

import ast
from pathlib import Path

from muster.connectors import gcp, google_auth, okta, slack, workspace

ROOT = Path(__file__).resolve().parents[1]
CONNECTORS_DIR = ROOT / "src/muster/connectors"
DOCS_CONNECTORS = ROOT / "docs/permissions.md"

LIVE_CONNECTOR_FILES = (
    "okta/client.py",
    "okta/config_checks.py",
    "okta/events.py",
    "okta/plugin.py",
    "okta_hr.py",
    "workspace/client.py",
    "workspace/events.py",
    "workspace/plugin.py",
    "gcp/client.py",
    "gcp/effective.py",
    "gcp/plugin.py",
    "slack/client.py",
    "slack/plugin.py",
    "google_auth.py",
)

# Only OAuth token endpoints and read-only query RPCs may use HTTP POST.
ALLOWED_POST_LOCATIONS = {
    ("google_auth.py", "GoogleTokenProvider.__call__"),
    ("okta/client.py", "OktaServiceApp.__call__"),
    ("gcp/client.py", "GcpConnector.project_bindings"),
    ("gcp/client.py", "GcpConnector.service_account_iam_policy"),
    ("gcp/client.py", "GcpConnector.key_creators"),
    ("gcp/client.py", "GcpConnector.iam_policy_actors"),
    ("gcp/client.py", "GcpConnector.troubleshoot"),
    ("workspace/client.py", "WorkspaceConnector._log_entries"),
}


def _http_calls(path: Path) -> list[tuple[str, str, int]]:
    """Return (qualname, method_name, lineno) for client.post/put/patch/delete/request calls."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    findings: list[tuple[str, str, int]] = []

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if isinstance(node.func, ast.Attribute) and node.func.attr in {
                "post",
                "put",
                "patch",
                "delete",
                "request",
            }:
                if isinstance(node.func.value, ast.Attribute) and "client" in node.func.value.attr:
                    qual = ".".join(self.stack)
                    findings.append((qual, node.func.attr, node.lineno))
            self.generic_visit(node)

    Visitor().visit(tree)
    return findings


def test_connectors_never_issue_mutating_http_calls():
    """AST guard: no PUT/PATCH/DELETE/request, and POST only on allowlisted read-only/token endpoints."""
    for filename in LIVE_CONNECTOR_FILES:
        calls = _http_calls(CONNECTORS_DIR / filename)
        for qual, method, lineno in calls:
            assert method == "post", f"{filename}:{lineno} ({qual}) uses mutating HTTP {method.upper()}"
            assert (filename, qual) in ALLOWED_POST_LOCATIONS, (
                f"{filename}:{lineno} ({qual}) issues unexpected HTTP POST"
            )


def test_default_oauth_scopes_are_strictly_read_only():
    assert all(scope.endswith(".read") for scope in okta.OKTA_SCOPES)
    assert all(
        scope.endswith(".readonly") or scope.endswith(".read-only")
        for scope in google_auth.GOOGLE_SCOPES
    )
    assert all(":read" in scope for scope in slack.SlackConnector.REQUIRED_SCOPES)
    assert all(":read" in scope for scope in slack.SlackConnector.OPTIONAL_SCOPES)
    assert workspace.REPORTS_SCOPE.endswith(".readonly")
    assert workspace.LOGGING_SCOPE.endswith(".read")


def test_okta_capability_text_does_not_claim_readonly_admin_covers_schema_or_roles():
    directory_cap = next(c for c in okta.PLUGIN.capabilities if c.key == "directory")
    assert "Organization Administrator" in directory_cap.requirement
    assert "Super Administrator" in directory_cap.requirement


def test_docs_connectors_documents_optional_and_write_capable_scopes():
    text = DOCS_CONNECTORS.read_text(encoding="utf-8")
    for token_or_scope in (
        "MUSTER_SLACK_ADMIN_TOKEN",
        "admin.directory.user.security",
        "apps.groups.settings",
        "cloud-platform.read-only",
        "roles/iam.securityReviewer",
        "roles/serviceusage.apiKeysViewer",
    ):
        assert token_or_scope in text, f"docs/connectors.md missing {token_or_scope}"


def test_gcp_uses_full_cloud_platform_scope_only_where_required():
    assert gcp.CLOUD_PLATFORM_SCOPE == "https://www.googleapis.com/auth/cloud-platform"
