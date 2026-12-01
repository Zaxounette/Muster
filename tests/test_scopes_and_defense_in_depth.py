"""Regression tests for #122 (least-privilege OAuth scopes in Workspace & GCP)
and #128 (RetryTransport pause clamp/lock, plugin core_setting_names, config_results id, spec bool SLA).
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from muster.connectors import gcp, http, workspace
from muster.connectors.base import Person
from muster.connectors.plugin import ConfigIssue, MappingSpec, PluginSpec, core_setting_names
from muster.evaluate import config_results
from muster.spec import Spec, SpecError, parse_spec

# ---------------------------------------------------------------------------
# #122: Minimal per-connector OAuth scopes and opt-in write-capable scopes
# ---------------------------------------------------------------------------


def test_workspace_build_requests_only_directory_scopes_and_gates_security_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[list[str] | None] = []
    monkeypatch.setattr(workspace, "google_token", lambda settings, scopes=None: asked.append(scopes) or (lambda: "t"))

    settings = SimpleNamespace(
        google_workspace_domain="acme.test",
        google_organization="",
        google_group_settings=False,
        google_residual=False,
        google_licensing=False,
        google_drive_audit=False,
    )
    workspace._build(settings, {})
    assert asked == [workspace.WORKSPACE_SCOPES, [workspace.ROLE_SCOPE], [workspace.REPORTS_SCOPE]]
    assert all("cloud-platform" not in s for scopes in asked for s in (scopes or []))
    assert [workspace.SECURITY_SCOPE] not in asked

    asked.clear()
    settings_opt_in = SimpleNamespace(
        google_workspace_domain="acme.test",
        google_organization="",
        google_group_settings=False,
        google_residual=True,
    )
    workspace._build(settings_opt_in, {})
    assert [workspace.SECURITY_SCOPE] in asked


def test_gcp_build_requests_only_readonly_scope_unless_effective_or_org_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[list[str] | None] = []
    monkeypatch.setattr(gcp, "google_token", lambda settings, scopes=None: asked.append(scopes) or (lambda: "t"))

    off = gcp._build(SimpleNamespace(gcp_effective_access=False, google_organization=""), {gcp.GROUP_DIRECTORY: object()})
    assert asked == [gcp.GCP_SCOPES]
    assert off._effective is None

    asked.clear()
    on = gcp._build(SimpleNamespace(gcp_effective_access=True, google_organization=""), {gcp.GROUP_DIRECTORY: object()})
    assert asked == [gcp.GCP_SCOPES, [gcp.CLOUD_PLATFORM_SCOPE]]
    assert on._effective is not None


# ---------------------------------------------------------------------------
# #128: Backend defense-in-depth (RetryTransport, core_setting_names, config_results, spec bool)
# ---------------------------------------------------------------------------


def test_retry_transport_clamps_slowdown_pause_to_max_wait() -> None:
    http.reset_state()
    now = 1000.0
    slept: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={},
            headers={
                "x-ratelimit-remaining": "1",
                "x-ratelimit-limit": "100",
                "retry-after": "86400",  # 24 hours: must be clamped to MAX_WAIT
            },
        )

    transport = http.RetryTransport(
        httpx.MockTransport(handler),
        "test-vendor",
        sleep=slept.append,
        clock=lambda: now,
        wall=lambda: now,
    )
    transport._after(httpx.Response(200, headers={
        "x-ratelimit-remaining": "1",
        "x-ratelimit-limit": "100",
        "retry-after": "86400",
    }))
    pause_until = http._pauses.get("test-vendor", 0.0)
    assert pause_until <= now + http.MAX_WAIT
    http.reset_state()


def test_core_setting_names_checks_settings_defaults_and_mapping_setting() -> None:
    spec_defaults = PluginSpec(
        id="p1",
        provides=frozenset(),
        settings_defaults={"secret_key": "evil"},
        factory=lambda s, c: object(),
    )
    assert "secret_key" in core_setting_names(spec_defaults)

    spec_mapping = PluginSpec(
        id="p2",
        provides=frozenset(),
        mapping=MappingSpec(setting="database_url", title="DB", help="h", choices=lambda *_: {}),
        factory=lambda s, c: object(),
    )
    assert "database_url" in core_setting_names(spec_mapping)


def test_config_results_never_clips_person_id_on_long_subject() -> None:
    class _World:
        def people(self) -> list[Person]:
            return [
                Person("person-alpha-123", "A", "a@acme.test", "active", {}),
                Person("person-beta-456", "B", "b@acme.test", "active", {}),
            ]

    spec = Spec(tenant="7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e", sla_minutes=60, baselines=(), raw={})
    long_subject = "x" * 220
    issues = [
        ("okta", ConfigIssue(
            code="rule_excluded_person",
            subject=long_subject,
            item="excluded",
            people=("person-alpha-123", "person-beta-456"),
        )),
    ]
    results = config_results(spec, _World(), issues)
    assert len(results) == 2
    assert results[0].id != results[1].id
    assert results[0].id.endswith("person-alpha-123")
    assert results[1].id.endswith("person-beta-456")


def test_spec_rejects_bool_for_sla_fields() -> None:
    for field_name in ("sla_minutes", "leaver_sla_minutes", "mover_overlap_minutes"):
        data = {
            "tenant": "7f3c8e20-4b91-4d3a-9c6e-1f2a3b4c5d6e",
            field_name: True,
            "baselines": [{"id": "b1", "when": 'dept == "eng"', "grant": [{"app": "slack", "group": "eng"}]}],
        }
        with pytest.raises(SpecError):
            parse_spec(data)
