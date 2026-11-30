"""Remediation links on a root cause (S3, user decision 2026-11-16; v0.61.0).

A link to the ticket or the message where the team handles a root cause
(https only). It belongs to the root cause, so every finding in it carries
the link, also one that joins later. The evidence pack shows the trail per
finding: found, the decisions, the links, closed.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .audit import new_id, record
from .config import settings
from .db import get_db
from .models import Finding, RemediationLink, utcnow
from .security import Principal, require_write
from .timeutil import iso_z

router = APIRouter(prefix="/api/v1/finding-groups", tags=["findings"])

MAX_LINKS = 20


def link_view(row: RemediationLink) -> dict[str, Any]:
    return {"id": row.id, "url": row.url, "label": row.label, "added_by": row.added_by,
            "added_at": iso_z(row.added_at)}


def links_by_group(session: Session, group_ids: set[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    stmt = select(RemediationLink).where(RemediationLink.tenant == settings.tenant)
    if group_ids is not None:
        if not group_ids:
            return {}
        stmt = stmt.where(RemediationLink.group_id.in_(group_ids))
    out: dict[str, list[dict[str, Any]]] = {}
    for row in session.scalars(stmt.order_by(RemediationLink.added_at)):
        out.setdefault(row.group_id, []).append(link_view(row))
    return out


def _member_ids(db: Session, gid: str) -> list[str]:
    from .subjects import finding_rows

    return [f.id for f, _ in finding_rows(db, settings.tenant, Finding.group_id == gid)]


class LinkBody(BaseModel):
    url: str = Field(min_length=10, max_length=600)
    label: str = Field(default="", max_length=80)


@router.post("/{gid}/links", status_code=status.HTTP_201_CREATED)
def add_link(gid: str, body: LinkBody, request: Request, db: Session = Depends(get_db),
             principal: Principal = Depends(require_write("findings:write"))) -> dict[str, Any]:
    members = _member_ids(db, gid)
    if not members:
        raise HTTPException(status_code=404, detail="root cause not found")
    url = body.url.strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise HTTPException(status_code=422, detail="A link must be an https address, for example a ticket or a message.")
    existing = list(db.scalars(select(RemediationLink).where(
        RemediationLink.tenant == settings.tenant, RemediationLink.group_id == gid)))
    if any(r.url == url for r in existing):
        raise HTTPException(status_code=409, detail="This root cause has this link already.")
    if len(existing) >= MAX_LINKS:
        raise HTTPException(status_code=409, detail=f"A root cause has {MAX_LINKS} links at most.")
    row = RemediationLink(id=new_id("rl_"), tenant=settings.tenant, group_id=gid, url=url,
                          label=body.label.strip() or parsed.hostname, added_by=principal.email, added_at=utcnow())
    db.add(row)
    # finding_ids: the evidence pack attaches the event to each finding.
    record(db, "finding_group.link_added", actor=principal, target_type="finding_group", target_id=gid,
           detail={"url": url, "label": row.label, "finding_ids": members}, request=request)
    db.commit()
    return link_view(row)


@router.delete("/{gid}/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_link(gid: str, link_id: str, request: Request, db: Session = Depends(get_db),
                principal: Principal = Depends(require_write("findings:write"))) -> None:
    row = db.get(RemediationLink, link_id)
    if row is None or row.tenant != settings.tenant or row.group_id != gid:
        raise HTTPException(status_code=404, detail="link not found")
    record(db, "finding_group.link_removed", actor=principal, target_type="finding_group", target_id=gid,
           detail={"url": row.url, "label": row.label, "finding_ids": _member_ids(db, gid)}, request=request)
    db.delete(row)
    db.commit()

