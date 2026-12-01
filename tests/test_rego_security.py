from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

from muster.finding_types import CatalogError, build_catalog
from muster.rego.engine import RegoEngine
from muster.rego.metadata import MAX_REGO_BYTES, RegoMetadataError, parse_rego_file, parse_rego_text

_VALID_REGO = """# METADATA
# title: Sample custom check
# description: Flags users missing department.
# custom:
#   id: sample_check
#   short: Sample check
#   severity: medium
#   step: idp_profile
#   group: people
#   updated: 2026-12-01
#   fix:
#     - Set department in the identity provider.
package muster.checks.sample_check

import rego.v1

deny contains finding if {
  some u in input.active_users
  not u.attributes.department
  finding := {"subject": u.email, "user_id": u.id, "item": "missing department"}
}
"""


def test_rego_rejects_invalid_package_and_check_id(tmp_path: Path) -> None:
    bad_pkg = _VALID_REGO.replace("package muster.checks.sample_check", "package muster.checks.bad-pkg")
    with pytest.raises(RegoMetadataError, match="missing `package"):
        parse_rego_text(bad_pkg, tmp_path / "bad_pkg.rego")

    bad_id = _VALID_REGO.replace("id: sample_check", "id: ../escape")
    with pytest.raises(RegoMetadataError, match="check id must match"):
        parse_rego_text(bad_id, tmp_path / "bad_id.rego")


def test_rego_rejects_oversized_and_escaping_paths(tmp_path: Path) -> None:
    outside = tmp_path / "outside.rego"
    outside.write_text(_VALID_REGO, encoding="utf-8")

    checks_dir = tmp_path / "checks"
    checks_dir.mkdir()

    with pytest.raises(RegoMetadataError, match="path escapes check directory"):
        parse_rego_file(checks_dir / ".." / "outside.rego", base_dir=checks_dir)

    big_file = checks_dir / "too_big.rego"
    big_file.write_text("# METADATA\n" + ("#" * (MAX_REGO_BYTES + 10)), encoding="utf-8")
    with pytest.raises(RegoMetadataError, match="exceeds maximum size"):
        parse_rego_file(big_file, base_dir=checks_dir)


def test_rego_rejects_symlinks(tmp_path: Path) -> None:
    outside = tmp_path / "outside.rego"
    outside.write_text(_VALID_REGO, encoding="utf-8")

    checks_dir = tmp_path / "checks"
    checks_dir.mkdir()
    link = checks_dir / "escape.rego"
    try:
        os.symlink(outside, link)
    except OSError:
        pytest.skip("symlinks require elevated privileges on this Windows host")

    with pytest.raises(RegoMetadataError, match="symlinks are not allowed"):
        parse_rego_file(link, base_dir=checks_dir)

    with pytest.raises(CatalogError, match="symlinks are not allowed"):
        build_catalog({}, custom_dir=checks_dir)

    valid_file = checks_dir / "sample_check.rego"
    valid_file.write_text(_VALID_REGO, encoding="utf-8")
    engine = RegoEngine((checks_dir,))
    assert list(engine.checks) == ["sample_check"]


def test_rego_error_redacts_full_paths_and_isolates_failing_policy(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    secret_dir = tmp_path / "sensitive-tenant-path"
    secret_dir.mkdir()
    missing = secret_dir / "missing.rego"
    with pytest.raises(RegoMetadataError) as exc_info:
        parse_rego_file(missing)
    assert "sensitive-tenant-path" not in str(exc_info.value)
    assert "missing.rego" in str(exc_info.value)

    broken = secret_dir / "broken.rego"
    broken.write_text(
        """# METADATA
# title: Broken policy
# description: Intentionally invalid Rego syntax.
# custom:
#   id: broken_policy
#   severity: low
#   step: app_state
#   updated: 2026-12-01
#   fix:
#     - Fix syntax.
package muster.checks.broken_policy

deny contains x if { invalid syntax === }
""",
        encoding="utf-8",
    )
    valid = secret_dir / "sample_check.rego"
    valid.write_text(_VALID_REGO, encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="muster.rego"):
        engine = RegoEngine((secret_dir,))
        issues = engine.evaluate({"active_users": [{"id": "u1", "email": "ada@acme.test", "attributes": {}}]})

    assert [i.code for i in issues] == ["sample_check"]
    for record in caplog.records:
        assert "sensitive-tenant-path" not in record.getMessage()
