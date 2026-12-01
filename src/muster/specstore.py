"""The live spec: versioned in the database.

Every publish is a new immutable ``SpecVersion``; the latest is live. The file
is imported once as version 1 so an existing deployment behaves the same until
someone edits a baseline.

Every caller goes through ``current_spec()``, so a scheduled pass picks up a
new version on its next run without a restart.
"""

from __future__ import annotations

import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import settings
from .db import get_session_factory
from .models import SpecVersion, utcnow
from .spec import Spec, SpecError, parse_spec

log = logging.getLogger("muster.specstore")


class VersionConflict(RuntimeError):
    def __init__(self, current: int) -> None:
        super().__init__(f"the live spec is version {current}")
        self.current = current


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@lru_cache(maxsize=16)
def _parsed(digest: str, text: str) -> Spec:
    return parse_spec(yaml.safe_load(text))


def read_file() -> str | None:
    try:
        return Path(settings.spec_path).read_text(encoding="utf-8")
    except OSError:
        return None


def latest(session: Session, tenant: str | None = None) -> SpecVersion | None:
    return session.scalars(
        select(SpecVersion).where(SpecVersion.tenant == (tenant or settings.tenant))
        .order_by(SpecVersion.version.desc()).limit(1)
    ).first()


def ensure_initial(session: Session) -> SpecVersion | None:
    """Import the file as version 1 when the database has no spec yet."""
    row = latest(session)
    if row is not None:
        return row
    text = read_file()
    if text is None:
        return None
    parse_spec(yaml.safe_load(text))  # never store a spec that cannot load
    row = SpecVersion(
        tenant=settings.tenant, version=1, yaml=text, sha256=sha256(text), source="file",
        reason=f"Imported from {settings.spec_path}", created_by="system",
        created_at=utcnow(), summary="{}",
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:  # another process imported it first
        session.rollback()
        return latest(session)
    log.info("spec: imported %s as version 1", settings.spec_path)
    return row


def current_spec(session: Session | None = None) -> Spec:
    own = session is None
    session = session or get_session_factory()()
    try:
        row = latest(session) or ensure_initial(session)
        if row is None:
            raise SpecError(f"no spec: the database is empty and {settings.spec_path} cannot be read")
        return _parsed(row.sha256, row.yaml)
    finally:
        if own:
            session.close()


def publish(
    session: Session,
    text: str,
    *,
    actor: str,
    source: str,
    reason: str = "",
    base_version: int | None = None,
    summary: dict[str, Any] | None = None,
    restored_from: int | None = None,
) -> tuple[SpecVersion, bool]:
    """Store ``text`` as the next version. Returns (version, created)."""
    spec = parse_spec(yaml.safe_load(text))
    if spec.tenant != settings.tenant:
        raise SpecError(f"tenant must stay {settings.tenant}")
    current = latest(session) or ensure_initial(session)
    number = current.version if current else 0
    if base_version is not None and base_version != number:
        raise VersionConflict(number)
    if current is not None and current.sha256 == sha256(text):
        return current, False
    row = SpecVersion(
        tenant=settings.tenant, version=number + 1, yaml=text, sha256=sha256(text),
        source=source, reason=reason.strip()[:500], created_by=actor, created_at=utcnow(),
        summary=json.dumps(summary or {}), restored_from=restored_from,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        current = latest(session)
        raise VersionConflict(current.version if current is not None else 0) from None
    return row, True


def versions(session: Session) -> list[SpecVersion]:
    return list(session.scalars(
        select(SpecVersion).where(SpecVersion.tenant == settings.tenant)
        .order_by(SpecVersion.version.desc())
    ))


def count(session: Session) -> int:
    return session.scalar(
        select(func.count()).select_from(SpecVersion).where(SpecVersion.tenant == settings.tenant)
    ) or 0


def dump(data: dict[str, Any]) -> str:
    """YAML for a spec built from structured data (per-baseline API)."""
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
