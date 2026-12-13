"""Permanent, deterministic 6-digit numeric Test IDs (`001`..`999`, `001-000`..`999-999`).

Every Muster test (built-in risk/config check, canonical access test, or custom
Rego check) gets a stable integer ID in ``1..999999`` that is statelessly
identical across the web app, API, and ephemeral ``muster scan`` exports, and
never changes when a test transitions between Failing, Pending, Passing, or
Deactivated.

Display rules:
- ``1 <= n <= 999`` (upper 3 digits unused): 3 digits only (``001``, ``042``, ``999``).
- ``1000 <= n <= 999999`` (upper 3 digits used): ``DDD-DDD`` using ASCII hyphen-minus
  ``-`` (``001-000``, ``125-698``).
- Never prefix with ``#`` and never use em-dash or en-dash.
"""

from __future__ import annotations

import hashlib
import re

MIN_TEST_ID = 1
MAX_TEST_ID = 999_999
_CUSTOM_BASE = 100_000
_CUSTOM_SPAN = 900_000  # 100_000 .. 999_999

# ---------------------------------------------------------------------------
# Immutable built-in registries (1..999).
# NEVER renumber existing entries — append new built-ins to the next free ID.
# ---------------------------------------------------------------------------

BUILTIN_TYPE_IDS: dict[str, int] = {
    "active_after_contract_end": 1,
    "active_after_termination": 2,
    "admin_role": 3,
    "admin_role_not_read": 4,
    "admin_waiver_stale_after_move": 5,
    "api_key_creator_left": 6,
    "app_deactivation_off": 7,
    "app_group_priority_conflict": 8,
    "app_owner_left": 9,
    "app_user_sync_error": 10,
    "attribute_missing": 11,
    "baseline_group_app_mastered": 12,
    "break_glass_no_2sv": 13,
    "calendar_delegate_risk": 14,
    "cloud_identity_fallback": 15,
    "config_not_read": 16,
    "custom_type_attribute": 17,
    "direct_app_assignment": 18,
    "direct_user_bindings": 19,
    "dormant_active_account": 20,
    "duplicate_app_accounts": 21,
    "duplicate_people": 22,
    "email_mismatch": 23,
    "extra_app_member": 24,
    "gcp_bigquery_dataset_iam_risk": 25,
    "gcp_broad_principalset_wildcard": 26,
    "gcp_broad_sa_impersonation": 27,
    "gcp_bucket_iam_risk": 28,
    "gcp_custom_role_escalation": 29,
    "gcp_default_sa_privileged": 30,
    "gcp_deleted_iam_tombstone": 31,
    "gcp_domain_wide_iam_binding": 32,
    "gcp_external_iam_principal": 33,
    "gcp_hmac_key_leaver_or_aged": 34,
    "gcp_primitive_owner_editor_binding": 35,
    "gcp_project_ssh_metadata_key": 36,
    "gcp_public_iam_binding": 37,
    "gcp_sa_resource_iam_risk": 38,
    "gcp_wif_unrestricted_provider": 39,
    "gmail_delegate_risk": 40,
    "gmail_forwarding_leaver": 41,
    "group_allows_external": 42,
    "group_contains_org_wide": 43,
    "group_external_members": 44,
    "group_is_dynamic": 45,
    "group_push_and_assign_conflict": 46,
    "group_self_join": 47,
    "group_unexpected_owner": 48,
    "group_who_can_add": 49,
    "hidden_gal_unmanaged": 50,
    "import_failed": 51,
    "import_safeguard_stop": 52,
    "import_stale": 53,
    "inactive_admin_role": 54,
    "joiner_stuck_staged": 55,
    "mapping_group_expression": 56,
    "oauth_high_privilege_grant": 57,
    "oauth_token_leaver": 58,
    "orphaned_api_token": 59,
    "placeholder_email": 60,
    "premature_access": 61,
    "provisioning_admin_broken": 62,
    "rehire_inherited_access": 63,
    "rule_capacity": 64,
    "rule_cascade": 65,
    "rule_excluded_person": 66,
    "rule_exclusion_limit": 67,
    "rule_invalid": 68,
    "rule_targets": 69,
    "sa_key_creator_left": 70,
    "shared_drive_direct_leaver": 71,
    "slack_guest_in_usergroup": 72,
    "slack_guest_no_expiration": 73,
    "slack_guest_orphaned_sponsor": 74,
    "slack_guest_past_expiration": 75,
    "slack_inactive_admin_role": 76,
    "slack_primary_owner_unmanaged": 77,
    "subaddress_leaver_shadow": 78,
    "suspended_holds_license": 79,
    "suspended_in_privileged_group": 80,
    "suspended_split_brain": 81,
    "termination_lag": 82,
    "unapproved_wide_oauth_grant": 83,
    "unexplained_member": 84,
    "unknown_inbound_idp": 85,
    "unprovisioned_account": 86,
    "unused_grant": 87,
    "waived_leaver_excess_access": 88,
    "workspace_license_missing": 89,
    "workspace_ou_mismatch": 90,
    "workspace_sheet_iam_risk": 91,
    "dormant_service_credential": 92,
    "unmanaged_account": 93,
    "connector_stale": 94,
    "ungoverned_group_membership": 95,
}

