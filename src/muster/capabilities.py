"""Core capability descriptor with extension hook."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .extensions import directory_aggregator, extension_edition, extension_features

CORE_FEATURES: tuple[str, ...] = (
    "connectors",
    "checks",
    "baselines",
    "api_tokens",
    "local_admin",
)

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


def features_dict() -> dict[str, bool]:
    """Return active Core capability flags plus any extension-provided flags."""
    features: dict[str, bool] = {name: True for name in CORE_FEATURES}
    features["multi_idp"] = directory_aggregator() is not None
    features.update(extension_features())
    return features


@router.get("/capabilities")
def get_capabilities() -> dict[str, Any]:
    """Public capability descriptor so the dashboard can discover active features."""
    return {
        "edition": extension_edition() or "core",
        "features": features_dict(),
    }
