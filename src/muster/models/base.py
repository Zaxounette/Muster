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


# Per-tool and per-endpoint minimum SLA floors (minutes), bounded by vendor API
# eventual consistency + 2x Muster poll interval (scheduler.py: fast=5m, medium=15m, full=60m).
TOOL_MIN_SLA_MINUTES: dict[str, int] = {
    "idp": 10,
    "slack": 15,
    "github": 15,
    "workspace": 20,
    "aws": 30,
    "gcp": 45,
}

STEP_MIN_SLA_MINUTES: dict[str, int] = {
    "idp_profile": 10,
    "idp_group": 10,
    "rule": 10,
    "push": 15,
    "scim": 15,
    "app_state": 15,
    "app_presence": 15,
    "usergroup": 15,
    "group_expansion": 20,
    "iam_binding": 45,
    "federation": 45,
    "federation_config": 45,
    "unused_grant": 120,
}


def sla_floor_for(app: str = "", step: str = "", type_id: str = "") -> int:
    """Minimum verifiable SLA floor (minutes) for a tool and endpoint/step."""
    tool_floor = TOOL_MIN_SLA_MINUTES.get(app.lower(), 15 if app else 0)
    step_floor = max(
        STEP_MIN_SLA_MINUTES.get(step, 0),
        STEP_MIN_SLA_MINUTES.get(type_id, 0),
    )
    try:
        from ..connectors.plugin import discover_plugins

        for p_spec in discover_plugins().values():
            if app in p_spec.apps or (app == "idp" and "directory" in p_spec.provides):
                tool_floor = max(tool_floor, int(p_spec.min_sla_minutes or 0))
                if step in p_spec.step_min_sla_minutes:
                    step_floor = max(step_floor, int(p_spec.step_min_sla_minutes[step]))
    except Exception:
        # Plugin discovery is best-effort when computing static defaults outside an app context.
        return max(tool_floor, step_floor)
    return max(tool_floor, step_floor)


def sla_minutes_for(
    lifecycle: str,
    spec: Spec,
    *,
    app: str = "",
    step: str = "",
    type_id: str = "",
) -> int | None:
    """Effective SLA window (minutes) for a lifecycle, bounded by tool/step minimum floor."""
    if lifecycle == "leaver":
        base = spec.leaver_sla_minutes
    elif lifecycle == "mover":
        base = spec.mover_overlap_minutes
    elif lifecycle == "active":
        base = spec.sla_minutes
    else:
        return None
    floor = sla_floor_for(app=app, step=step, type_id=type_id)
    return max(base, floor)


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