# Synthetic passing access tests (`access:active:<app>` / legacy `access:all:<app>`): 201..220
BUILTIN_PASSING_ACCESS_IDS: dict[str, int] = {
    "idp": 201,
    "okta": 202,
    "workspace": 203,
    "gcp": 204,
    "slack": 205,
    "github": 206,
    "aws": 207,
    "entra": 208,
    "workday": 209,
    "core": 210,
}

# Synthetic passing leaver access tests (`access:leaver:<app>`): 221..240
BUILTIN_PASSING_LEAVER_ACCESS_IDS: dict[str, int] = {
    "idp": 221,
    "okta": 222,
    "workspace": 223,
    "gcp": 224,
    "slack": 225,
    "github": 226,
    "aws": 227,
    "entra": 228,
    "workday": 229,
    "core": 230,
}

# Canonical access root-cause tests keyed by (app, root_kind, no_baseline): 301..499
_CANONICAL_APPS: tuple[str, ...] = ("idp", "workspace", "gcp", "slack", "github", "aws")
_CANONICAL_HOPS: tuple[str, ...] = (
    "push",
    "app_state",
    "app_presence",
    "scim",
    "usergroup",
    "group_expansion",
    "iam_binding",
    "federation",
    "federation_config",
    "rule",
    "idp_group",
    "idp_profile",
    "connector_stale",
    "unmanaged_account",
    "retained_access",
    "stale_access",
    "out-of-band",
)


def _build_access_registry(start: int = 301) -> dict[tuple[str, str, bool], int]:
    reg: dict[tuple[str, str, bool], int] = {}
    num = start
    for app in _CANONICAL_APPS:
        for hop in _CANONICAL_HOPS:
            reg[(app, hop, False)] = num
            num += 1
        reg[(app, "app_presence", True)] = num
        num += 1
        reg[(app, "app_state", True)] = num
        num += 1
    return reg


BUILTIN_ACCESS_IDS: dict[tuple[str, str, bool], int] = _build_access_registry(start=301)
# Canonical leaver access root-cause tests keyed by (app, root_kind, no_baseline): 501..699
BUILTIN_LEAVER_ACCESS_IDS: dict[tuple[str, str, bool], int] = _build_access_registry(start=501)

_DIGITS_ONLY_RE = re.compile(r"^[0-9]{1,6}$")


def format_test_id(n: int) -> str:
    """Format a canonical integer test ID (`1..999999`) as `001` or `DDD-DDD`."""
    if not isinstance(n, int) or isinstance(n, bool) or n < MIN_TEST_ID or n > MAX_TEST_ID:
        raise ValueError(f"test ID must be an integer in {MIN_TEST_ID}..{MAX_TEST_ID}, got {n!r}")
    padded = f"{n:06d}"
    if n < 1000:
        return padded[3:]
    return f"{padded[:3]}-{padded[3:]}"


