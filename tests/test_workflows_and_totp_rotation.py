"""Regression tests for #116 (example GitHub Actions workflows supply-chain hardening)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SHA_40 = re.compile(r"^[0-9a-f]{40}$")


@pytest.mark.parametrize("rel", ["deploy/github/spec-preview.yml", "deploy/github/spec-tests.yml"])
def test_example_workflows_pin_actions_and_pip_and_avoid_shell_interpolation(rel: str) -> None:
    text = (ROOT / rel).read_text(encoding="utf-8")
    data = yaml.safe_load(text)

    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            uses = step.get("uses")
            if uses:
                assert "@" in uses, f"{rel}: action {uses!r} must be pinned"
                ref = uses.rsplit("@", 1)[1].strip()
                assert SHA_40.match(ref), f"{rel}: action {uses!r} must be pinned by 40-char SHA"
            run = step.get("run") or ""
            assert "${{" not in run, f"{rel}: run step must not interpolate ${{{{ ... }}}} directly: {run!r}"
            if "pip install" in run and "git+" in run:
                assert re.search(r"\.git@(?:v\d+\.\d+\.\d+|[0-9a-f]{40})\b", run), (
                    f"{rel}: pip install git+ URL must be pinned to a tag or commit SHA: {run!r}"
                )
