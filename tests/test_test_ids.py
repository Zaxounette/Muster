"""Tests for permanent 6-digit numeric Test IDs and core multi-tool deduplication (#102)."""

from __future__ import annotations

import pytest

from muster import test_ids
from muster.finding_types import CORE_USES, catalog
from muster.scan import run_ephemeral_scan
from muster.test_ids import (
    BUILTIN_ACCESS_IDS,
    BUILTIN_PASSING_ACCESS_IDS,
    BUILTIN_TYPE_IDS,
    format_test_id,
    parse_test_number,
)


def test_format_test_id_rules() -> None:
    assert format_test_id(1) == "001"
    assert format_test_id(42) == "042"
    assert format_test_id(999) == "999"
    assert format_test_id(1000) == "001-000"
    assert format_test_id(14205) == "014-205"
    assert format_test_id(125698) == "125-698"
    assert format_test_id(999999) == "999-999"
    # Strictly ASCII hyphen-minus, never em-dash/en-dash, no # prefix
    assert "-" in format_test_id(125698)
    assert "—" not in format_test_id(125698)
    assert "–" not in format_test_id(125698)
    assert not format_test_id(1).startswith("#")

    for bad in (0, -1, 1_000_000):
        with pytest.raises(ValueError):
            format_test_id(bad)


def test_parse_test_number_accepts_all_human_and_url_variants() -> None:
    assert parse_test_number("001") == 1
    assert parse_test_number("1") == 1
    assert parse_test_number("000001") == 1
    assert parse_test_number("000-001") == 1
    assert parse_test_number("000 001") == 1
    assert parse_test_number("rc-001") == 1
    assert parse_test_number("rc-000001") == 1
    assert parse_test_number("125-698") == 125698
    assert parse_test_number("125 698") == 125698
    assert parse_test_number("125698") == 125698
    assert parse_test_number("rc-125-698") == 125698
    assert parse_test_number("rc-125698") == 125698

    # Rejects legacy hex IDs, composite IDs, and out-of-range values
    assert parse_test_number("rc-a1b2c3d4e5f6a7b8") is None
    assert parse_test_number("type:admin_role:idp") is None
    assert parse_test_number("access:all:workspace") is None
    assert parse_test_number("0") is None
    assert parse_test_number("1000000") is None
    assert parse_test_number("") is None


def test_builtin_registries_have_no_collisions_and_cover_catalog() -> None:
    all_nums = (
        list(BUILTIN_TYPE_IDS.values())
        + list(BUILTIN_PASSING_ACCESS_IDS.values())
        + list(BUILTIN_ACCESS_IDS.values())
    )
    assert len(all_nums) == len(set(all_nums)), "collision detected across built-in test ID registries"
    assert all(1 <= n <= 999 for n in all_nums)

    for t_id, ftype in catalog().items():
        if ftype.kind == "type":
            assert t_id in BUILTIN_TYPE_IDS, f"built-in type {t_id!r} missing from BUILTIN_TYPE_IDS"

    # Custom/unregistered checks hash deterministically into 100000..999999 (DDD-DDD)
    c1 = test_ids.test_number_for_type("custom_org_secret_rule")
    c2 = test_ids.test_number_for_type("custom_org_secret_rule")
    assert c1 == c2
    assert 100_000 <= c1 <= 999_999
    assert "-" in format_test_id(c1)


def test_no_phantom_duplicate_core_rows_and_id_parity(client) -> None:
    client.post("/api/v1/reconcile")
    api_items = client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
    scan_snap = run_ephemeral_scan(demo=True)
    scan_items = scan_snap["tests"]

    # Zero phantom duplicate rows on IdP for CORE_USES checks failing on downstream tools
    for dataset in (api_items, scan_items):
        for core_check in CORE_USES:
            matching = [it for it in dataset if it["type_id"] == core_check]
            failing_apps = {it["app"] for it in matching if it["status"] != "passing"}
            if failing_apps:
                assert not any(
                    it["status"] == "passing" and it["app"] == "idp" for it in matching
                ), f"phantom Passing IdP row emitted for {core_check}: {matching}"

    # 1:1 display_id parity between web API and ephemeral CLI scan for all shared tests
    api_by_id = {it["id"]: it["display_id"] for it in api_items}
    scan_by_id = {it["id"]: it["display_id"] for it in scan_items}
    shared = set(api_by_id) & set(scan_by_id)
    assert shared, "expected overlapping tests between API and demo scan"
    for tid in shared:
        assert api_by_id[tid] == scan_by_id[tid]
    assert len(api_items) == len({it["test_number"] for it in api_items}), "duplicate test_number in /api/v1/tests"
    assert len(scan_items) == len({it["test_number"] for it in scan_items}), "duplicate test_number in demo scan"


