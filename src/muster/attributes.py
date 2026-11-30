"""The attribute names a baseline may read (#61). Vendor-neutral.

The list comes from the identity provider's profile schema, through the
optional plugin protocol ``AttributeSchema`` (Okta: the base and custom
attributes of every user type). Only the schema counts (user decision,
2026-11-23): a name that people happen to send is not enough. The core keeps
the last list per tenant with when it was read and, when the last read
failed, why. The baseline editor offers only these names, and publishing a
spec that names another attribute is refused.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .config import settings
from .models import Watermark, utcnow
from .spec import Spec, when_attributes
from .timeutil import iso_z

log = logging.getLogger(__name__)


def _key(tenant: str) -> str:
    return f"attributes:{tenant}"


@dataclass(frozen=True)
class AttributeList:
    """The schema's attribute names, or why they could not be read."""

    names: tuple[str, ...]
    read_at: datetime | None
    source: str | None  # the plugin that read them, e.g. "okta"
    error: str | None  # the last read failed: the vendor's status and error

    @property
    def known(self) -> bool:
        """A list was read at least once (it is the check's reference)."""
        return self.read_at is not None and self.source is not None and bool(self.names)

    def as_dict(self) -> dict[str, Any]:
        return {"names": list(self.names), "read_at": iso_z(self.read_at), "source": self.source,
                "error": self.error, "known": self.known}


EMPTY = AttributeList((), None, None, None)


def stored(session: Session, tenant: str | None = None) -> AttributeList:
    row = session.get(Watermark, _key(tenant or settings.tenant))
    if row is None:
        return EMPTY
    try:
        data = json.loads(row.cursor)
        read_at = datetime.fromisoformat(data["read_at"]) if data.get("read_at") else None
        return AttributeList(tuple(data.get("names") or ()), read_at, data.get("source"), data.get("error"))
    except (ValueError, KeyError, TypeError):
        return EMPTY


def _save(session: Session, tenant: str, value: AttributeList) -> None:
    payload = json.dumps({"names": list(value.names), "read_at": value.read_at.isoformat() if value.read_at else None,
                          "source": value.source, "error": value.error})
    row = session.get(Watermark, _key(tenant))
    if row is None:
        session.add(Watermark(key=_key(tenant), cursor=payload))
    else:
        row.cursor = payload
    session.commit()


def refresh(session: Session, world: object, tenant: str | None = None, *, error: str | None = None) -> AttributeList:
    """Read the schema now. A failed read keeps the last good names and records the error."""
    tenant = tenant or settings.tenant
    previous = stored(session, tenant)
    sources = getattr(world, "attribute_schemas", None)
    readers = sources() if callable(sources) else []
    if error or not readers:
        result = AttributeList(previous.names, previous.read_at, previous.source,
                               error or "no connector reads a profile schema")
        _save(session, tenant, result)
        return result
    plugin_id, reader = readers[0]
    try:
        names = tuple(sorted({str(n) for n in reader.attribute_names() if str(n).strip()}, key=str.casefold))
    except Exception as exc:
        log.warning("profile schema read failed (%s): %s", plugin_id, exc)
        result = AttributeList(previous.names, previous.read_at, previous.source or plugin_id, str(exc)[:300])
        _save(session, tenant, result)
        return result
    result = AttributeList(names, utcnow(), plugin_id, None)
    _save(session, tenant, result)
    return result


def unknown_in(spec: Spec, names: tuple[str, ...]) -> list[tuple[str, str]]:
    """(baseline id, attribute) for each attribute a baseline reads that is not in the schema list."""
    allowed = set(names)
    out: list[tuple[str, str]] = []
    for baseline in spec.baselines:
        for attribute in sorted(when_attributes(baseline.when)):
            if attribute not in allowed:
                out.append((baseline.id, attribute))
    return out
