"""Comparison keys for identifiers that cross vendors (audit #41).

Muster joins people and groups across tools by email and name. Each tool
can send the same text in a different Unicode form (NFC "é" against NFD
"e" + U+0301), case, or domain spelling (Unicode against punycode). A
private ``.lower()`` at each join treated those as different people.

Keys are for **comparing and joining only**. What a vendor sent is still
stored and shown exactly as written. Standard library ``unicodedata`` and
the ``idna`` package (IDNA 2008 with UTS #46 mapping; the stdlib codec is
IDNA 2003).

- ``email_key``: NFC, case-folded local part, IDNA ASCII domain. Real
  directories fold the local part too, though RFC 5321 allows case in it.
- ``name_key``: NFC, case-folded, outer spaces removed. No compatibility
  folding (NFKC): a full-width "＠" or a look-alike letter must not match the
  real one. (A look-alike check for mixed scripts is a proposal in
  security/TRUSTED-LIBS.md, not built.)
"""

from __future__ import annotations

import unicodedata

import idna


def name_key(value: object) -> str:
    """A group, handle or role name for comparison."""
    return unicodedata.normalize("NFC", str(value or "")).strip().casefold()


def email_key(value: object) -> str:
    """An email address for comparison; text without "@" gets ``name_key``."""
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    local, at, domain = text.rpartition("@")
    if not at:
        return text.casefold()
    return f"{local.casefold()}@{domain_key(domain)}"


def canonical_base_email(value: object) -> str:
    """Strip any ``+tag`` sub-address from the local part after ``email_key`` folding."""
    norm = email_key(value)
    local, at, domain = norm.rpartition("@")
    if not at or "+" not in local:
        return norm
    base_local = local.split("+", 1)[0]
    return f"{base_local}@{domain}" if base_local else norm


def member_key(value: object) -> str:
    """A cloud IAM member ("user:a@b.com", "group:g@b.com") for comparison: kind and email folded."""
    text = str(value or "").strip()
    kind, colon, rest = text.partition(":")
    if not colon:
        return email_key(text)
    return f"{kind.casefold()}:{email_key(rest)}"


def domain_key(domain: str) -> str:
    """The ASCII (punycode) form of a domain, lower case; the folded text when it is not a valid name."""
    text = unicodedata.normalize("NFC", domain).strip().rstrip(".")
    try:
        return idna.encode(text, uts46=True).decode("ascii").lower()
    except (idna.IDNAError, UnicodeError, ValueError):
        return text.casefold()

