from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from ..connectors.base import World, cap_raw, raw_http
from ..connectors.plugin import ConfigIssue
from ..spec import Baseline, GrantTarget, Spec

# Directory user statuses that represent an employee still in the organization
# (active, temporarily locked/recovering, or pre-start staged/provisioned).
# Only suspended/deprovisioned (and similar offboarded statuses) are leavers.
STILL_ACTIVE_STATUSES = frozenset({
    "active", "locked_out", "recovery", "password_expired", "staged", "provisioned",
})


@dataclass(frozen=True)
class HopResult:
    kind: str
    name: str
    status: str  # ok | warn | drift | unk
    detail: str
    evidence: str
    note: str | None = None
    caused_by: str | None = None
    gap: str | None = None  # plan/SKU requirement when this is a coverage gap
    raw: str | None = None  # exact vendor response behind this step
    proof_limit: str | None = None  # why this step proves less (PROOF_LIMITS)


@dataclass(frozen=True)
class GrantResult:
    id: str
    baseline_id: str
    person_id: str
    person_name: str
    app: str
    group: str
    chain: str
    result: str  # conformant | drifted | unverifiable
    phase: str | None  # transient | stuck
    region: str | None  # systemic | config | out-of-band
    verification: str  # verified_at_app | config_and_logs | idp_signals_only | unverifiable
    expected: str
    actual: str
    age_minutes: int
    hops: tuple[HopResult, ...]
    person_email: str = ""
    # "active": expected = access present. "leaver": expected = access removed.
    lifecycle: str = "active"
    # Set when the finding's severity does not come from its steps (config issues).
    severity: str | None = None
    # Finding types (v0.55.0): results with the same key are one root cause,
    # whatever their group; each result is one affected item.
    type_key: str | None = None


def _encode_segment(value: str) -> str:
    """Percent-encode ':' (and '%') so grant_id segments never collide with the delimiter."""
    if "%" not in value and ":" not in value:
        return value
    return value.replace("%", "%25").replace(":", "%3A")


def _decode_segment(value: str) -> str:
    if "%" not in value:
        return value
    return value.replace("%3A", ":").replace("%25", "%")


def target_key(targets: Sequence[GrantTarget] | None, target: GrantTarget) -> str:
    """'' unless another target of the baseline has the same app, path and group.

    Then the binding (or role), scope and pool tell them apart. Found live
    (2026-11-17): two GCP bindings on one group shared one grant id, so one
    hid the other. Other ids keep their old form, so their history goes on.
    """
    same = [t for t in targets or () if (t.app, t.path, t.group) == (target.app, target.path, target.group)]
    if len(same) < 2:
        return ""
    key = f"{target.binding or target.role or ''}@{target.scope or ''}"
    if target.pool:
        key += f"@{target.pool}"
    # Deterministically disambiguate if principal_group or expected_ou still differs.
    base_matches = [
        t for t in same
        if (t.binding or t.role or "", t.scope or "", t.pool or "")
        == (target.binding or target.role or "", target.scope or "", target.pool or "")
    ]
    if len(base_matches) >= 2:
        if target.principal_group:
            key += f"@{target.principal_group}"
        if target.expected_ou:
            key += f"@{target.expected_ou}"
    return key


def make_grant_id(tenant: str, baseline_id: str, targets: Sequence[GrantTarget] | None, target: GrantTarget,
                  person_id: str) -> str:
    key = target_key(targets, target)
    parts = [
        _encode_segment(tenant),
        _encode_segment(baseline_id),
        _encode_segment(target.app),
        _encode_segment(target.path),
        _encode_segment(target.group),
    ]
    if key:
        parts.append(_encode_segment(key))
    parts.append(_encode_segment(person_id))
    return ":".join(parts)


def grant_id(tenant: str, baseline: Baseline, target: GrantTarget, person_id: str) -> str:
    return make_grant_id(tenant, baseline.id, baseline.grants, target, person_id)


def parse_grant_id(gid: str) -> tuple[str, str, str, str, str, str]:
    """(baseline, app, path, group, key, person) from tenant:baseline:app:path:group[:key]:person."""
    parts = [_decode_segment(p) for p in gid.split(":")]
    if len(parts) == 7:
        return parts[1], parts[2], parts[3], parts[4], parts[5], parts[6]
    if len(parts) >= 6:
        return parts[1], parts[2], parts[3], parts[4], "", parts[-1]
    return "", "", "", "", "", gid


