"""The identity provider's name for text that code composes.

Text is shown exactly as written: nothing rewrites words after the fact
(user decision, 2026-11-19). Where code builds a sentence about the
connected identity provider, it puts the name in the template itself with
these helpers ("Missing in Okta"). Catalog files and plugin texts say
exactly what is shown.
"""

from __future__ import annotations


def idp_name() -> str:
    """The connected identity provider's name, or "" when none is known."""
    from .connectors.plugin import idp_label

    name = idp_label()
    return "" if name in ("Identity provider", "") else name


def the_idp() -> str:
    """For running text: "Okta", or "the identity provider" when none is connected."""
    return idp_name() or "the identity provider"


def idp_title() -> str:
    """At the start of a label: "Okta", or "Identity provider"."""
    return idp_name() or "Identity provider"
