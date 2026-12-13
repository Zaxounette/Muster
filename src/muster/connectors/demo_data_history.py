"""Synthetic history for the development tenant.

The demo data world is static, so its real history only starts when the server
first runs. This module back-fills a scripted, labelled past so history views
and evidence packs have realistic timelines:

- hire dates per person; a new hire's grant starts at hire, not before;
- for every open finding, the drift starts at the finding's ``first_seen`` in
  the database and turns from transient to stuck after the spec's SLA, which
  is exactly how reconcile classifies it, so the timeline agrees with the DB;
- a few past episodes (broken, then fixed) on grants that are healthy now.

It only writes before the first real period of each grant. The last synthetic
stretch, when it has the same state as that first real period, extends it
instead of adding a synthetic "change". Every row it touches has ``synthetic=True``.
Seeding runs once per database: a second call does nothing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..history import _diff, state_hash
from ..models import Finding, Grant, GrantPeriod
from ..spec import Spec
from .base import NON_VERDICT_KINDS

# Days since each person was hired. The support L1 wave and Ana are new hires:
# their grants start with the drift itself (see GRANT_STARTS_WITH_DRIFT).
HIRED_DAYS_AGO: dict[str, float] = {
    "u-uhura": 0.2, "u-sulu": 0.2, "u-chekov": 0.2, "u-worf": 0.2, "u-bashir": 0.2,
    "u-geordi": 412, "u-scotty": 128, "u-obrien": 305, "u-torres": 690, "u-kira": 94,
    "u-dax": 520, "u-picard": 233, "u-seven": 31, "u-troi": 47,
}

# Grants whose current drift is also their beginning: a new hire whose access
# never arrived, a baseline added recently, a binding granted recently.
GRANT_STARTS_WITH_DRIFT: set[tuple[str, str, str, str]] = {
    ("workspace", "auto", "app-support-l1", "u-uhura"),
    ("workspace", "auto", "app-support-l1", "u-sulu"),
    ("workspace", "auto", "app-support-l1", "u-chekov"),
    ("workspace", "auto", "app-support-l1", "u-worf"),
    ("workspace", "auto", "app-support-l1", "u-bashir"),
    ("workspace", "auto", "emea-oncall", "u-geordi"),  # baseline added; Dan was never added
}


@dataclass(frozen=True)
class Episode:
    """A past breakage that was repaired. Times are relative to now."""

    days_ago: float
    minutes: int
    hop_kind: str
    detail: str
    region: str
    actual: str = "missing"


# Grants that are healthy now but broke before. Keys: (app, path, group, person).
EPISODES: dict[tuple[str, str, str, str], list[Episode]] = {
    ("workspace", "auto", "people-ops", "u-picard"): [
        Episode(12.3, 190, "push", "Group Push mapping in ERROR; Push Now replayed it", "systemic"),
    ],
    ("workspace", "auto", "eng-platform", "u-scotty"): [
        Episode(2.4, 310, "app_state", "Member removed in Workspace by an admin; reconcile re-added",
                "out-of-band", "removed"),
    ],
    ("gcp", "group", "eng-platform", "u-torres"): [
        Episode(26.0, 45, "iam_binding", "Binding removed during a policy rewrite; restored", "config"),
        Episode(9.1, 75, "group_expansion", "Nested group detached; re-attached", "config"),
    ],
    ("workspace", "auto", "eng-platform", "u-obrien"): [
        Episode(40.5, 120, "app_state", "Account suspended by mistake; reactivated", "out-of-band",
                "suspended"),
    ],
    ("slack", "auto", "sales-emea", "u-kira"): [
        Episode(18.2, 55, "scim", "SCIM 429 rate limit during a bulk import; recovered", "systemic",
                "pending"),
    ],
}

# Approximate pass cadence per app, to estimate how many runs confirmed a stretch.
CADENCE_SECONDS = {"workspace": 300, "slack": 300, "gcp": 900}


def _key(grant: Grant) -> tuple[str, str, str, str]:
    # Grant ids are tenant:baseline:app:path:group:person; the path tells the
    # GCP group grant from the federation grant for the same person and group.
    path = grant.id.split(":")[3] if grant.id.count(":") >= 5 else "auto"
    return (grant.app, path, grant.group_name, grant.person_id)


def _state_from_period(period: GrantPeriod) -> dict[str, Any]:
    return {
        "result": period.result, "phase": period.phase, "region": period.region,
        "verification": period.verification, "expected": period.expected,
        "actual": period.actual, "hops": json.loads(period.hops or "[]"),
    }


def _structure(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "result": state["result"], "phase": state["phase"], "region": state["region"],
        "verification": state["verification"], "expected": state["expected"],
        "actual": state["actual"],
        "hops": [[h["kind"], h["status"], h.get("caused_by")] for h in state["hops"]],
    }


def _healthy(base: dict[str, Any]) -> dict[str, Any]:
    """The same chain with every failing step passing."""
    hops = []
    for hop in base["hops"]:
        failing = hop["kind"] not in NON_VERDICT_KINDS and not hop.get("gap") and hop["status"] in ("drift", "warn")
        hops.append({
            **hop,
            "status": "ok" if failing else hop["status"],
            "caused_by": None if failing else hop.get("caused_by"),
            "detail": f"{hop['name']} · matched the baseline" if failing else hop["detail"],
            "note": None if failing else hop.get("note"),
            # A generated healthy step has no recorded vendor response.
            "raw": None if failing else hop.get("raw"),
        })
    statuses = [h["status"] for h in hops if h["kind"] not in NON_VERDICT_KINDS]
    result = "unverifiable" if "unk" in statuses else "conformant"
    return {
        **base, "result": result, "phase": None, "region": None,
        "expected": base["expected"] if result != "conformant" else "as declared",
        "actual": base["actual"] if result != "conformant" else "as declared",
        "hops": hops,
    }


def _broken(healthy: dict[str, Any], episode: Episode, phase: str) -> dict[str, Any]:
    hops = []
    hit = False
    for hop in healthy["hops"]:
        if hop["kind"] == episode.hop_kind and not hit:
            hit = True
            hops.append({**hop, "status": "drift", "detail": episode.detail, "caused_by": None, "raw": None})
        else:
            hops.append(hop)
    if not hit:
        hops.append({
            "kind": episode.hop_kind, "name": episode.hop_kind.replace("_", " ").title(),
            "status": "drift", "detail": episode.detail, "evidence": "synthetic", "note": None,
            "caused_by": None,
        })
    return {
        **healthy, "result": "drifted", "phase": phase, "region": episode.region,
        "expected": "in group", "actual": episode.actual, "hops": hops,
    }


def _with_phase(state: dict[str, Any], phase: str | None) -> dict[str, Any]:
    return {**state, "phase": phase}


def _runs(app: str, start: datetime, end: datetime) -> int:
    cadence = CADENCE_SECONDS.get(app, 300)
    return max(1, int((end - start).total_seconds() // cadence))


def seed_history(session: Session, spec: Spec, now: datetime) -> int:
    """Back-fill labelled history before each grant's first real period."""
    tenant = spec.tenant
    already = session.scalar(
        select(GrantPeriod.id).where(GrantPeriod.tenant == tenant, GrantPeriod.synthetic.is_(True)).limit(1)
    )
    if already is not None:
        return 0

    sla = timedelta(minutes=spec.sla_minutes)
    grants = list(session.scalars(select(Grant).where(Grant.tenant == tenant)))
    open_findings: dict[str, Finding] = {}
    for finding in session.scalars(select(Finding).where(Finding.status != "closed")):
        if finding.grant_id is None:
            continue  # a risk's finding: no grant history to shape
        current = open_findings.get(finding.grant_id)
        if current is None or finding.first_seen < current.first_seen:
            open_findings[finding.grant_id] = finding

    touched = 0
    for grant in grants:
        first = session.scalars(
            select(GrantPeriod)
            .where(GrantPeriod.grant_id == grant.id)
            .order_by(GrantPeriod.first_seen_at, GrantPeriod.id)
            .limit(1)
        ).first()
        if first is None:
            continue  # no real pass yet: nothing to anchor on
        real_start = first.first_seen_at
        base = _state_from_period(first)
        healthy = _healthy(base)
        key = _key(grant)
        open_finding = open_findings.get(grant.id)
        hired = now - timedelta(days=HIRED_DAYS_AGO.get(grant.person_id, 180))

        # (start, end, state) stretches, oldest first, all before real_start.
        stretches: list[tuple[datetime, datetime, dict[str, Any]]] = []
        if open_finding is not None and key in GRANT_STARTS_WITH_DRIFT:
            cursor = min(open_finding.first_seen, real_start)
        else:
            cursor = min(hired, real_start)

        def add(
            start: datetime,
            end: datetime,
            state: dict[str, Any],
            _cap: datetime = real_start,
            _out: list[tuple[datetime, datetime, dict[str, Any]]] = stretches,
        ) -> None:
            end = min(end, _cap)
            if end > start:
                _out.append((start, end, state))

        for episode in sorted(EPISODES.get(key, []), key=lambda e: -e.days_ago):
            ep_start = now - timedelta(days=episode.days_ago)
            ep_end = ep_start + timedelta(minutes=episode.minutes)
            if ep_start < cursor or ep_end > real_start:
                continue
            add(cursor, ep_start, healthy)
            add(ep_start, min(ep_end, ep_start + sla), _broken(healthy, episode, "transient"))
            if ep_end > ep_start + sla:
                add(ep_start + sla, ep_end, _broken(healthy, episode, "stuck"))
            cursor = ep_end

        if open_finding is not None and base["result"] == "drifted":
            drift_start = max(open_finding.first_seen, cursor)
            add(cursor, drift_start, healthy)
            add(drift_start, drift_start + sla, _with_phase(base, "transient"))
            add(drift_start + sla, real_start, _with_phase(base, "stuck"))
        else:
            add(cursor, real_start, base if base["result"] != "conformant" else healthy)

        # Merge neighbours with identical state.
        merged: list[tuple[datetime, datetime, dict[str, Any], str]] = []  # (start, end, state, digest)
        for start, end, state in stretches:
            digest = state_hash(_structure(state))
            if merged and merged[-1][3] == digest:
                merged[-1] = (merged[-1][0], end, merged[-1][2], digest)
            else:
                merged.append((start, end, state, digest))
        if not merged:
            continue

        first_digest = state_hash(_structure(base))
        if merged[-1][3] == first_digest:
            # The same state continues into the first real period: extend it.
            start, _end, _state, _digest = merged.pop()
            first.runs += _runs(grant.app, start, first.first_seen_at)
            first.first_seen_at = start
            first.first_run_id = "synthetic"
            first.synthetic = True
            touched += 1

        previous: dict[str, Any] | None = None
        for start, end, state, digest in merged:
            changes = _diff(_structure(previous), _structure(state)) if previous else []
            session.add(GrantPeriod(
                tenant=tenant, grant_id=grant.id, person_id=grant.person_id,
                baseline_id=grant.baseline_id, app=grant.app, state_hash=digest,
                result=state["result"], phase=state["phase"], region=state["region"],
                verification=state["verification"], expected=state["expected"],
                actual=state["actual"], hops=json.dumps(state["hops"]),
                changes=json.dumps(changes), first_seen_at=start, last_confirmed_at=end,
                first_run_id="synthetic", last_run_id="synthetic",
                runs=_runs(grant.app, start, end), ended_at=end, end_reason="changed",
                synthetic=True,
            ))
            previous = state
            touched += 1
        if previous is not None:
            first.changes = json.dumps(_diff(_structure(previous), _structure(base)))
            first.synthetic = True
    session.commit()
    return touched


