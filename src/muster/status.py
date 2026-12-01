"""Vendor status pages and incident feeds.

A vendor outage looks exactly like broken access from our side: reads time out,
groups cannot be listed, bindings cannot be read. Public status pages and RSS
feeds are free, read-only and need no vendor plan or credential, so they are the
cheapest way to separate "we could not verify" from "your baseline drifted".

Plugins declare sources; this module normalises them. Nothing here is allowed to
change a finding's verdict — incidents are context, never an excuse.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, overload
from urllib.parse import urlsplit

import defusedxml.ElementTree as DET
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import outbound
from .config import settings
from .models import Grant, VendorIncident, VendorStatus, utcnow
from .outages import attribute_outages
from .timeutil import parse_instant, to_naive_utc

log = logging.getLogger("muster.status")

# How long an unresolved RSS item still counts as an ongoing incident. RSS feeds
# are histories, not live status objects, so staleness matters more than wording.
RSS_ACTIVE_WINDOW = timedelta(hours=6)

_RESOLVED_WORDS = (
    "resolved",
    "restored",
    "mitigated",
    "fixed",
    "no longer",
    "back to normal",
    "fully recovered",
)


@dataclass(frozen=True)
class Incident:
    external_id: str
    title: str
    state: str  # active | resolved
    impact: str = "unknown"  # minor | major | critical | outage | unknown
    started_at: datetime | None = None
    updated_at: datetime | None = None
    resolved_at: datetime | None = None
    url: str = ""
    detail: str = ""


@dataclass(frozen=True)
class StatusSource:
    """One vendor status endpoint, declared by the plugin that owns the app.

    ``inline`` sources carry their incidents directly (demo data tenant, tests).
    Everything else is fetched over HTTP with a short timeout.
    """

    app: str
    format: str  # statuspage | google_incidents | rss | inline
    url: str = ""
    inline: tuple[Incident, ...] = field(default=())


# --------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------


def _iso(value: str | None) -> datetime | None:
    return parse_instant(value)


def _text(value: str | None, limit: int = 2000) -> str:
    if not value:
        return ""
    plain = re.sub(r"<[^>]+>", " ", value)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain[:limit]


def _is_resolved_wording(text: str) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in _RESOLVED_WORDS)


# --------------------------------------------------------------------------
# Format parsers (pure functions, easy to test)
# --------------------------------------------------------------------------


def _http_url(value: object) -> str:
    """Q6 (#9): a link from a status feed is shown as a link; only http(s) with a host."""
    text = str(value or "").strip()
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    return text if parsed.scheme.lower() in ("http", "https") and parsed.netloc else ""


def parse_statuspage(payload: dict[str, Any]) -> list[Incident]:
    """Atlassian Statuspage ``/api/v2/summary.json`` (Okta and many others)."""
    incidents = []
    for raw in payload.get("incidents", []):
        updates = raw.get("incident_updates") or []
        latest = updates[0].get("body", "") if updates else ""
        state = "resolved" if raw.get("status") == "resolved" else "active"
        incidents.append(Incident(
            external_id=str(raw.get("id", raw.get("name", ""))),
            title=raw.get("name", "statuspage incident"),
            state=state,
            impact=raw.get("impact", "unknown"),
            started_at=_iso(raw.get("created_at")),
            updated_at=_iso(raw.get("updated_at")),
            resolved_at=_iso(raw.get("resolved_at")),
            url=_http_url(raw.get("shortlink")),
            detail=_text(latest),
        ))
    return incidents


def parse_google_incidents(payload: list[dict[str, Any]], *, base_url: str) -> list[Incident]:
    """Google Cloud and Workspace dashboards (same incident JSON shape)."""
    incidents = []
    for raw in payload:
        updates = raw.get("updates") or []
        latest = raw.get("most_recent_update") or (updates[0] if updates else {})
        status = (latest or {}).get("status", "")
        resolved = bool(raw.get("end")) or status == "AVAILABLE"
        impact = {
            "SERVICE_OUTAGE": "outage",
            "SERVICE_DISRUPTION": "major",
            "SERVICE_INFORMATION": "minor",
        }.get(raw.get("status_impact", ""), raw.get("severity", "unknown"))

        summary = _text(raw.get("external_desc"), limit=300)
        service = raw.get("service_name")
        title = f"{service}: {summary}" if service else summary
        uri = raw.get("uri", "")
        incidents.append(Incident(
            external_id=str(raw.get("id", "")),
            title=title[:300] or "Google incident",
            state="resolved" if resolved else "active",
            impact=impact,
            started_at=_iso(raw.get("begin") or raw.get("created")),
            updated_at=_iso(raw.get("modified") or (latest or {}).get("when")),
            resolved_at=_iso(raw.get("end")),
            url=_http_url(f"{base_url}/{uri}" if uri else base_url),
            detail=_text(raw.get("external_desc")),
        ))
    return incidents


def parse_rss(payload: str, *, now: datetime | None = None) -> list[Incident]:
    """RSS 2.0 or Atom (Slack publishes RSS at status.slack.com/feed/rss)."""
    now = now or utcnow()
    # #38: defusedxml refuses entity expansion, external entities and DTDs (Bandit's advice for XML).
    root = DET.fromstring(payload)
    incidents = []

    # RSS 2.0: channel/item. Atom: entry with namespaced tags.
    items = root.findall("./channel/item")
    atom = root.tag.endswith("feed")
    entries = list(root) if atom else items

    for item in entries:
        def tag(name: str, _item: Any = item) -> str:
            if atom:
                node = _item.find(f"{{http://www.w3.org/2005/Atom}}{name}")
            else:
                node = _item.find(name)
            return (node.text or "").strip() if node is not None and node.text else ""

        title = tag("title")
        body = tag("description") or tag("summary") or tag("content")
        external_id = tag("guid") or tag("id") or tag("link") or title
        link = tag("link")
        if atom and not link:
            node = item.find("{http://www.w3.org/2005/Atom}link")
            link = node.get("href", "") if node is not None else ""

        published_raw = tag("pubDate")
        if published_raw:
            try:
                published = to_naive_utc(parsedate_to_datetime(published_raw))
            except (TypeError, ValueError):
                published = None
        else:
            published = _iso(tag("updated") or tag("published"))

        plain = _text(body)
        recent = published is not None and now - published <= RSS_ACTIVE_WINDOW
        resolved = _is_resolved_wording(plain) or not recent
        incidents.append(Incident(
            external_id=external_id,
            title=title or "status incident",
            state="resolved" if resolved else "active",
            impact="unknown",
            started_at=published,
            updated_at=published,
            resolved_at=published if resolved else None,
            url=_http_url(link),
            detail=plain,
        ))
    return incidents


def parse_source(source: StatusSource, body: str, *, now: datetime | None = None) -> list[Incident]:
    if source.format == "statuspage":
        return parse_statuspage(json.loads(body))
    if source.format == "google_incidents":
        base = source.url.rsplit("/", 1)[0]
        return parse_google_incidents(json.loads(body), base_url=base)
    if source.format == "rss":
        return parse_rss(body, now=now)
    raise ValueError(f"unknown status format: {source.format}")


# --------------------------------------------------------------------------
# Collection and storage
# --------------------------------------------------------------------------


def _state_for(incidents: Iterable[Incident], error: str | None) -> str:
    if error:
        return "unknown"
    impacts = {i.impact for i in incidents if i.state == "active"}
    if impacts & {"outage", "critical", "major"}:
        return "outage"
    if impacts:
        return "degraded"
    return "operational"


def _summary_for(incidents: list[Incident], error: str | None) -> str:
    if error:
        return f"status check failed: {error}"
    active = [i for i in incidents if i.state == "active"]
    if not active:
        return "no active incidents"
    first = active[0].title
    suffix = f" (+{len(active) - 1} more)" if len(active) > 1 else ""
    return f"{len(active)} active: {first}{suffix}"[:300]


def _upsert_incident(session: Session, app: str, incident: Incident, now: datetime) -> None:
    row_id = hashlib.sha256(f"{app}|{incident.external_id}".encode()).hexdigest()[:32]
    row = session.get(VendorIncident, row_id)
    if row is None:
        row = VendorIncident(id=row_id, app=app, external_id=incident.external_id)
        session.add(row)
    row.title = incident.title[:300]
    row.state = incident.state
    row.impact = incident.impact
    row.started_at = incident.started_at
    row.updated_at = incident.updated_at
    row.resolved_at = incident.resolved_at
    row.url = incident.url[:400]
    row.detail = incident.detail
    row.last_seen = now


def _failing_apps(session: Session) -> set[str]:
    """Apps whose chain currently has a failure worth explaining.

    Conformant chains need no status poll: an outage only matters when a read
    failed or access actually drifted.
    """
    rows = session.scalars(
        select(Grant.app).where(
            Grant.tenant == settings.tenant,
            Grant.result != "conformant",
        )
    ).all()
    return set(rows)


def collect_status(
    session: Session,
    sources: Iterable[StatusSource],
    *,
    now: datetime | None = None,
    apps: set[str] | None = None,
) -> list[VendorStatus]:
    """Poll declared sources, sparingly.

    Two independent brakes, evaluated before any HTTP call:
    - healthy chains are never polled (`state: idle`);
    - each app is fetched at most once every
      ``MUSTER_STATUS_MIN_INTERVAL_SECONDS`` (default 300s), using the persisted
      ``checked_at`` so restarts and manual runs cannot hammer a vendor.

    ``apps`` overrides the failing-app set for tests. One failing vendor never
    blocks the others.
    """
    now = now or utcnow()
    failing = apps if apps is not None else _failing_apps(session)
    min_interval = timedelta(seconds=settings.status_min_interval_seconds)
    rows: list[VendorStatus] = []

    for source in sources:
        row = session.get(VendorStatus, source.app)
        if row is None:
            # State must be valid even if an incident upsert flushes early.
            row = VendorStatus(app=source.app, state="unknown")
            session.add(row)
        row.url = source.url

        if source.app not in failing:
            row.state = "idle"
            row.summary = "no failures on this chain; status poll skipped"
            row.error = None
            session.flush()
            rows.append(row)
            continue

        if row.checked_at is not None and now - row.checked_at < min_interval:
            # Rate limited: keep the last real result, do not fetch again.
            log.debug("status poll for %s skipped: last fetch %s", source.app, row.checked_at)
            rows.append(row)
            continue

        error: str | None = None
        incidents: list[Incident] = []
        if source.format == "inline":
            incidents = list(source.inline)
        else:
            try:
                with outbound.client(
                    timeout=settings.status_timeout_seconds,
                    follow_redirects=True,
                    headers={"User-Agent": "muster status-check"},
                ) as http_client:
                    response = http_client.get(source.url)
                response.raise_for_status()
                incidents = parse_source(source, response.text, now=now)
            except Exception as exc:
                error = str(exc)[:200]
                log.warning("status fetch failed for %s (%s): %s", source.app, source.url, error)

        for incident in incidents:
            _upsert_incident(session, source.app, incident, now)

        row.state = _state_for(incidents, error)
        row.summary = _summary_for(incidents, error)
        row.checked_at = now
        row.error = error
        session.flush()
        rows.append(row)

    # An incident posted after the read failed still tags that period now.
    try:
        with session.begin_nested():
            attribute_outages(session, settings.tenant, now)
    except Exception:
        log.exception("outage attribution failed")
    session.commit()
    return rows


def active_incidents(session: Session, app: str | None = None) -> list[VendorIncident]:
    stmt = select(VendorIncident).where(VendorIncident.state == "active")
    if app:
        stmt = stmt.where(VendorIncident.app == app)
    stmt = stmt.order_by(VendorIncident.started_at.desc().nulls_last())
    return list(session.scalars(stmt).all())


def incident_context(session: Session) -> dict[str, VendorIncident]:
    """Most recent active incident per app, for finding annotation."""
    context: dict[str, VendorIncident] = {}
    for incident in active_incidents(session):
        context.setdefault(incident.app, incident)
    return context


@overload
def incident_dict(incident: VendorIncident) -> dict[str, Any]: ...


@overload
def incident_dict(incident: None) -> None: ...


@overload
def incident_dict(incident: VendorIncident | None) -> dict[str, Any] | None: ...


def incident_dict(incident: VendorIncident | None) -> dict[str, Any] | None:
    if incident is None:
        return None
    return {
        "app": incident.app,
        "title": incident.title,
        "impact": incident.impact,
        "state": incident.state,
        "started_at": incident.started_at,
        "updated_at": incident.updated_at,
        "url": incident.url,
    }
