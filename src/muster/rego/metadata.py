"""Parse OPA `# METADATA` YAML headers from `.rego` check files.

OPA's standard metadata annotation format places a `# METADATA` comment header
above `package ...` with YAML key/value lines prefixed by `# `:

    # METADATA
    # title: Short human title
    # description: Plain-language description of what the check flags.
    # custom:
    #   id: my_check_id
    #   short: Short label
    #   step: app_state
    #   group: apps
    #   updated: 2026-12-01
    #   kind: type
    #   fix:
    #     - Step one.
    package muster.checks.my_check_id
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*$")
CHECK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DENY_RULE_RE = re.compile(r"^\s*deny\s+(?:contains\s+\w+|\[)", re.MULTILINE)
MAX_REGO_BYTES = 256 * 1024


class RegoMetadataError(ValueError):
    """Raised when a `.rego` check file has missing or malformed `# METADATA`."""


@dataclass(frozen=True)
class RegoCheckMeta:
    """Parsed metadata and source info for a single `.rego` check file."""

    id: str
    package: str
    path: Path
    title: str
    description: str
    fix: tuple[str, ...]
    updated: Any
    step: str | None = None
    short: str = ""
    group: str = ""
    kind: str = "type"  # "type" or "access_kind"
    app: str = ""  # default integration/app for custom Rego checks
    executable: bool = False
    test_id: int | None = None
    default_enabled: bool = True


def has_deny_rule(text: str) -> bool:
    """Return True if the Rego source defines a `deny` rule (Rego v1 or v0)."""
    # Strip full-line comments before checking so comments mentioning `deny` don't match.
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    return bool(DENY_RULE_RE.search(code))


def _extract_metadata_yaml(text: str, where: str) -> dict[str, Any]:
    lines = text.splitlines()
    start: int | None = None
    for idx, line in enumerate(lines):
        if line.strip() == "# METADATA":
            start = idx + 1
            break
    if start is None:
        raise RegoMetadataError(f"{where}: missing `# METADATA` header block")

    yaml_lines: list[str] = []
    for line in lines[start:]:
        stripped = line.lstrip()
        if not stripped.startswith("#"):
            break
        after_hash = stripped[1:]
        if after_hash.startswith(" "):
            after_hash = after_hash[1:]
        yaml_lines.append(after_hash)

    raw_yaml = "\n".join(yaml_lines)
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        raise RegoMetadataError(f"{where}: invalid YAML in `# METADATA`: {exc}") from None
    if not isinstance(parsed, dict):
        raise RegoMetadataError(f"{where}: `# METADATA` must be a YAML mapping")
    return parsed


def _extract_package(text: str, where: str) -> str:
    for line in text.splitlines():
        m = PACKAGE_RE.match(line)
        if m:
            return m.group(1)
    raise RegoMetadataError(f"{where}: missing `package ...` declaration")


def parse_rego_text(text: str, path: Path) -> RegoCheckMeta:
    """Parse a `.rego` check's `# METADATA` block and `package` declaration."""
    where = str(path.name)
    meta = _extract_metadata_yaml(text, where)
    package = _extract_package(text, where)
    custom = meta.get("custom") or {}
    if not isinstance(custom, dict):
        raise RegoMetadataError(f"{where}: `# METADATA` `custom` section must be a mapping")

    check_id = str(custom.get("id") or path.stem).strip()
    if not check_id or not CHECK_ID_RE.match(check_id):
        raise RegoMetadataError(f"{where}: check id must match {CHECK_ID_RE.pattern}")

    title = str(meta.get("title") or "").strip()
    description = " ".join(str(meta.get("description") or "").split())
    def _fmt_fix_item(item: Any) -> str:
        if isinstance(item, dict):
            return "; ".join(f"{k}: {v}" for k, v in item.items()).strip()
        return str(item).strip()

    raw_fix = custom.get("fix")
    if isinstance(raw_fix, list):
        fix = tuple(s for item in raw_fix if (s := _fmt_fix_item(item)))
    elif raw_fix:
        formatted = _fmt_fix_item(raw_fix)
        fix = (formatted,) if formatted else ()
    else:
        fix = ()

    kind = str(custom.get("kind") or "type").strip()
    if kind not in ("type", "access_kind"):
        raise RegoMetadataError(f"{where}: custom.kind must be 'type' or 'access_kind'")

    step = str(custom["step"]).strip() if custom.get("step") else None
    short = str(custom.get("short") or "").strip()
    group = str(custom.get("group") or "").strip()
    app = str(custom.get("app") or "").strip()
    updated = custom.get("updated")
    raw_code = custom.get("test_id") if custom.get("test_id") is not None else custom.get("code")
    test_id: int | None = None
    if raw_code is not None:
        if isinstance(raw_code, bool) or not isinstance(raw_code, int) or not (1 <= raw_code <= 999_999):
            raise RegoMetadataError(f"{where}: custom.test_id/code must be an integer in 1..999999")
        test_id = raw_code

    raw_default_enabled = custom.get("default_enabled")
    default_enabled = True if raw_default_enabled is None else bool(raw_default_enabled)

    return RegoCheckMeta(
        id=check_id,
        package=package,
        path=path,
        title=title,
        description=description,
        fix=fix,
        updated=updated,
        step=step,
        short=short,
        group=group,
        kind=kind,
        app=app,
        executable=has_deny_rule(text),
        test_id=test_id,
        default_enabled=default_enabled,
    )


def safe_rego_path(base: Path, candidate: Path) -> Path:
    """Validate that `candidate` is a regular `.rego` file inside `base` (no symlinks or traversal)."""
    if candidate.is_symlink():
        raise RegoMetadataError(f"{candidate.name}: symlinks are not allowed in check directories")
    try:
        base_resolved = base.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise RegoMetadataError(f"cannot access {candidate.name}: {type(exc).__name__}") from None
    if not resolved.is_relative_to(base_resolved):
        raise RegoMetadataError(f"{candidate.name}: path escapes check directory")
    if not resolved.is_file():
        raise RegoMetadataError(f"{candidate.name}: not a regular file")
    if resolved.stat().st_size > MAX_REGO_BYTES:
        raise RegoMetadataError(f"{candidate.name}: exceeds maximum size ({MAX_REGO_BYTES} bytes)")
    return resolved


def parse_rego_file(path: Path, *, base_dir: Path | None = None) -> RegoCheckMeta:
    """Read and parse a `.rego` check file from disk."""
    target = safe_rego_path(base_dir, path) if base_dir is not None else path
    if base_dir is None and target.is_file() and target.stat().st_size > MAX_REGO_BYTES:
        raise RegoMetadataError(f"{path.name}: exceeds maximum size ({MAX_REGO_BYTES} bytes)")
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegoMetadataError(f"cannot read {path.name}: {type(exc).__name__}") from None
    return parse_rego_text(text, path)
