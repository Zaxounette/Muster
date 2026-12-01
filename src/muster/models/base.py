"""Shared ORM base, UTC timestamp helper, and lifecycle/phase constants."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy.orm import DeclarativeBase

if TYPE_CHECKING:
    from ..spec import Spec
    from .grants import Grant, Risk


def utcnow() -> datetime:
    """Naive UTC, deliberately.

    Timestamps are stored as naive UTC so SQLite (dev) and Postgres (prod) agree;
    SQLite discards tzinfo on the way in, and mixing aware and naive values is a
    trap when subtracting first_seen from "now".
    """
    return datetime.now(UTC).replace(tzinfo=None)


PHASE_RANK = {"stuck": 0, "transient": 1, "no_sla": 2}


def phase_of(grant: Grant | Risk) -> str:
    phase = grant.phase
    if grant.result == "drifted" and phase is not None and phase in ("stuck", "transient"):
        return phase
    return "no_sla"


def sla_minutes_for(lifecycle: str, spec: Spec) -> int | None:
    """The SLA window that applies to a lifecycle; None when there is none."""
    if lifecycle == "leaver":
        return spec.leaver_sla_minutes
    if lifecycle == "mover":
        return spec.mover_overlap_minutes
    if lifecycle == "active":
        return spec.sla_minutes
    return None


NO_BASELINE = "no-baseline"

PRODUCT_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "baseline": ("active", "mover", "unmanaged", "unexplained", "config", "connector"),
    "leavers": ("leaver", "connector"),
}
PRODUCT_PATTERN = "^(baseline|leavers|all)$"


def product_lifecycle(product: str) -> tuple[str, ...] | None:
    """The grant lifecycles a product shows; None for "all"."""
    return PRODUCT_LIFECYCLE.get(product)


ACCESS_LIFECYCLES: tuple[str, ...] = ("active", "mover", "leaver")
RISK_LIFECYCLES: tuple[str, ...] = ("unmanaged", "unexplained", "config", "connector")
GRANT_KIND_PATTERN = "^(access|risk|all)$"


def access_lifecycles(product: str = "all") -> tuple[str, ...]:
    """The access lifecycles a product shows."""
    shown = product_lifecycle(product)
    return tuple(c for c in ACCESS_LIFECYCLES if shown is None or c in shown)


def kind_lifecycles(product: str, kind: str) -> tuple[str, ...] | None:
    """Lifecycles for a product and a kind (access, risk or all); None means no filter."""
    shown = product_lifecycle(product)
    if kind == "access":
        return access_lifecycles(product)
    if kind == "risk":
        return tuple(c for c in RISK_LIFECYCLES if shown is None or c in shown)
    return shown


def is_risk_id(grant_id: str, tenant: str) -> bool:
    """An id in the form of a risk (old history periods may still carry one)."""
    return grant_id.startswith(tuple(f"{tenant}:{p}:" for p in RISK_LIFECYCLES))


class Base(DeclarativeBase):
    pass