def parse_test_number(raw: str) -> int | None:
    """Parse a user/URL test ID into its integer (`1..999999`), or None if not numeric.

    Accepts: ``001``, ``042``, ``125-698``, ``000-001``, ``125 698``, ``000001``,
    ``125698``, ``1``, ``rc-001``, ``rc-125-698``, ``rc-000001``, ``rc-125698``.
    Rejects legacy hex IDs like ``rc-a1b2c3d4e5f6a7b8`` or ``type:...``.
    """
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.lower().startswith("rc-"):
        cleaned = cleaned[3:]
    # Allow ASCII hyphen-minus or space separators between digit groups only.
    compact = cleaned.replace("-", "").replace(" ", "")
    if not _DIGITS_ONLY_RE.match(compact):
        return None
    val = int(compact)
    if val < MIN_TEST_ID or val > MAX_TEST_ID:
        return None
    return val


def test_id_search_tokens(n: int) -> str:
    """Space-joined search tokens matching all human input variants for `n`."""
    padded = f"{n:06d}"
    tokens = {
        format_test_id(n),
        padded,
        f"{padded[:3]}-{padded[3:]}",
        f"{padded[:3]} {padded[3:]}",
        str(n),
    }
    return " ".join(sorted(tokens))


def _hash_custom_id(canonical_key: str) -> int:
    digest = hashlib.sha256(canonical_key.encode("utf-8")).digest()
    val = int.from_bytes(digest[:4], "big")
    return _CUSTOM_BASE + (val % _CUSTOM_SPAN)


def test_number_for_type(type_id: str, *, custom_code: int | None = None) -> int:
    """Return the permanent integer ID for a risk/config check `type_id`."""
    if custom_code is not None and MIN_TEST_ID <= custom_code <= MAX_TEST_ID:
        return custom_code
    if type_id in BUILTIN_TYPE_IDS:
        return BUILTIN_TYPE_IDS[type_id]
    return _hash_custom_id(f"type:{type_id}")


def test_number_for_passing_access(app: str, scenario: str = "active") -> int:
    """Return the permanent integer ID for a passing synthetic access test (`active` or `leaver`)."""
    key = app.strip().lower()
    scen = scenario.strip().lower() or "active"
    if scen == "leaver":
        if key in BUILTIN_PASSING_LEAVER_ACCESS_IDS:
            return BUILTIN_PASSING_LEAVER_ACCESS_IDS[key]
        return _hash_custom_id(f"access:leaver:{key}")
    if key in BUILTIN_PASSING_ACCESS_IDS:
        return BUILTIN_PASSING_ACCESS_IDS[key]
    return _hash_custom_id(f"access:all:{key}")


def test_number_for_access(
    app: str,
    root_kind: str,
    *,
    no_baseline: bool = False,
    kind: str = "",
    scenario: str = "active",
) -> int:
    """Return the permanent integer ID for an access root-cause test.

    Keyed strictly on ``(app, root_kind, no_baseline, scenario)`` — matching
    ``root_group_id()`` — so a group's ID is independent of SQL row order
    across SQLite and Postgres.
    """
    del kind
    app_key = app.strip().lower()
    hop_key = root_kind.strip().lower()
    scen = scenario.strip().lower() or "active"
    reg_key = (app_key, hop_key, bool(no_baseline))
    if scen == "leaver":
        if reg_key in BUILTIN_LEAVER_ACCESS_IDS:
            return BUILTIN_LEAVER_ACCESS_IDS[reg_key]
        return _hash_custom_id(f"access:leaver:{app_key}:{hop_key}:{'nb' if no_baseline else 'b'}")
    if reg_key in BUILTIN_ACCESS_IDS:
        return BUILTIN_ACCESS_IDS[reg_key]
    return _hash_custom_id(f"access:{app_key}:{hop_key}:{'nb' if no_baseline else 'b'}")
