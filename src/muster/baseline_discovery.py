"""Read-only baseline discovery from live DirectoryAccount memberships (#35)."""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from .api import get_spec
from .models import DirectoryAccount
from .spec import evaluate_when
from .textkeys import email_key

_EXCLUDED_ATTRS = frozenset({
    "status",
    "status changed",
    "created",
    "last sign-in",
    "aliases",
    "email",
    "id",
    "name",
    "external_id",
    "source",
    "app",
    "last_seen",
})

_CEL_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CEL_KEYWORDS = frozenset({
    "true", "false", "null", "in", "as", "break", "const", "continue", "else",
    "for", "function", "if", "import", "let", "loop", "package", "namespace",
    "return", "var", "void", "while",
})


@dataclass(frozen=True)
class _PersonInfo:
    email: str
    name: str
    attrs: dict[str, str]


def _parse_attrs(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    pairs: list[tuple[str, Any]] = []
    if isinstance(parsed, dict):
        pairs = [(str(k), v) for k, v in parsed.items()]
    elif isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                pairs.append((str(item[0]), item[1]))
    out: dict[str, str] = {}
    for key, val in pairs:
        k = key.strip()
        kl = k.lower()
        if not k or kl in _EXCLUDED_ATTRS or kl.startswith("admin"):
            continue
        if not _CEL_IDENT.match(k) or k in _CEL_KEYWORDS:
            continue
        if val is None or isinstance(val, (dict, list, tuple, set)):
            continue
        text = str(val).strip()
        if not text:
            continue
        out[k] = text
    return out


def _parse_groups(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(g).strip() for g in parsed if str(g).strip()]


def _slugify(parts: list[str], used: set[str]) -> str:
    raw = "-".join(parts).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-") or "cohort"
    base = f"discovered-{slug}"[:76].rstrip("-")
    candidate = base
    idx = 2
    while candidate in used:
        suffix = f"-{idx}"
        candidate = f"{base[: 80 - len(suffix)]}{suffix}"
        idx += 1
    used.add(candidate)
    return candidate


def discover_baselines_report(
    session: Session,
    tenant: str,
    min_confidence: float = 0.7,
    min_cohort_size: int = 2,
) -> dict[str, Any]:
    """Analyze active DirectoryAccount rows and return candidate baselines + summary."""
    idp_rows = session.scalars(
        select(DirectoryAccount).where(
            DirectoryAccount.tenant == tenant,
            DirectoryAccount.app == "idp",
            DirectoryAccount.status == "active",
        )
    ).all()

    people_by_email: dict[str, _PersonInfo] = {}
    for row in idp_rows:
        em = email_key(row.email)
        if not em:
            continue
        people_by_email[em] = _PersonInfo(
            email=em,
            name=(row.name or em).strip(),
            attrs=_parse_attrs(row.attributes),
        )

    app_rows = session.scalars(
        select(DirectoryAccount).where(
            DirectoryAccount.tenant == tenant,
            DirectoryAccount.app != "idp",
            DirectoryAccount.status == "active",
        )
    ).all()

    holders_by_target: dict[tuple[str, str], dict[str, dict[str, str]]] = defaultdict(dict)
    for row in app_rows:
        em = email_key(row.email)
        if not em:
            continue
        person = people_by_email.get(em)
        user_ref = {"email": em, "name": person.name if person else (row.name or em).strip()}
        for group in _parse_groups(row.groups):
            holders_by_target[(row.app, group)][em] = user_ref

    if not people_by_email or not holders_by_target:
        return {
            "candidates": [],
            "summary": {
                "active_people": len(people_by_email),
                "total_candidates": 0,
                "uncovered_candidates": 0,
            },
        }

    # Build 1-attribute cohorts.
    single_cohorts: dict[tuple[str, str], set[str]] = defaultdict(set)
    for em, info in people_by_email.items():
        for attr, val in info.attrs.items():
            single_cohorts[(attr, val)].add(em)

    eligible_singles = {
        k: emails for k, emails in single_cohorts.items() if len(emails) >= min_cohort_size
    }

    # Evaluate 1-attribute rules first.
    single_hits: dict[tuple[tuple[str, str], tuple[str, str]], float] = {}
    cohort_specs: list[tuple[str, list[str], set[str], tuple[tuple[str, str], ...]]] = []
    for (attr, val), emails in sorted(eligible_singles.items()):
        when = f"{attr} == {json.dumps(val)}"
        cohort_specs.append((when, [attr, val], emails, ((attr, val),)))

    # Build 2-attribute cohorts (only when strictly narrower than both 1-attribute parents).
    single_keys = sorted(eligible_singles.keys())
    for i, k1 in enumerate(single_keys):
        for k2 in single_keys[i + 1 :]:
            if k1[0] >= k2[0]:
                continue
            inter = eligible_singles[k1] & eligible_singles[k2]
            if len(inter) < min_cohort_size:
                continue
            if len(inter) >= min(len(eligible_singles[k1]), len(eligible_singles[k2])):
                continue
            when = f"{k1[0]} == {json.dumps(k1[1])} && {k2[0]} == {json.dumps(k2[1])}"
            cohort_specs.append((when, [k1[0], k1[1], k2[0], k2[1]], inter, (k1, k2)))

    # First pass: record 1-attribute confidences per target for pruning redundant 2-attr rules.
    grants_by_when: dict[str, dict[str, Any]] = {}
    for when, slug_parts, cohort_emails, key_tuple in cohort_specs:
        cohort_size = len(cohort_emails)
        is_single = len(key_tuple) == 1
        for (app, group), holders in sorted(holders_by_target.items()):
            matched_emails = cohort_emails & holders.keys()
            if not matched_emails:
                continue
            confidence = round(len(matched_emails) / cohort_size, 4)
            if confidence < min_confidence:
                continue
            if is_single:
                single_hits[(key_tuple[0], (app, group))] = confidence
            else:
                p1_conf = single_hits.get((key_tuple[0], (app, group)), 0.0)
                p2_conf = single_hits.get((key_tuple[1], (app, group)), 0.0)
                if max(p1_conf, p2_conf) >= confidence:
                    continue

            missing_users = [
                {"email": people_by_email[em].email, "name": people_by_email[em].name}
                for em in sorted(cohort_emails - holders.keys())
            ]
            outlier_users = [
                holders[em]
                for em in sorted(holders.keys() - cohort_emails)
            ]
            bucket = grants_by_when.setdefault(
                when,
                {
                    "when": when,
                    "slug_parts": slug_parts,
                    "cohort_size": cohort_size,
                    "cohort_emails": cohort_emails,
                    "grants": [],
                },
            )
            bucket["grants"].append({
                "app": app,
                "group": group,
                "role": "member",
                "confidence": confidence,
                "matched_count": len(matched_emails),
                "cohort_size": cohort_size,
                "missing_users": missing_users,
                "outlier_users": outlier_users,
            })

    # Check existing spec coverage.
    existing_spec = get_spec(session)
    existing_by_cohort: list[tuple[str, set[str], set[tuple[str, str]]]] = []
    for b in existing_spec.baselines:
        matched_set: set[str] = set()
        for em, info in people_by_email.items():
            try:
                if evaluate_when(b.when, dict(info.attrs)):
                    matched_set.add(em)
            except Exception as exc:
                logging.getLogger(__name__).debug("evaluate_when failed for %s: %s", b.id, exc)
                continue
        targets = {(g.app, g.group) for g in b.grants}
        existing_by_cohort.append((b.when.strip(), matched_set, targets))

    used_ids: set[str] = {b.id for b in existing_spec.baselines}
    candidates: list[dict[str, Any]] = []
    for entry in grants_by_when.values():
        grants = sorted(entry["grants"], key=lambda g: (-g["confidence"], g["app"], g["group"]))
        when = entry["when"]
        cohort_emails = entry["cohort_emails"]
        target_pairs = {(g["app"], g["group"]) for g in grants}
        already_covered = any(
            (ex_when == when or (ex_emails == cohort_emails and bool(cohort_emails)))
            and target_pairs.issubset(ex_targets)
            for ex_when, ex_emails, ex_targets in existing_by_cohort
        )
        bid = _slugify(entry["slug_parts"], used_ids)
        avg_conf = round(sum(g["confidence"] for g in grants) / len(grants), 4)
        yaml_snippet = yaml.safe_dump(
            [
                {
                    "id": bid,
                    "when": when,
                    "grant": [{"app": g["app"], "group": g["group"]} for g in grants],
                }
            ],
            sort_keys=False,
        ).strip()
        candidates.append({
            "id": bid,
            "when": when,
            "cohort_size": entry["cohort_size"],
            "confidence": avg_conf,
            "already_covered": already_covered,
            "grants": grants,
            "yaml_snippet": yaml_snippet,
        })

    candidates.sort(key=lambda c: (c["already_covered"], -c["cohort_size"], -c["confidence"], c["when"]))
    uncovered = sum(1 for c in candidates if not c["already_covered"])
    return {
        "candidates": candidates,
        "summary": {
            "active_people": len(people_by_email),
            "total_candidates": len(candidates),
            "uncovered_candidates": uncovered,
        },
    }


def discover_baselines(
    session: Session,
    tenant: str,
    min_confidence: float = 0.7,
    min_cohort_size: int = 2,
) -> list[dict[str, Any]]:
    """Return discovered candidate baselines for ``tenant``."""
    return list(
        discover_baselines_report(
            session, tenant, min_confidence=min_confidence, min_cohort_size=min_cohort_size
        )["candidates"]
    )
