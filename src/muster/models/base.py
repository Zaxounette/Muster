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


# Per-tool and per-endpoint minimum grace-window floors (minutes).
# Concept preserved; values reset to None ("Unknown") pending empirical
# re-calibration against the 3-tier sync model (fast=2m, medium=15m, full=6h).
TOOL_MIN_SLA_MINUTES: dict[str, int | None] = {
    "idp": None,
    "slack": None,
    "github": None,
    "workspace": None,
    "aws": None,
    "gcp": None,
}

STEP_MIN_SLA_MINUTES: dict[str, int | None] = {
    "idp_profile": None,
    "idp_group": None,
    "rule": None,
    "push": None,
    "scim": None,
    "app_state": None,
    "app_presence": None,
    "usergroup": None,
    "group_expansion": None,
    "iam_binding": None,
    "federation": None,
    "federation_config": None,
    "unused_grant": None,
}


def sla_floor_for(app: str = "", step: str = "", type_id: str = "") -> int | None:
    """Minimum verifiable grace-window floor (minutes) for a tool and step, or None if uncalibrated."""
    candidates: list[int] = []
    tool_val = TOOL_MIN_SLA_MINUTES.get(app.lower()) if app else None
    if tool_val is not None and tool_val > 0:
        candidates.append(tool_val)
    for key in (step, type_id):
        step_val = STEP_MIN_SLA_MINUTES.get(key)
        if step_val is not None and step_val > 0:
            candidates.append(step_val)
    try:
        from ..connectors.plugin import discover_plugins

        for p_spec in discover_plugins().values():
            if app in p_spec.apps or (app == "idp" and "directory" in p_spec.provides):
                if p_spec.min_sla_minutes and int(p_spec.min_sla_minutes) > 0:
                    candidates.append(int(p_spec.min_sla_minutes))
                if step in p_spec.step_min_sla_minutes and int(p_spec.step_min_sla_minutes[step]) > 0:
                    candidates.append(int(p_spec.step_min_sla_minutes[step]))
    except Exception:
        # Plugin discovery is best-effort when computing static defaults outside an app context.
        return max(candidates) if candidates else None
    return max(candidates) if candidates else None


def sla_minutes_for(
    lifecycle: str,
    spec: Spec,
    *,
    app: str = "",
    step: str = "",
    type_id: str = "",
) -> int | None:
    """Effective grace window (minutes) for a lifecycle, bounded by tool/step minimum floor when calibrated."""
    conn_grace = spec.connector_grace_minutes.get(app.lower()) if app else None
    if lifecycle == "leaver":
        base = max(spec.leaver_sla_minutes, conn_grace) if conn_grace is not None else spec.leaver_sla_minutes
    elif lifecycle == "mover":
        base = spec.mover_overlap_minutes
    elif lifecycle == "active":
        base = conn_grace if conn_grace is not None else spec.sla_minutes
    else:
        return None
    floor = sla_floor_for(app=app, step=step, type_id=type_id)
    return max(base, floor) if floor is not None else base


NO_BASELINE = "no-baseline"

PRODUCT_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "baseline": ("active", "unmanaged", "unexplained", "config", "connector"),
    "leavers": ("leaver", "connector"),
}
PRODUCT_PATTERN = "^(baseline|leavers|all)$"


def product_lifecycle(product: str) -> tuple[str, ...] | None:
    """The grant lifecycles a product shows; None for "all"."""
    return PRODUCT_LIFECYCLE.get(product)


ACCESS_LIFECYCLES: tuple[str, ...] = ("active", "leaver")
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
