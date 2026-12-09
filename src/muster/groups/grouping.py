"""Root-cause grouping and blast radius.

Findings are per grant, so one broken Group Push strands every new hire behind
it as a separate finding. A root-cause group collects the findings that share
(tenant, baseline, app, group, root hop kind), where the root hop is the
culprit's ``caused_by`` when a connector knows it, else the culprit itself.

Group actions (acknowledge, mute, assign, reopen) apply to the member findings
that exist now. A person who joins the group later arrives as an open finding:
new impact is news, so it is never silently covered by an earlier decision.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter
from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from ..api import _effective_status, get_spec
from ..changes import CAUSE_AFTER, CAUSE_BEFORE, RELATED_WINDOW, change_dict
from ..config import settings
from ..models import (
    PHASE_RANK,
    ChangeEventRow,
    Finding,
    Grant,
    GrantPeriod,
    HopState,
    Leaver,
    Risk,
    RiskStep,
    phase_of,
    product_lifecycle,
    sla_minutes_for,
    utcnow,
)
from ..spec import Spec
from ..status import incident_dict
from ..subjects import Subject
from ..textkeys import email_key

router = APIRouter(prefix="/api/v1", tags=["findings"])

log = logging.getLogger(__name__)

# Finding types (v0.55.0): one root cause per type, one row per affected item.
TYPED_LIFECYCLES = ("unexplained", "config")


ISSUES_PATTERN = "^(breaks|risks|all)$"


def issue_of(finding: Finding) -> str:
    """M2: a finding about an access is a break; one about a risk is a risk."""
    return "risk" if finding.risk_id else "break"


def issue_matches(issue: str, wanted: str) -> bool:
    return wanted == "all" or (wanted == "breaks" and issue == "break") or (wanted == "risks" and issue == "risk")


def group_key(finding: Finding) -> str:
    # Rows written before root-cause grouping have no group yet; they stand
    # alone until the next reconcile fills group_id.
    return finding.group_id or f"f-{finding.id}"


def _aggregate_status(statuses: list[str]) -> str:
    if "open" in statuses:
        return "open"
    if "acknowledged" in statuses:
        return "acknowledged"
    if "muted" in statuses:
        return "muted"
    return "accepted"


def _active_members(db: Session, product: str = "all") -> list[tuple[Finding, Subject]]:
    # M1: an issue is about access or about a risk; both subjects come back.
    from ..subjects import finding_rows

    return finding_rows(db, settings.tenant, Finding.status != "closed", lifecycles=product_lifecycle(product))


def _root_hop(db: Session, grant_ids: list[str], kind: str) -> HopState | RiskStep | None:
    from ..subjects import first_step

    return first_step(db, grant_ids, kind)


def _worded(group: dict[str, Any]) -> dict[str, Any]:
    """The issue as it is: texts are exact where they are written (no rewriting)."""
    return group


def _chunks[T](items: Iterable[T], size: int = 500) -> Iterator[list[T]]:
    buf: list[T] = []
    for item in items:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


@dataclass
class _ParsedChange:
    row: ChangeEventRow
    groups: set[str]
    people: set[str]


@dataclass
class _GroupBatchContext:
    now: datetime
    spec: Spec
    links: dict[str, list[dict[str, Any]]]
    steps_by_key: dict[tuple[str, str], HopState | RiskStep]
    target_people: dict[tuple[str, str, str], set[str]]
    changes: list[_ParsedChange]
    problem_starts: dict[str, datetime | None]
    leaver_ids: set[str]


def _group_keys(group: str) -> set[str]:
    key = email_key(group)
    if not key:
        return set()
    return {key, key.split("@", 1)[0]}


def _touches_parsed(change: _ParsedChange, group: str, email: str | None) -> bool:
    group_hit = bool(_group_keys(group) & change.groups)
    person_hit = bool(email and email_key(email) in change.people)
    if group_hit and change.people:
        return person_hit
    return group_hit or (person_hit and not change.groups)


def _compute_problem_starts(db: Session, grant_ids: set[str]) -> dict[str, datetime | None]:
    if not grant_ids:
        return {}
    periods_by_grant: dict[str, list[GrantPeriod]] = {}
    for chunk in _chunks(grant_ids, 500):
        rows = db.scalars(
            select(GrantPeriod)
            .where(GrantPeriod.grant_id.in_(chunk))
            .order_by(GrantPeriod.grant_id, GrantPeriod.first_seen_at.desc())
        ).all()
        for row in rows:
            periods_by_grant.setdefault(row.grant_id, []).append(row)

    finding_first_seen: dict[str, datetime] = {}
    for chunk in _chunks(grant_ids, 500):
        f_rows = db.execute(
            select(Finding.grant_id, func.min(Finding.first_seen))
            .where(Finding.grant_id.in_(chunk), Finding.status != "closed")
            .group_by(Finding.grant_id)
        ).all()
        for gid, first_seen in f_rows:
            if gid is not None and first_seen is not None:
                finding_first_seen[gid] = first_seen

    starts: dict[str, datetime | None] = {}
    for gid in grant_ids:
        candidates: list[datetime] = []
        periods = periods_by_grant.get(gid, [])
        active_period = next((p for p in periods if p.ended_at is None), None)
        if active_period is not None:
            earliest = active_period.first_seen_at
            for older in periods:
                if older.ended_at is None:
                    continue
                if older.result == "conformant" or older.ended_at != earliest:
                    break
                earliest = older.first_seen_at
            candidates.append(earliest)
        if gid in finding_first_seen:
            candidates.append(finding_first_seen[gid])
        starts[gid] = min(candidates) if candidates else None
    return starts


def _build_group_context(
    db: Session,
    grouped: dict[str, list[tuple[Finding, Subject]]],
) -> _GroupBatchContext:
    from ..remediation import links_by_group

    now = utcnow()
    spec = get_spec(db)
    links = links_by_group(db, set(grouped)) if grouped else {}

    grant_ids: set[str] = set()
    risk_ids: set[str] = set()
    root_kinds: set[str] = set()
    targets: set[tuple[str, str, str]] = set()
    change_grant_ids: set[str] = set()

    for members in grouped.values():
        if not members:
            continue
        sorted_members = sorted(
            members,
            key=lambda pair: (-pair[0].age_minutes, pair[1].person_name),
        )
        first, first_grant = sorted_members[0]
        root_kind = first.root_kind or first.hop_kind
        root_kinds.add(root_kind)
        typed = first_grant.lifecycle in TYPED_LIFECYCLES
        for _, subject in members:
            if isinstance(subject, Risk):
                risk_ids.add(subject.id)
            else:
                grant_ids.add(subject.id)
                if subject.result != "conformant":
                    change_grant_ids.add(subject.id)
            if not typed:
                targets.add((subject.baseline_id, subject.app, subject.group_name))

    steps_by_key: dict[tuple[str, str], HopState | RiskStep] = {}
    if grant_ids and root_kinds:
        for chunk in _chunks(grant_ids, 500):
            for hop in db.scalars(
                select(HopState)
                .where(HopState.grant_id.in_(chunk), HopState.kind.in_(root_kinds))
                .order_by(HopState.grant_id, HopState.ordinal)
            ):
                steps_by_key.setdefault((hop.grant_id, hop.kind), hop)
    if risk_ids and root_kinds:
        for chunk in _chunks(risk_ids, 500):
            for step in db.scalars(
                select(RiskStep)
                .where(RiskStep.risk_id.in_(chunk), RiskStep.kind.in_(root_kinds))
                .order_by(RiskStep.risk_id, RiskStep.ordinal)
            ):
                steps_by_key.setdefault((step.risk_id, step.kind), step)

    target_people: dict[tuple[str, str, str], set[str]] = {}
    if targets:
        for target_chunk in _chunks(targets, 200):
            rows = db.execute(
                select(Grant.baseline_id, Grant.app, Grant.group_name, Grant.person_id)
                .where(
                    Grant.tenant == settings.tenant,
                    tuple_(Grant.baseline_id, Grant.app, Grant.group_name).in_(target_chunk),
                )
                .distinct()
            ).all()
            for baseline_id, app, group_name, person_id in rows:
                target_people.setdefault((baseline_id, app, group_name), set()).add(person_id)

    parsed_changes: list[_ParsedChange] = []
    problem_starts: dict[str, datetime | None] = {}
    if change_grant_ids:
        raw_changes = db.scalars(
            select(ChangeEventRow)
            .where(
                ChangeEventRow.tenant == settings.tenant,
                ChangeEventRow.occurred_at >= now - RELATED_WINDOW,
            )
            .order_by(ChangeEventRow.occurred_at.desc())
        ).all()
        if raw_changes:
            for row in raw_changes:
                raw_groups = json.loads(row.groups or "[]")
                groups_set = {g.split("@", 1)[0] for g in raw_groups} | set(raw_groups)
                people_set = set(json.loads(row.people or "[]"))
                parsed_changes.append(_ParsedChange(row=row, groups=groups_set, people=people_set))
            problem_starts = _compute_problem_starts(db, change_grant_ids)

    leaver_ids = set(
        db.scalars(select(Leaver.person_id).where(Leaver.tenant == settings.tenant)).all()
    )

    return _GroupBatchContext(
        now=now,
        spec=spec,
        links=links,
        steps_by_key=steps_by_key,
        target_people=target_people,
        changes=parsed_changes,
        problem_starts=problem_starts,
        leaver_ids=leaver_ids,
    )


def _likely_cause_from_ctx(ctx: _GroupBatchContext, grant: Subject) -> dict[str, Any] | None:
    if isinstance(grant, Risk) or grant.result == "conformant" or not ctx.changes:
        return None
    start = ctx.problem_starts.get(grant.id)
    if start is None:
        return None
    low = start - CAUSE_BEFORE
    high = start + CAUSE_AFTER
    for parsed in ctx.changes:
        if not (low <= parsed.row.occurred_at <= high):
            continue
        if _touches_parsed(parsed, grant.group_name, grant.person_email):
            return change_dict(parsed.row, likely_cause=True)
    return None


def _resource_type_for_check(type_id: str, app: str, hop_kind: str, kind: str) -> str | None:
    """Map accurate resource_type sublines by check type_id / subject kind (#88)."""
    t = (type_id or "").lower()
    if kind == "unmanaged_account":
        return "App account"
    if not t:
        return None
    if t == "group_external_members":
        return "External member"
    if "oauth" in t or "dwd" in t:
        return "OAuth grant"
    if "license" in t:
        return "App license"
    if "drive" in t or "shared_file" in t or "public_file" in t:
        return "Shared file"
    if "sa_key" in t or "service_account_key" in t:
        return "Service account key"
    if "service_account" in t or t.startswith("gcp_sa_"):
        return "Service account"
    if "bigquery" in t:
        return "BigQuery dataset"
    if "custom_role" in t:
        return "Custom IAM role"
    if "bucket" in t or "storage" in t:
        return "Storage bucket"
    if "ssh" in t:
        return "Compute metadata"
    if "principalset" in t or "federation" in t or "workforce_pool" in t:
        return "Federation pool"
    if "iam" in t:
        return "IAM binding"
    if "api_token" in t or "api_key" in t:
        return "API token"
    if "saml" in t or "inbound_idp" in t or "identity_provider" in t:
        return "Identity provider"
    if "mapping" in t:
        return "Profile mapping"
    if "import" in t or "hr_" in t:
        return "Directory import"
    if "guest" in t:
        return "Slack guest"
    if "ou_" in t or t.endswith("_ou"):
        return "Organizational unit"
    if "admin" in t or "2sv" in t or "mfa" in t or "break_glass" in t or "waiver" in t:
        return "Admin account"
    if "app_owner" in t or "app_deactivation" in t or "direct_app_assignment" in t or "app_group" in t or "scim" in t:
        return "Connected app"
    if t.startswith("group_") or t.endswith("_group") or "baseline_group" in t:
        return "Directory group" if app == "idp" else "Workspace group" if app == "workspace" else "Group"
    if "unprovisioned" in t or "termination_lag" in t or "dormant" in t or "duplicate_people" in t or "attribute_missing" in t:
        return "Directory user"
    if "duplicate_app" in t or "email_mismatch" in t or "placeholder_email" in t:
        return "App account"
    return None


def resource_link_for(
    spec: Spec,
    *,
    app: str,
    baseline_id: str,
    group_name: str,
    hop_kind: str = "",
    hop_name: str = "",
    kind: str = "",
    type_id: str = "",
    fallback_resource: str = "",
    person_email: str = "",
) -> tuple[str, str | None, str]:
    """Return (resource_label, exact_object_deeplink_or_None, resource_type) for an evaluated row."""
    scope: str | None = None
    pool: str | None = None
    binding: str | None = None
    role: str | None = None
    expected_ou: str | None = None
    path: str = "auto"
    for b in spec.baselines:
        if baseline_id and b.id != baseline_id:
            continue
        for t in b.grants:
            if t.app == app and (not group_name or t.group == group_name):
                scope = t.scope or scope
                pool = t.pool or pool
                binding = t.binding or binding
                role = t.role or role
                expected_ou = t.expected_ou or expected_ou
                path = t.path or path
                break

    base_res = fallback_resource or group_name
    if base_res == "account" and person_email:
        base_res = person_email
    label = base_res or scope or ""

    typed_res = _resource_type_for_check(type_id, app, hop_kind, kind)
    if typed_res:
        res_type = typed_res
    elif hop_kind == "iam_binding" or (app == "gcp" and binding):
        res_type = "IAM binding"
    elif hop_kind in ("federation", "federation_config") or (app == "gcp" and path == "federation"):
        res_type = "Federation pool"
    elif hop_kind == "push":
        res_type = "Group push"
    elif hop_kind == "rule":
        res_type = "Group rule"
    elif hop_kind == "idp_profile":
        res_type = "User profile"
    elif hop_kind == "idp_group" or app == "idp":
        res_type = "Directory group"
    elif app == "workspace":
        res_type = "Organizational unit" if expected_ou else "Workspace group"
    elif app == "slack":
        res_type = "User group" if group_name and group_name != "account" else "Workspace account"
    elif app == "github":
        res_type = "Organization role" if role and not group_name else "GitHub team"
    elif role:
        res_type = "Role assignment"
    elif group_name and group_name != "account":
        res_type = "Group membership"
    else:
        res_type = "Configuration"

    if app == "gcp":
        if hop_kind in ("federation", "federation_config") and pool:
            return label, f"https://console.cloud.google.com/iam-admin/workforce-identity-pools/pool/{quote(pool)}", res_type
        if scope and scope.startswith("projects/"):
            proj = scope.split("/", 1)[1].strip()
            if proj:
                q_param = f"&q={quote(group_name)}" if group_name else ""
                return label, f"https://console.cloud.google.com/iam-admin/iam?project={quote(proj)}{q_param}", res_type
        return label, None, res_type

    # Only generate /ac/groups/<group> links for actual Workspace groups (never for user emails, OAuth grants, licenses, etc. #88).
    if app == "workspace" and res_type == "Workspace group" and group_name and group_name != "account":
        if not (person_email and email_key(group_name) == email_key(person_email)):
            return label, f"https://admin.google.com/ac/groups/{quote(group_name)}", res_type

    return label, None, res_type


def _group_dict(
    db: Session,
    gid: str,
    members: list[tuple[Finding, Subject]],
    incidents: dict[str, Any],
    *,
    ctx: _GroupBatchContext | None = None,
) -> dict[str, Any]:
    if ctx is None:
        ctx = _build_group_context(db, {gid: members})
    now = ctx.now
    members = sorted(
        members,
        key=lambda pair: (-pair[0].age_minutes, pair[1].person_name),
    )
    first, first_grant = members[0]
    root_kind = first.root_kind or first.hop_kind
    grant_ids = [g.id for _, g in members]
    sorted_ids = sorted(grant_ids)
    root = next(
        (
            ctx.steps_by_key[(sid, root_kind)]
            for sid in sorted_ids
            if (sid, root_kind) in ctx.steps_by_key and ctx.steps_by_key[(sid, root_kind)].status != "ok"
        ),
        None,
    ) or next((ctx.steps_by_key[(sid, root_kind)] for sid in sorted_ids if (sid, root_kind) in ctx.steps_by_key), None)
    root_note = root.note if root else None
    if not root_note and len(grant_ids) > 1:
        for gid_item in grant_ids:
            hop = ctx.steps_by_key.get((gid_item, root_kind))
            if hop and hop.note:
                root_note = hop.note
                break
    impacted = sorted({(f.hop_kind, f.hop_name) for f, _ in members if f.hop_kind != root_kind})

    # People, not grants: one person can hold two grants for the same group
    # (GCP group path and federation path).
    typed = first_grant.lifecycle in TYPED_LIFECYCLES
    displayed_app = "idp" if root_kind in {"push", "rule", "idp_group", "idp_profile"} else first_grant.app
    if typed:
        expected = len(members)
    else:
        targets = {(g.baseline_id, g.app, g.group_name) for _, g in members}
        people_in_targets: set[str] = set()
        for target in targets:
            people_in_targets |= ctx.target_people.get(target, set())
        expected = len(people_in_targets) or len(members)

    statuses = [_effective_status(f, now) for f, _ in members]
    assignees = sorted({f.assignee for f, _ in members if f.assignee})
    kind = Counter(f.kind for f, _ in members).most_common(1)[0][0]
    type_counts = Counter(f.type_id for f, _ in members if f.type_id)
    type_id = type_counts.most_common(1)[0][0] if type_counts else None
    incident = incidents.get(first_grant.app)
    # Per-member effective SLA (tool/step floor + user lifecycle SLA).
    member_rows: list[dict[str, Any]] = []
    overdue_values: list[int] = []
    seen_obs: set[tuple[str, str, str]] = set()
    observed_steps: list[dict[str, Any]] = []
    for (f, g), status in zip(members, statuses, strict=True):
        is_scope_item = str(g.person_id or "").startswith(("config:", "connector:"))
        raw_lc = g.lifecycle
        if is_scope_item:
            m_lc = "config"
        elif raw_lc in ("config", "unexplained", "unmanaged", "connector"):
            m_lc = "leaver" if g.person_id in ctx.leaver_ids else "active"
        elif raw_lc == "mover":
            m_lc = "active"
        else:
            m_lc = raw_lc
        m_sla = (
            sla_minutes_for(
                m_lc,
                ctx.spec,
                app=g.app,
                step=root_kind,
                type_id=str(f.type_id or ""),
            )
            if phase_of(g) != "no_sla"
            else None
        )
        m_pending = bool(m_sla is not None and f.age_minutes < m_sla)
        m_overdue = max(0, f.age_minutes - m_sla) if m_sla is not None else f.age_minutes
        if not m_pending:
            overdue_values.append(m_overdue)
        # #88: Keep short entity identifier in resource, and plain-English observation in detail.
        if is_scope_item:
            raw_res = g.person_name or g.group_name or f.hop_name
            row_detail = g.actual or None
            if f.type_id == "mapping_group_expression" and row_detail and row_detail.startswith("properties:"):
                row_detail = f"Profile mapping expression uses {row_detail}"
        elif typed:
            raw_res = g.group_name if (g.group_name and g.group_name != "account") else (g.person_email or g.person_name or g.actual)
            row_detail = g.actual or None
        else:
            raw_res = (
                g.person_email or g.person_name
                if (g.group_name == "account" and (g.person_email or g.person_name))
                else (g.group_name or f.hop_name)
            )
            row_detail = (
                f"{g.app} · {g.group_name}"
                if g.app != displayed_app and g.group_name and g.group_name != "account"
                else (g.group_name if g.group_name and g.group_name != "account" else None)
            )
        res_label, res_url, res_type = resource_link_for(
            ctx.spec,
            app=g.app,
            baseline_id=g.baseline_id or "",
            group_name=g.group_name or "",
            hop_kind=f.hop_kind,
            hop_name=f.hop_name,
            kind=f.kind,
            type_id=str(f.type_id or ""),
            fallback_resource=raw_res,
            person_email=g.person_email or "",
        )
        m_hop = ctx.steps_by_key.get((g.id, root_kind)) or ctx.steps_by_key.get((g.id, f.hop_kind))
        if not is_scope_item and not typed and m_hop is not None and m_hop.detail:
            import re as _re

            from ..connectors.plugin import idp_label as _idp_label

            row_detail = _re.sub(r"\bidp\b", _idp_label(), m_hop.detail)
        obs_key = (g.baseline_id or "", g.group_name or "", m_hop.detail if m_hop and m_hop.detail else "")
        if m_hop is not None and obs_key not in seen_obs:
            seen_obs.add(obs_key)
            observed_steps.append({
                "resource": res_label,
                "resource_url": res_url,
                "resource_type": res_type,
                "baseline_id": "" if g.baseline_id == "no-baseline" else (g.baseline_id or ""),
                "step_name": m_hop.name,
                "detail": row_detail if is_scope_item and row_detail else m_hop.detail,
                "evidence": m_hop.evidence,
                "note": m_hop.note,
                "raw": getattr(m_hop, "raw", None),
            })
        member_rows.append({
            "finding_id": f.id,
            "grant_id": f.grant_id,
            "risk_id": f.risk_id,
            "person": {"id": g.person_id, "name": g.person_name, "email": g.person_email},
            "lifecycle": m_lc,
            "baseline_id": "" if g.baseline_id == "no-baseline" else g.baseline_id,
            "group": g.group_name,
            "resource": res_label,
            "resource_url": res_url,
            "resource_type": res_type,
            "detail": row_detail,
            "hop": {"kind": f.hop_kind, "name": f.hop_name},
            "kind": f.kind,
            "status": "pending" if m_pending else status,
            "age_minutes": f.age_minutes,
            "sla_minutes": m_sla,
            "overdue_minutes": 0 if m_pending else m_overdue,
            "pending": m_pending,
            "sla_met": m_pending if m_sla is not None else None,
            "assignee": f.assignee,
            "note": f.note,
            "muted_until": f.muted_until,
        })

    # The worst phase among the people it affects, and effective floor/SLA.
    phase = min((phase_of(g) for _, g in members), key=lambda p: PHASE_RANK[p])
    sla = (
        sla_minutes_for(
            "active" if first_grant.lifecycle == "mover" else first_grant.lifecycle,
            ctx.spec,
            app=first_grant.app,
            step=root_kind,
            type_id=str(type_id or ""),
        )
        if phase != "no_sla"
        else None
    )
    distinct_groups = sorted({g.group_name for _, g in members if g.group_name})
    all_no_baseline = all(g.baseline_id == "no-baseline" for _, g in members)
    top_baseline_id = "no-baseline" if all_no_baseline else ""
    top_group = distinct_groups[0] if len(distinct_groups) == 1 else ""
    issue_kind = issue_of(first)
    scenario = "leaver" if first_grant.lifecycle == "leaver" else "active"
    if issue_kind == "break":
        lifecycles = [scenario]
    else:
        lifecycles = sorted({m["lifecycle"] for m in member_rows if m["lifecycle"] in ("active", "leaver")})

    # M3 + #89: one consistent title across /ui/tests, breadcrumb, and Test Detail <h1>.
    from ..finding_types import get as finding_type
    from ..test_ids import format_test_id, test_number_for_access, test_number_for_type
    from ..titles import issue_title

    ftype = finding_type(type_id) if type_id else None
    t_num = (
        test_number_for_type(str(type_id or kind), custom_code=ftype.test_id if ftype else None)
        if issue_kind == "risk"
        else test_number_for_access(
            displayed_app,
            root_kind,
            no_baseline=all_no_baseline,
            kind=kind,
            scenario=scenario,
        )
    )
    disp_id = format_test_id(t_num)
    title, line = issue_title(
        issue=issue_kind, kind=kind, root_kind=root_kind,
        root_name=root.name if root else first.hop_name, app=displayed_app, group=top_group,
        short=ftype.title if ftype and ftype.kind == "type" else None,
        members=[(g.person_id, g.person_name, g.actual if typed else None) for _, g in members],
        impacted=[n for k, n in impacted] if impacted else None,
        baseline_id=top_baseline_id,
        description=ftype.description if ftype else None,
        scenario=scenario,
    )
    if issue_kind == "break":
        grace_policy_key: str | None = (
            "leaver"
            if scenario == "leaver"
            else (displayed_app.lower() if displayed_app and displayed_app not in ("idp", "core") else "active")
        )
        grace_minutes: int | None = sla_minutes_for(
            scenario,
            ctx.spec,
            app=displayed_app,
            step=root_kind,
            type_id=str(type_id or ""),
        )
    else:
        grace_policy_key = None
        grace_minutes = 0

    likely_causes: list[dict[str, Any]] = []
    seen_lc_ids: set[str] = set()
    for _, g in members:
        lc = _likely_cause_from_ctx(ctx, g)
        if lc is not None:
            lc_key = str(lc.get("id") or lc.get("occurred_at") or lc.get("summary") or "")
            if lc_key not in seen_lc_ids:
                seen_lc_ids.add(lc_key)
                likely_causes.append(lc)

    return _worded({
        "id": gid,
        "test_number": t_num,
        "display_id": disp_id,
        "title": title,
        "line": line,
        "root": {
            "kind": root_kind,
            "name": root.name if root else first.hop_name,
            "status": root.status if root else None,
            "detail": root.detail if root else None,
            "evidence": root.evidence if root else None,
            "note": root_note,
            "raw": getattr(root, "raw", None) if root else None,
            "upstream": bool(impacted),
        },
        "observed_steps": observed_steps,
        "impacted": [{"kind": k, "name": n} for k, n in impacted],
        "app": displayed_app,
        "group": top_group,
        "baseline_id": top_baseline_id,
        "lifecycles": lifecycles,
        "chain": first_grant.chain,
        "kind": kind,
        "issue": issue_kind,
        "lifecycle": scenario if issue_kind == "break" else (lifecycles[0] if len(lifecycles) == 1 else "all"),
        "phase": phase,
        "sla_minutes": sla,
        "grace_policy_key": grace_policy_key,
        "grace_minutes": grace_minutes,
        "overdue_minutes": max(overdue_values) if overdue_values else 0,
        "type_id": type_id,
        "status": _aggregate_status(statuses),
        "by_status": dict(Counter(statuses)),
        "assignees": assignees,
        "blast_radius": {"affected": len(members), "expected": expected},
        "oldest_age_minutes": max(f.age_minutes for f, _ in members),
        "first_seen": min(f.first_seen for f, _ in members),
        "last_seen": max(f.last_seen for f, _ in members),
        "vendor_incident": incident_dict(incident),
        "likely_cause": likely_causes[0] if likely_causes else None,
        "likely_causes": likely_causes,
        "links": ctx.links.get(gid, []),
        "members": member_rows,
    })


def _grouped(db: Session, product: str = "all") -> dict[str, list[tuple[Finding, Subject]]]:
    groups: dict[str, list[tuple[Finding, Subject]]] = {}
    for finding, grant in _active_members(db, product):
        groups.setdefault(group_key(finding), []).append((finding, grant))
    return groups


def _links(db: Session, gid: str) -> list[dict[str, Any]]:
    from ..remediation import links_by_group

    return links_by_group(db, {gid}).get(gid, [])