def find_target(targets: Sequence[GrantTarget] | None, gid: str) -> GrantTarget | None:
    """The target of the baseline that this grant id names, or None."""
    _, app, path, group, key, _ = parse_grant_id(gid)
    return next((t for t in targets or () if (t.app, t.path, t.group) == (app, path, group)
                 and target_key(targets, t) == key), None)


def _baseline_targets(spec: Spec, baseline_id: str) -> tuple[GrantTarget, ...]:
    return next((b.grants for b in spec.baselines if b.id == baseline_id), ())


def _verification(result: str, hops: list[HopResult]) -> str:
    """How strongly the outcome is proven, not how much we like it."""
    if result == "unverifiable":
        return "unverifiable"
    kinds = {h.kind for h in hops}

    # Expanded membership plus a resolved binding proves effective access, not
    # just configuration. If the binding is still propagating (or the person is
    # missing), the expansion is evidence at app either way.
    expansion = [h for h in hops if h.kind == "group_expansion"]
    bindings = [h for h in hops if h.kind == "iam_binding"]
    if expansion and (
        any(h.status != "ok" for h in expansion)
        or all(h.status == "ok" for h in bindings)
    ):
        return "verified_at_app"

    # C1: Google's own evaluation of the access (allow and deny policies).
    if kinds & {"app_state", "scim", "usergroup", "effective_access"}:
        return "verified_at_app"
    if "app_presence" in kinds:
        return "app_presence"
    if kinds & {"iam_binding", "google_group", "group_expansion"}:
        return "config_and_logs"
    return "idp_signals_only"


def _raw_error(exc: Exception) -> str | None:
    """The vendor's own error response when the exception carries one."""
    response = getattr(exc, "response", None)
    if response is not None:
        return raw_http(response)
    return cap_raw(f"{type(exc).__name__}: {exc}")


def _usage_hop(world: World, target: GrantTarget, person_id: str, days: int) -> HopResult | None:
    """C4: "Last use", never part of the verdict; a warning when unused for `days`."""
    reader = getattr(world, "last_use", None)
    usage = reader(target, person_id) if callable(reader) else None
    if usage is None:
        return None
    now = datetime.now(UTC)

    def ago(when: datetime) -> int:
        aware = when if when.tzinfo else when.replace(tzinfo=UTC)
        return max(0, (now - aware).days)

    if usage.at is not None:
        age = ago(usage.at)
        detail = "last use today" if age == 0 else f"last use {age} {'day' if age == 1 else 'days'} ago"
    elif usage.since is not None:
        age = ago(usage.since)
        detail = f"never used (account made {age} {'day' if age == 1 else 'days'} ago)"
    elif usage.lookback_days is not None:
        age, detail = usage.lookback_days, f"not used in {usage.lookback_days} days"
    else:
        age, detail = days, "never used"
    unused = age >= days
    note = usage.note
    if unused:
        note = (f"Not used for {days} days or more. This does not change the result. If the person does "
                "not need the access, change the baseline." + (f" {usage.note}" if usage.note else ""))
    return HopResult("usage", "Last use", "warn" if unused else "ok", detail, usage.source, note, raw=usage.raw)


def unused_grant_issues(results: list[GrantResult]) -> list[tuple[str, ConfigIssue]]:
    """C4: conformant grants whose "Last use" step is a warning, evaluated via OPA/Rego."""
    from ..connectors.plugin import app_label
    from ..rego.engine import BUILTIN_CHECKS_DIR, RegoEngine

    if not results:
        return []
    engine = RegoEngine((BUILTIN_CHECKS_DIR / "core",))
    inventory = {
        "grants": [
            {
                "id": r.id,
                "baseline_id": r.baseline_id,
                "person_id": r.person_id,
                "person_name": r.person_name,
                "person_email": r.person_email,
                "app": r.app,
                "app_label": app_label(r.app),
                "group": r.group,
                "chain": r.chain,
                "result": r.result,
                "lifecycle": r.lifecycle,
                "hops": [
                    {"kind": h.kind, "status": h.status, "detail": h.detail, "evidence": h.evidence}
                    for h in r.hops
                ],
            }
            for r in results
        ]
    }
    return [("usage", issue) for issue in engine.evaluate(inventory, only={"unused_grant"})]
