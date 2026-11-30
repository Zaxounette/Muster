"""#9 area 6 (Q8): Container and Compose security invariants."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_dockerfile_runs_as_non_root_with_pinned_base_images():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    from_lines = [line.strip() for line in text.splitlines() if line.strip().startswith("FROM ")]
    assert len(from_lines) >= 2
    for line in from_lines:
        assert "@sha256:" in line, f"base image not pinned by digest: {line}"
    assert re.search(r"(?m)^USER\s+10001\s*$", text)


def test_dockerignore_excludes_secret_files():
    lines = {
        line.strip()
        for line in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for pattern in (
        "**/.env",
        "**/.env.*",
        "**/secrets",
        "**/*.pem",
        "**/*.key",
        "reports",
        "frontend/playwright-report",
        "frontend/test-results",
    ):
        assert pattern in lines, f".dockerignore missing {pattern}"


def test_dev_compose_binds_ports_to_loopback_only():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    for service_name in ("db", "app"):
        ports = compose["services"][service_name].get("ports", [])
        assert ports, f"{service_name} should publish its dev port on loopback"
        for mapping in ports:
            assert str(mapping).startswith("127.0.0.1:"), (
                f"docker-compose.yml {service_name} port {mapping!r} must bind to 127.0.0.1"
            )


def test_prod_compose_hardens_app_containers_and_binds_loopback():
    compose = yaml.safe_load((ROOT / "deploy/compose.production.yaml").read_text(encoding="utf-8"))

    # Database port is never published in production Compose.
    assert "ports" not in compose["services"]["db"]

    # API listens on loopback only so callers go through the TLS reverse proxy.
    api_ports = compose["services"]["api"]["ports"]
    for mapping in api_ports:
        assert str(mapping).startswith("127.0.0.1:"), (
            f"compose.production.yaml api port {mapping!r} must bind to 127.0.0.1"
        )

    for service_name in ("migrate", "api", "worker"):
        svc = compose["services"][service_name]
        assert svc.get("read_only") is True, f"{service_name} must set read_only: true"
        tmpfs_entries = [str(entry) for entry in svc.get("tmpfs", [])]
        assert any(
            entry.startswith("/tmp:") and "noexec" in entry and "nosuid" in entry and "nodev" in entry
            for entry in tmpfs_entries
        ), f"{service_name} must mount /tmp with noexec,nosuid,nodev and size limit"
        assert "ALL" in svc.get("cap_drop", []), f"{service_name} must drop ALL capabilities"
        assert "no-new-privileges:true" in svc.get("security_opt", []), (
            f"{service_name} must set no-new-privileges:true"
        )

    db_svc = compose["services"]["db"]
    assert "@sha256:" in str(db_svc.get("image", "")), "prod compose db image must be pinned by digest"
    assert "no-new-privileges:true" in db_svc.get("security_opt", []), (
        "prod compose db must set no-new-privileges:true"
    )
