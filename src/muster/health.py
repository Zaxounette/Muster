"""Connector health persistence, shared by reconcile passes and test reads.

Kept free of API imports so the service layer can record pass outcomes without
a cycle. Error text is redacted before it is stored: vendor exceptions can echo
request details, and a credential must never reach the database or a browser.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .models import ConnectorHealth
from .redaction import redact
from .timeutil import parse_instant


def get_or_create(session: Session, tenant: str, plugin_id: str) -> ConnectorHealth:
    row = session.get(ConnectorHealth, (tenant, plugin_id))
    if row is None:
        row = ConnectorHealth(tenant=tenant, plugin_id=plugin_id, last_pass_ok=0, last_pass_errors=0)
        session.add(row)
    return row


def record_pass(session: Session, tenant: str, health: dict[str, Any], when: datetime) -> None:
    """Store one pass's per-plugin read counts (from CompositeWorld.drain_health)."""
    for plugin_id, counts in health.items():
        row = get_or_create(session, tenant, plugin_id)
        row.last_pass_at = when
        row.last_pass_ok = counts.ok
        row.last_pass_errors = counts.errors
        if counts.last_ok is not None:
            row.last_success_at = parse_instant(counts.last_ok)
        if counts.last_error is not None:
            row.last_error_at = parse_instant(counts.last_error)
            row.last_error = redact(counts.error)
