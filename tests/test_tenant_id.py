"""Tenant ID UUID v4 enforcement (#197)."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from muster.config import DEFAULT_DEV_TENANT, Settings


def test_default_tenant_is_valid_uuid4():
    s = Settings()
    assert s.tenant == DEFAULT_DEV_TENANT
    parsed = uuid.UUID(s.tenant)
    assert parsed.version == 4
    assert str(parsed) == s.tenant


def test_valid_uuid4_accepted_and_lowercased():
    upper = "550E8400-E29B-41D4-A716-446655440000"
    s = Settings(tenant=upper)
    assert s.tenant == upper.lower()

    generated = str(uuid.uuid4())
    assert Settings(tenant=generated).tenant == generated


@pytest.mark.parametrize(
    "bad_tenant",
    [
        "",
        "acme",
        "default",
        "not-a-uuid",
        # UUID v1
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",
        # UUID v3
        "a3bb189e-8bf9-3888-9912-ace4e6543002",
        # UUID v5
        "886313e1-3b8a-5372-9b90-0c9aee199e5d",
        # Non-canonical (missing hyphens)
        "550e8400e29b41d4a716446655440000",
    ],
)
def test_non_uuid4_tenant_rejected(bad_tenant: str):
    with pytest.raises(ValidationError, match="MUSTER_TENANT"):
        Settings(tenant=bad_tenant)