# --------------------------------------------------------------------------
# Vendor outages in history (labelled synthetic incidents)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SyntheticIncident:
    app: str
    external_id: str
    title: str
    impact: str
    days_ago: float
    minutes: int
    detail: str
    # Grants whose app read failed during the incident: (app, path, group, person).
    failed_reads: tuple[tuple[str, str, str, str], ...] = ()


SYNTHETIC_INCIDENTS = (
    # Impact: Priya's Slack reads timed out for most of the incident.
    SyntheticIncident(
        "slack", "synthetic-slack-web-api-degraded", "Slack Web API: degraded performance (demo)",
        "major", 6.5, 125,
        "Synthetic incident for the development tenant: users.list and usergroups.list timed out.",
        (("slack", "auto", "sales-emea", "u-kira"),),
    ),
    # No impact: every read succeeded during this incident, so history must not change.
    SyntheticIncident(
        "gcp", "synthetic-gcp-console-latency", "Cloud Console: elevated latency (demo)",
        "minor", 3.2, 90,
        "Synthetic incident for the development tenant: console only, APIs were not affected.",
    ),
)


def _failed_read_state(state: dict[str, Any], app: str) -> dict[str, Any]:
    """The chain as the evaluator records it when the app read throws."""
    upstream = {"hr_attribute", "idp_profile", "rule", "idp_group", "push"}
    hops = [h for h in state["hops"] if h["kind"] in upstream]
    hops.append({
        "kind": "app_state", "name": f"{app} read", "status": "unk",
        "detail": f"{app} API did not respond: ReadTimeout",
        "evidence": "connector error; no statement about actual access",
        "note": "An unreachable API means not provable: never right, never not right.",
        "caused_by": None, "gap": None, "proof_limit": "read_failed",
        "raw": "ReadTimeout: timed out (demo)",
    })
    statuses = [h["status"] for h in hops if h["kind"] not in NON_VERDICT_KINDS]
    drifted = "drift" in statuses or "warn" in statuses
    return {
        **state,
        "result": "drifted" if drifted else "unverifiable",
        "phase": state["phase"] if drifted else None,
        "region": state["region"] if drifted else None,
        "verification": "unverifiable",
        "expected": "as declared", "actual": "read failed", "hops": hops,
    }


