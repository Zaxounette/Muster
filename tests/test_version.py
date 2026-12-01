"""One version, the same everywhere.

pyproject.toml is the source. The version changes only in a release pull
request; the release job refuses a tag that differs from it.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import yaml

from muster import __version__

ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    with open(ROOT / "pyproject.toml", "rb") as fh:
        return str(tomllib.load(fh)["project"]["version"])


def test_the_package_reports_the_pyproject_version():
    assert __version__ == _pyproject_version()


def test_the_dashboard_version_is_the_same():
    package = json.loads((ROOT / "frontend/package.json").read_text(encoding="utf-8"))
    assert package["version"] == _pyproject_version()


def test_prod_compose_default_image_version_is_the_same():
    compose = yaml.safe_load((ROOT / "deploy/compose.production.yaml").read_text(encoding="utf-8"))
    expected = f":{_pyproject_version()}" + "}"
    for service_name in ("migrate", "api", "worker"):
        image = str(compose["services"][service_name]["image"])
        assert image.endswith(expected), f"{service_name} image {image!r} does not match {_pyproject_version()}"


def test_the_version_is_pre_1_0():
    # 1.0.0 is the user's decision, not an agent's (#76).
    major = int(_pyproject_version().split(".")[0])
    assert major == 0
