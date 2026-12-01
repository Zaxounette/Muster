"""Fail when the lockfiles in requirements/ do not satisfy pyproject.toml.

The image and CI install only from the lockfiles (pip --require-hashes), so a
dependency added or changed in pyproject.toml without a new lock would be
missing or at the wrong version. Regenerate the locks as requirements/README.md
says, then run this again.

Usage: python scripts/check_lock.py
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parent.parent
LOCKS = {"requirements/runtime.txt": (), "requirements/dev.txt": ("dev",)}
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)")


def pins(path: Path) -> dict[str, Version]:
    out: dict[str, Version] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = PIN.match(line)
        if match:
            out[canonicalize_name(match.group(1))] = Version(match.group(2))
    return out


def direct_pins(path: Path) -> set[str]:
    """Return canonical package names annotated as direct pyproject.toml requirements."""
    out: set[str] = set()
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        match = PIN.match(line)
        if match:
            current = canonicalize_name(match.group(1))
            continue
        if current and "pyproject.toml" in line and line.lstrip().startswith("#"):
            out.add(current)
    return out


def main() -> int:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    problems: list[str] = []
    for lock, extras in LOCKS.items():
        lock_path = ROOT / lock
        locked = pins(lock_path)
        wanted = [*project["dependencies"]]
        for extra in extras:
            wanted += project["optional-dependencies"][extra]
        wanted_names: set[str] = set()
        for raw in wanted:
            req = Requirement(raw)
            wanted_names.add(canonicalize_name(req.name))
            if req.marker is not None and not req.marker.evaluate({"sys_platform": "linux"}):
                continue  # not installed in the image
            version = locked.get(canonicalize_name(req.name))
            if version is None:
                problems.append(f"{lock}: {req.name} is not locked")
            elif not req.specifier.contains(version, prereleases=True):
                problems.append(f"{lock}: {req.name}=={version} does not satisfy '{req.specifier}'")
        for orphan in sorted(direct_pins(lock_path) - wanted_names):
            problems.append(
                f"{lock}: {orphan} is marked as a direct pyproject.toml requirement but is no longer in pyproject.toml"
            )
    build = pins(ROOT / "requirements/build.txt")
    for raw in tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]["requires"]:
        req = Requirement(raw)
        version = build.get(canonicalize_name(req.name))
        if version is None or not req.specifier.contains(version, prereleases=True):
            problems.append(f"requirements/build.txt: {req.name} does not satisfy '{req.specifier}'")
    for problem in problems:
        print(problem)
    if problems:
        print("Regenerate the locks: see requirements/README.md")
        return 1
    print(f"lockfiles satisfy pyproject.toml ({', '.join(LOCKS)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