def seed_outages(session: Session, spec: Spec, now: datetime) -> int:
    """Add labelled synthetic incidents and the read failures they caused.

    Idempotent: each incident is written once (stable times), and a failed-read
    period is cut into a grant's *synthetic* history only once. Attribution
    itself is left to outages.attribute_outages, exactly as for real incidents.
    """
    import hashlib

    from ..models import VendorIncident

    tenant = spec.tenant
    touched = 0
    for spec_incident in SYNTHETIC_INCIDENTS:
        row_id = hashlib.sha256(f"{spec_incident.app}|{spec_incident.external_id}".encode()).hexdigest()[:32]
        incident = session.get(VendorIncident, row_id)
        if incident is None:
            start = now - timedelta(days=spec_incident.days_ago)
            end = start + timedelta(minutes=spec_incident.minutes)
            incident = VendorIncident(
                id=row_id, app=spec_incident.app, external_id=spec_incident.external_id,
                title=spec_incident.title, state="resolved", impact=spec_incident.impact,
                started_at=start, updated_at=end, resolved_at=end, url="",
                detail=spec_incident.detail, last_seen=now,
            )
            session.add(incident)
            touched += 1

        for key in spec_incident.failed_reads:
            grant = next((g for g in session.scalars(select(Grant).where(
                Grant.tenant == tenant, Grant.app == key[0], Grant.group_name == key[2],
                Grant.person_id == key[3],
            )) if _key(g) == key), None)
            if grant is None:
                continue
            done = session.scalar(select(GrantPeriod.id).where(
                GrantPeriod.grant_id == grant.id, GrantPeriod.synthetic.is_(True),
                GrantPeriod.actual == "read failed",
            ).limit(1))
            if done is not None:
                continue
            # The read failed a few minutes after the incident began, and came
            # back a little before the vendor marked it resolved.
            if incident.started_at is None or incident.resolved_at is None:
                continue  # still open: the read has not come back yet
            a = incident.started_at + timedelta(minutes=4)
            b = incident.resolved_at - timedelta(minutes=12)
            cover = session.scalars(select(GrantPeriod).where(
                GrantPeriod.grant_id == grant.id, GrantPeriod.synthetic.is_(True),
                GrantPeriod.first_seen_at < a,
                (GrantPeriod.ended_at.is_(None)) | (GrantPeriod.ended_at > b),
            )).first()
            if cover is None:
                continue  # only generated history is ever cut
            touched += _cut(session, tenant, grant, cover, a, b)
    session.commit()
    return touched