def test_numeric_id_url_resolution_search_and_permanence(client) -> None:
    client.post("/api/v1/reconcile")
    items = client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
    target = next(it for it in items if it["type_id"] == "extra_app_member")
    num = target["test_number"]
    disp = target["display_id"]
    padded = f"{num:06d}"
    assert target["detail_route"] == f"/rc/{disp}"

    # All URL forms resolve cleanly to the same test
    for variant in (disp, padded, f"rc-{disp}", f"rc-{padded}", target["id"]):
        resp = client.get(f"/api/v1/tests/{variant}")
        assert resp.status_code == 200, f"failed to resolve /api/v1/tests/{variant}"
        body = resp.json()
        assert body["display_id"] == disp
        assert body["test_number"] == num

    # Search matches dashed, spaced, 6-digit padded, and 3-digit forms
    for q in (disp, padded, f"{padded[:3]}-{padded[3:]}", f"{padded[:3]} {padded[3:]}"):
        res = client.get("/api/v1/tests", params={"status": "all", "q": q}).json()["items"]
        assert any(it["test_number"] == num for it in res), f"search q={q!r} missed test {disp}"

    # Permanence across Deactivated -> Active transition
    passing_check = next(it for it in items if it["can_toggle"] and it["status"] == "passing")
    orig_disp = passing_check["display_id"]
    resp_off = client.put(f"/api/v1/finding-types/{passing_check['type_id']}/enabled", json={"enabled": False})
    assert resp_off.status_code == 200
    deactivated = next(
        it
        for it in client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
        if it["type_id"] == passing_check["type_id"]
    )
    assert deactivated["status"] == "deactivated"
    assert deactivated["display_id"] == orig_disp
    resp_on = client.put(f"/api/v1/finding-types/{passing_check['type_id']}/enabled", json={"enabled": True})
    assert resp_on.status_code == 200

    # Search tokens include all expected variants
    tokens = test_ids.test_id_search_tokens(125698)
    for tok in ("125-698", "125 698", "125698"):
        assert tok in tokens


def test_numeric_id_search_does_not_leak_unrelated_member_substrings(client) -> None:
    """Searching `345` must return ONLY Test 345, not unrelated tests whose members contain `345`."""
    client.post("/api/v1/reconcile")
    res_345 = client.get("/api/v1/tests", params={"status": "all", "q": "345"}).json()["items"]
    assert [it["display_id"] for it in res_345] == ["345"]

    res_030 = client.get("/api/v1/tests", params={"status": "all", "q": "030"}).json()["items"]
    assert [it["display_id"] for it in res_030] == ["030"]

    # Non-matching numeric string falls back cleanly to normal substring search without error
    res_none = client.get("/api/v1/tests", params={"status": "all", "q": "999998"}).json()["items"]
    assert res_none == []

    # All built-in demo tests stay in the 001..999 3-digit range (including unmanaged_account -> 093)
    all_items = client.get("/api/v1/tests", params={"status": "all"}).json()["items"]
    assert all(1 <= it["test_number"] <= 999 for it in all_items), [
        (it["display_id"], it["type_id"]) for it in all_items if it["test_number"] > 999
    ]
    scan_snap = run_ephemeral_scan(demo=True)
    assert all(1 <= it["test_number"] <= 999 for it in scan_snap["tests"]), [
        (it["display_id"], it["type_id"]) for it in scan_snap["tests"] if it["test_number"] > 999
    ]
