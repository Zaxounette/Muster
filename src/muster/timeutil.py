"""Time conversions in one place (audit #40). Standard library only.

The core's convention (models.utcnow): datetimes are **naive UTC** in memory
and in the database, so SQLite and PostgreSQL agree. The API writes them as
ISO 8601 with a "Z". Vendor timestamps enter through ``parse_instant``.

Before #40, 13 modules had their own ``_iso`` and the connectors had their own
parsers; two of those read an offset-less value as the server's local time.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import overload


def to_naive_utc(value: datetime) -> datetime:
    """A naive value is UTC already; an aware value is converted to UTC."""
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


@overload
def iso_z(value: datetime) -> str: ...
@overload
def iso_z(value: None) -> None: ...
@overload
def iso_z(value: datetime | None) -> str | None: ...
def iso_z(value: datetime | None) -> str | None:
    """ISO 8601 in UTC with a "Z" (the API's format); None stays None."""
    if value is None:
        return None
    return to_naive_utc(value).isoformat() + "Z"


def parse_instant(value: object) -> datetime | None:
    """A vendor timestamp as naive UTC, or None when it is empty or not a time.

    Accepts ISO 8601 (``Z``, an offset, or no offset meaning UTC), and Unix
    epoch seconds (int, float, or digits in a string). Uses only
    ``datetime.fromisoformat`` (Python 3.11+ reads "Z") and ``fromtimestamp``.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return _from_epoch(float(value))
    text = str(value).strip()
    if not text:
        return None
    try:
        return to_naive_utc(datetime.fromisoformat(text))
    except ValueError:
        pass
    try:
        return _from_epoch(float(text))
    except ValueError:
        return None


def _from_epoch(seconds: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, tz=UTC).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None