def _cut(session: Session, tenant: str, grant: Grant, cover: GrantPeriod,
         a: datetime, b: datetime) -> int:
    """Split ``cover`` into before / failed read [a, b) / after."""
    state = _state_from_period(cover)
    failed = _failed_read_state(state, grant.app)
    common = dict(
        tenant=tenant, grant_id=grant.id, person_id=grant.person_id,
        baseline_id=grant.baseline_id, app=grant.app, synthetic=True,
    )
    session.add(GrantPeriod(
        **common, state_hash=cover.state_hash, result=cover.result, phase=cover.phase,
        region=cover.region, verification=cover.verification, expected=cover.expected,
        actual=cover.actual, hops=cover.hops, changes=cover.changes,
        first_seen_at=cover.first_seen_at, last_confirmed_at=a, ended_at=a, end_reason="changed",
        first_run_id=cover.first_run_id, last_run_id="synthetic",
        runs=_runs(grant.app, cover.first_seen_at, a),
    ))
    session.add(GrantPeriod(
        **common, state_hash=state_hash(_structure(failed)), result=failed["result"],
        phase=failed["phase"], region=failed["region"], verification=failed["verification"],
        expected=failed["expected"], actual=failed["actual"], hops=json.dumps(failed["hops"]),
        changes=json.dumps(_diff(_structure(state), _structure(failed))),
        first_seen_at=a, last_confirmed_at=b, ended_at=b, end_reason="changed",
        first_run_id="synthetic", last_run_id="synthetic", runs=_runs(grant.app, a, b),
    ))
    cover.changes = json.dumps(_diff(_structure(failed), _structure(state)))
    if cover.ended_at is not None:
        cover.runs = _runs(grant.app, b, cover.ended_at)
    cover.first_seen_at = b
    cover.first_run_id = "synthetic"
    return 2
