"""Display names for app keys in outbound text (alerts). Each plugin names its apps."""

from __future__ import annotations


def app_name(app: str) -> str:
    from .connectors.plugin import app_label

    return app_label(app)
