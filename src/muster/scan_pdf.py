"""Concept F — Asymmetric Cobalt Editorial PDF Dossier for `muster scan`.

Renders an A4-paginated, zero-overflow, print-ready dossier embedded inside the
self-contained `muster scan` HTML report (hidden on `@media screen`, active on
`@media print`) and also exposed via :func:`render_print_html_report`.

Design guarantees:
- 100% dynamic data derivation from the scan snapshot (zero hardcoded tenant data).
- Complete coverage of all evaluated tests (failing, pending/in-flight, and passing)
  paginated across explicit `210mm x 297mm` `.pdf-sheet` A4 pages.
- Strict generic test descriptors everywhere (no user emails or group names inside
  titles, summaries, or Cobalt chain trace hops; entity evidence stays in Affected).
- Zero truncated identifiers (no `...` / `…` string slicing or `text-overflow: ellipsis`).
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .test_ids import format_test_id

_BRAND_WHITE_SVG = (
    '<svg viewBox="0 0 28 28" width="20" height="20" aria-hidden="true">'
    '<rect width="28" height="28" rx="6" fill="#4f46e5"/>'
    '<path d="M6.5 20.5V8l7.5 6.5L21.5 8v12.5" fill="none" stroke="#fff" '
    'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>'
    "</svg>"
)

_CANONICAL_APP_ORDER: tuple[str, ...] = (
    "idp",
    "workspace",
    "gcp",
    "slack",
    "github",
    "aws",
    "entra",
    "workday",
    "core",
)

# Conservative vertical budget (in points) for interior A4 sheets (297mm = 842pt,
# minus 20mm padding, header, footer, and font-metric safety buffer).
_INTERIOR_BUDGET_PT = 635.0
_CORE_CTA_HEIGHT_PT = 175.0


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _tidy_prose(text: str) -> str:
    """Apply typographic non-breaking spaces/hyphens and trailing orphan guard."""
    s = str(text or "").strip()
    if not s:
        return ""
    for old, new in (
        ("Google Cloud", "Google\u00a0Cloud"),
        ("Google Workspace", "Google\u00a0Workspace"),
        ("Muster Core", "Muster\u00a0Core"),
        ("in flight", "in\u00a0flight"),
        ("active again", "active\u00a0again"),
        ("still active", "still\u00a0active"),
        ("30-day", "30\u2011day"),
        ("2-step", "2\u2011step"),
        ("split-brain", "split\u2011brain"),
    ):
        s = s.replace(old, new)
    # Prevent single short trailing word orphan at end of string
    s = re.sub(r" (\S{1,11})$", "\u00a0\\1", s)
    return s


def _wbr_ident(text: str) -> str:
    """Allow safe line breaks after `/` (never splitting `/*`), `@`, and `->`."""
    s = _tidy_prose(text)
    return (
        re.sub(r"/(?!\*)", "/<wbr>", _esc(s))
        .replace("@", "@<wbr>")
        .replace("-&gt;", "-&gt;<wbr>")
    )


def _short_app(app: str, label: str = "", idp_name: str = "Identity Provider") -> str:
    known = {
        "idp": idp_name,
        "gcp": "Google\u00a0Cloud",
        "workspace": "Google\u00a0Workspace",
        "slack": "Slack",
        "github": "GitHub",
        "aws": "AWS",
        "entra": "Microsoft\u00a0Entra",
        "workday": "Workday",
        "core": "Core",
    }
    raw = known.get(app, label or app or "Tool")
    return _tidy_prose(raw)


def _tool_inline(
    app: str,
    label: str,
    idp_name: str,
    tool_svg_fn: Callable[[str, str], str],
) -> str:
    disp = _short_app(app, label, idp_name)
    return f'<span class="tmark"><span class="tic">{tool_svg_fn(app, disp)}</span><span>{_esc(disp)}</span></span>'


def _fmt_dur_nbsp(mins: int | None) -> str:
    if not mins or mins <= 0:
        return ""
    if mins < 60:
        return f"{mins}\u00a0min"
    h, r = divmod(mins, 60)
    if h >= 48:
        d, rem_h = divmod(h, 24)
        return f"{d}d\u00a0{rem_h}h" if rem_h else f"{d}d"
    return f"{h}h\u00a0{r}m" if r else f"{h}h"


def _fmt_observed_utc(iso_str: str) -> str:
    s = str(iso_str or "").strip()
    if len(s) >= 16 and "T" in s:
        return f"{s[:10]}\u00a0{s[11:16]}\u00a0UTC"
    return s or "—"


def _short_spec_label(spec_source: str) -> str:
    raw = str(spec_source or "").strip()
    if not raw:
        return "zero-yaml"
    if raw in ("demo (bundled)", "zero-yaml"):
        return raw
    try:
        return Path(raw).name or raw
    except Exception:
        return raw


def _clean_fix(steps: list[str]) -> str:
    filtered = [
        str(s).strip()
        for s in steps
        if str(s).strip() and not str(s).strip().lower().startswith("select retest now")
    ]
    if not filtered:
        return _tidy_prose("Correct configuration in the target system.")
    return _tidy_prose(" ".join(filtered[:2]))


def _cobalt_chain_html(hops: list[tuple[str, str]], tag: str = "CHAIN") -> str:
    """Render the Cobalt-restyled single-line hop chain trace."""
    arr_solid = (
        '<svg class="fc-arr" viewBox="0 0 15 8" width="12" height="6.5" aria-hidden="true">'
        '<line x1="0" y1="4" x2="10.2" y2="4" stroke="#6366f1" stroke-width="1.2"/>'
        '<polygon points="9.6,1.4 14.5,4 9.6,6.6" fill="#312e81"/></svg>'
    )
    arr_dash = (
        '<svg class="fc-arr" viewBox="0 0 15 8" width="12" height="6.5" aria-hidden="true">'
        '<line x1="0" y1="4" x2="10.2" y2="4" stroke="#94a3b8" stroke-width="1.1" stroke-dasharray="2,1.5"/>'
        '<polygon points="9.6,1.4 14.5,4 9.6,6.6" fill="#94a3b8"/></svg>'
    )
    glyphs = {"ok": "✓", "fail": "✕", "wait": "◷", "skip": "⊘"}
    parts = [f'<span class="fc-tag">{_esc(tag)}</span>']
    for idx, (label, st) in enumerate(hops):
        if idx > 0:
            parts.append(arr_dash if st == "skip" else arr_solid)
        g = glyphs.get(st, "✓")
        parts.append(
            f'<span class="fc-n {st}"><span class="fc-g {st}">{g}</span><span>{_esc(label)}</span></span>'
        )
    return f'<div class="fc-bar">{"".join(parts)}</div>'


def _chain_hops_for_test(t: dict[str, Any], idp_name: str) -> list[tuple[str, str]] | None:
    """Build deterministic, 100% generic structural hop traces for multi-hop tests."""
    category = str(t.get("category") or "")
    type_id = str(t.get("type_id") or "")
    status = str(t.get("status") or "failing")
    st_end = "wait" if status == "pending" else "fail"

    if type_id in ("import_safeguard_stop", "import_failed", "import_stale"):
        return [
            ("HR Directory", "ok"),
            (f"{idp_name} HR Import", "fail"),
            ("Lifecycle & Group Rules", "skip"),
        ]

    if category != "access":
        return None

    app = str(t.get("app") or "")
    root_kind = str(t.get("root_kind") or "").strip().lower()
    no_baseline = bool(t.get("no_baseline"))
    lifecycles = set(t.get("lifecycles") or [])
    if t.get("lifecycle"):
        lifecycles.add(str(t["lifecycle"]))

    target_short = {
        "gcp": "GCP",
        "workspace": "Workspace",
        "slack": "Slack",
        "github": "GitHub",
        "aws": "AWS",
        "idp": idp_name,
    }.get(app, str(t.get("app_label") or app or "Target"))

    if app == "gcp" and root_kind == "iam_binding":
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Group", "ok"),
            ("Google Group Push", "ok"),
            ("GCP IAM Binding" + (" (In SLA)" if st_end == "wait" else ""), st_end),
        ]
    if app == "gcp" and root_kind in ("group_expansion", "push"):
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Group", "ok"),
            ("Google Group Push" + (" (In SLA)" if st_end == "wait" else ""), st_end),
            ("GCP IAM Binding", "skip"),
        ]
    if root_kind == "push":
        dest = "Workspace Group" if app in ("idp", "workspace") else f"{target_short} Group"
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Group", "ok"),
            (f"{idp_name} Group Push" + (" (In SLA)" if st_end == "wait" else ""), st_end),
            (dest, "skip"),
        ]
    if root_kind == "app_state":
        return [
            (f"{idp_name} Baseline Rule", "ok"),
            (f"{idp_name} Group Push", "ok"),
            (f"{target_short} Group Drift" + (" (In SLA)" if st_end == "wait" else ""), st_end),
        ]
    if root_kind == "scim":
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Group", "ok"),
            (f"{target_short} SCIM" + (" (In SLA)" if st_end == "wait" else ""), st_end),
        ]
    if root_kind in ("retained_access", "stale_access") or no_baseline or ("leaver" in lifecycles and root_kind == "app_presence"):
        seat_lbl = f"{target_short} Seat" + (" (In SLA)" if st_end == "wait" else "")
        return [
            ("HR Exit Recorded", "ok"),
            (f"{idp_name} Deactivated", "ok"),
            (seat_lbl, st_end),
        ]
    if root_kind in ("rule", "idp_group", "idp_profile"):
        return [
            ("HR Directory", "ok"),
            (f"{idp_name} Group Rule" + (" (In SLA)" if st_end == "wait" else ""), st_end),
            (f"{target_short} Access", "skip"),
        ]
    if root_kind == "usergroup":
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Group", "ok"),
            (f"{target_short} Usergroup" + (" (In SLA)" if st_end == "wait" else ""), st_end),
        ]
    if root_kind in ("federation", "federation_config"):
        return [
            (f"{idp_name} Profile", "ok"),
            (f"{idp_name} Federation", st_end),
            (f"{target_short} Role", "skip"),
        ]
    return [
        (f"{idp_name} Profile", "ok"),
        (f"{idp_name} Group", "ok"),
        (f"{target_short} Access" + (" (In SLA)" if st_end == "wait" else ""), st_end),
    ]


def _member_line_html(m: dict[str, Any]) -> tuple[str, int]:
    """Render one untruncated member evidence line and return (html, plain_char_len)."""
    pname = str(m.get("person_name") or "").strip()
    pemail = str(m.get("person_email") or "").strip()
    res = str(m.get("resource") or "").strip()
    det = str(m.get("detail") or "").strip()

    for pref in (
        f"{res} · ",
        f"{res}: ",
        f"slack account {res} · ",
        f"slack accounts {res} · ",
    ):
        if res and det.lower().startswith(pref.lower()):
            det = det[len(pref) :].strip()

    if pemail and pname and pname.lower() != pemail.lower() and "@" in pemail:
        if res:
            who_html = f"<strong>{_esc(pname)}</strong> <span class='mono'>({_wbr_ident(res)})</span>"
            who_len = len(pname) + len(res) + 3
        else:
            who_html = f"<strong>{_esc(pname)}</strong> <span class='mono'>({_wbr_ident(pemail)})</span>"
            who_len = len(pname) + len(pemail) + 3
    else:
        ident = res or pname or pemail or "Configuration"
        who_html = f"<strong class='mono'>{_wbr_ident(ident)}</strong>"
        who_len = len(ident)

    if det:
        line_html = f'<div class="aline">{who_html} — <span class="dim">{_wbr_ident(det)}</span></div>'
        return line_html, who_len + len(det) + 3
    return f'<div class="aline">{who_html}</div>', who_len


def _estimate_item_height_pt(
    t: dict[str, Any],
    member_char_lens: list[int],
    fix_text: str,
    has_chain: bool,
) -> float:
    """Conservative height estimate (pt) for a single `.f-item` card on A4."""
    title_lines = max(1, math.ceil(len(str(t.get("title") or "")) / 58))
    summary = str(t.get("summary") or "")
    summary_lines = max(1, math.ceil(len(summary) / 82)) if summary.strip() else 0

    left_lines = 1  # "Affected (N):" heading
    for clen in member_char_lens:
        left_lines += max(1, math.ceil(clen / 44))
    left_h = left_lines * 10.2 + max(0, len(member_char_lens) - 1) * 1.8

    fix_lines = max(1, math.ceil((len(fix_text) + 5) / 40))
    right_h = fix_lines * 10.2

    grid_h = max(left_h, right_h) + 12.0
    chain_h = 24.0 if has_chain else 0.0
    return 18.0 + title_lines * 11.5 + summary_lines * 10.2 + chain_h + grid_h


def _ordered_apps(tests: list[dict[str, Any]]) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for t in tests:
        a = str(t.get("app") or "")
        lbl = str(t.get("app_label") or a)
        if a and a not in seen:
            seen[a] = lbl
    order_idx = {a: i for i, a in enumerate(_CANONICAL_APP_ORDER)}
    return sorted(seen.items(), key=lambda kv: (order_idx.get(kv[0], 99), kv[1].lower()))


def _build_leaver_matrix_data(
    leavers: list[dict[str, Any]],
    tests: list[dict[str, Any]],
    apps: list[tuple[str, str]],
) -> tuple[list[dict[str, Any]], int]:
    """Cross-tabulate recorded leavers against connected tools from failing/pending tests."""
    non_passing = [t for t in tests if t.get("status") in ("failing", "pending", "not_provable")]
    rows: list[dict[str, Any]] = []
    exposed_total = 0

    for lv in leavers:
        lv_email = str(lv.get("email") or "").strip().lower()
        lv_name = str(lv.get("name") or "").strip().lower()
        by_app: dict[str, list[tuple[str, str, str]]] = {a: [] for a, _ in apps}
        hit_count = 0

        for t in non_passing:
            t_app = str(t.get("app") or "")
            if t_app not in by_app:
                continue
            t_status = str(t.get("status") or "failing")
            t_title = str(t.get("title") or "")
            matched = False
            for m in t.get("members") or []:
                m_email = str(m.get("person_email") or "").strip().lower()
                m_name = str(m.get("person_name") or "").strip().lower()
                m_res = str(m.get("resource") or "").strip().lower()
                m_det = str(m.get("detail") or "").strip().lower()
                if (
                    (lv_email and (m_email == lv_email or lv_email in m_res or lv_email in m_det))
                    or (lv_name and (m_name == lv_name or lv_name in m_res))
                ):
                    matched = True
                    res_hint = str(m.get("resource") or "").strip()
                    by_app[t_app].append((t_status, t_title, res_hint))
                    hit_count += 1
                    break
            if matched:
                continue

        exposed_apps = sum(1 for hits in by_app.values() if hits)
        if exposed_apps > 0:
            exposed_total += 1

        rows.append(
            {
                "name": str(lv.get("name") or lv.get("email") or "Departed user"),
                "email": lv_email,
                "left_at": str(lv.get("left_at") or ""),
                "status": str(lv.get("status") or ""),
                "idp_status": str(lv.get("idp_status") or ""),
                "by_app": by_app,
                "exposed_apps": exposed_apps,
                "hit_count": hit_count,
            }
        )

    rows.sort(key=lambda r: (-r["exposed_apps"], -r["hit_count"], r["name"].lower()))
    return rows, exposed_total


def _rank_top_remediations(failing_tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dynamically rank top 5 failing tests by immediate risk reduction."""
    _HIGH_PRIORITY_TYPES = {
        "import_safeguard_stop": 0,
        "import_failed": 1,
        "break_glass_no_2sv": 2,
        "admin_role": 3,
        "gcp_public_iam_binding": 4,
        "gcp_broad_principalset_wildcard": 5,
        "oauth_token_leaver": 6,
        "orphaned_api_token": 7,
        "sa_key_creator_left": 8,
    }

    def _key(t: dict[str, Any]) -> tuple[int, int, int, int]:
        tid = str(t.get("type_id") or "")
        lcs = set(t.get("lifecycles") or [])
        if tid in _HIGH_PRIORITY_TYPES:
            bucket = _HIGH_PRIORITY_TYPES[tid]
        elif "leaver" in lcs or "leaver" in tid:
            bucket = 10
        elif t.get("category") == "access":
            bucket = 15
        else:
            bucket = 25
        return (
            bucket,
            -int(t.get("affected_count") or 0),
            -int(t.get("overdue_minutes") or 0),
            int(t.get("test_number") or 999999),
        )

    ranked = sorted(failing_tests, key=_key)
    return ranked[:5]


def _render_finding_item_html(
    t: dict[str, Any],
    members_slice: list[dict[str, Any]],
    *,
    idp_name: str,
    tool_svg_fn: Callable[[str, str], str],
    continued: bool = False,
) -> str:
    """Render one Concept F `.f-item` card (full or continuation slice)."""
    raw_num = t.get("test_number")
    t_num = int(raw_num) if isinstance(raw_num, int) and not isinstance(raw_num, bool) and 1 <= raw_num <= 999_999 else 1
    disp_id = str(t.get("display_id") or format_test_id(t_num))
    status = str(t.get("status") or "failing")
    dur = _fmt_dur_nbsp(t.get("overdue_minutes"))
    if status == "pending":
        st_cls = "f-st wait"
        st_lbl = "IN SLA"
    elif status == "not_provable":
        st_cls = "f-st wait"
        st_lbl = "UNPROVEN"
    else:
        st_cls = "f-st"
        st_lbl = dur or "FAIL"

    title_str = str(t.get("title") or "")
    if continued:
        title_str = f"{title_str} (continued)"
    summary_str = _tidy_prose(str(t.get("summary") or ""))

    hops = None if continued else _chain_hops_for_test(t, idp_name)
    chain_block = _cobalt_chain_html(hops) if hops else ""

    if members_slice:
        aff_html = "".join(_member_line_html(m)[0] for m in members_slice)
    else:
        aff_html = '<div class="aline dim">—</div>'

    total_aff = int(t.get("affected_count") or len(t.get("members") or []))
    aff_heading = f"Affected ({total_aff}):" if not continued else "Affected (cont.):"
    fix_text = _clean_fix(list(t.get("fix") or []))

    return (
        '<div class="f-item">'
        f'<div class="f-ileft"><div class="f-id">{_esc(disp_id)}</div>'
        f'<div class="{st_cls}">{_esc(st_lbl)}</div></div>'
        '<div class="f-imain">'
        f'<div class="f-itop"><span class="f-ititle">{_esc(title_str)}</span>'
        f'{_tool_inline(str(t.get("app") or ""), str(t.get("app_label") or ""), idp_name, tool_svg_fn)}</div>'
        f'<div class="f-idesc">{_esc(summary_str)}</div>'
        f"{chain_block}"
        '<div class="f-igrid">'
        f'<div><span class="f-k">{_esc(aff_heading)}</span> {aff_html}</div>'
        f'<div><span class="f-k">Fix:</span> {_esc(fix_text)}</div>'
        "</div></div></div>"
    )


def _paginate_non_conformant(
    non_conformant: list[dict[str, Any]],
    *,
    idp_name: str,
    tool_svg_fn: Callable[[str, str], str],
) -> list[list[str]]:
    """Pack all failing/pending findings into zero-overflow A4 interior sheets."""
    if not non_conformant:
        return []

    sheets: list[list[str]] = []
    cur_blocks: list[str] = []
    cur_h = 0.0

    for t in non_conformant:
        members = list(t.get("members") or [])
        fix_text = _clean_fix(list(t.get("fix") or []))
        has_chain = _chain_hops_for_test(t, idp_name) is not None

        # Chunk very large member lists so a single test never overflows a sheet.
        chunks: list[tuple[list[dict[str, Any]], bool]] = []
        if not members:
            chunks.append(([], False))
        else:
            start = 0
            is_cont = False
            while start < len(members):
                batch: list[dict[str, Any]] = []
                batch_lens: list[int] = []
                while start < len(members):
                    _, mlen = _member_line_html(members[start])
                    cand_h = _estimate_item_height_pt(
                        t, batch_lens + [mlen], fix_text, has_chain and not is_cont
                    )
                    if batch and cand_h > (_INTERIOR_BUDGET_PT - 20.0):
                        break
                    batch.append(members[start])
                    batch_lens.append(mlen)
                    start += 1
                chunks.append((batch, is_cont))
                is_cont = True

        for batch, is_cont in chunks:
            batch_lens = [_member_line_html(m)[1] for m in batch]
            est_h = _estimate_item_height_pt(t, batch_lens, fix_text, has_chain and not is_cont)
            if cur_blocks and (cur_h + est_h) > _INTERIOR_BUDGET_PT:
                sheets.append(cur_blocks)
                cur_blocks = []
                cur_h = 0.0
            cur_blocks.append(
                _render_finding_item_html(
                    t,
                    batch,
                    idp_name=idp_name,
                    tool_svg_fn=tool_svg_fn,
                    continued=is_cont,
                )
            )
            cur_h += est_h

    if cur_blocks:
        sheets.append(cur_blocks)
    return sheets


def _paginate_passing(
    passing_tests: list[dict[str, Any]],
    *,
    idp_name: str,
) -> tuple[list[list[str]], bool]:
    """Pack all passing controls into 2-column ledger sheets; return (sheets, core_fits_on_last)."""
    if not passing_tests:
        return [[]], True

    cells: list[tuple[str, float]] = []
    for t in passing_tests:
        raw_num = t.get("test_number")
        t_num = int(raw_num) if isinstance(raw_num, int) and not isinstance(raw_num, bool) and 1 <= raw_num <= 999_999 else 1
        disp_id = str(t.get("display_id") or format_test_id(t_num))
        title_txt = _tidy_prose(str(t.get("title") or ""))
        app_txt = _short_app(str(t.get("app") or ""), str(t.get("app_label") or ""), idp_name)
        cell_html = (
            f'<div class="f-pcell"><span class="mono-b" style="color:#1e1b4b">{_esc(disp_id)}</span> '
            f'<span>{_esc(title_txt)}</span> '
            f'<span class="dim" style="white-space:nowrap">({_esc(app_txt)})</span></div>'
        )
        # 2-column cell width ~44 chars per line
        lines = max(1, math.ceil((len(disp_id) + len(title_txt) + len(app_txt) + 5) / 42))
        cells.append((cell_html, lines * 10.5 + 8.0))

    sheets: list[list[str]] = []
    cur_cells: list[str] = []
    cur_h = 0.0
    i = 0
    while i < len(cells):
        left_html, left_h = cells[i]
        if i + 1 < len(cells):
            right_html, right_h = cells[i + 1]
            row_h = max(left_h, right_h) + 3.0
            pair = [left_html, right_html]
            i += 2
        else:
            row_h = left_h + 3.0
            pair = [left_html]
            i += 1

        if cur_cells and (cur_h + row_h) > _INTERIOR_BUDGET_PT:
            sheets.append(cur_cells)
            cur_cells = []
            cur_h = 0.0
        cur_cells.extend(pair)
        cur_h += row_h

    if cur_cells:
        sheets.append(cur_cells)

    core_fits_on_last = (cur_h + _CORE_CTA_HEIGHT_PT) <= _INTERIOR_BUDGET_PT
    return sheets, core_fits_on_last


PDF_DOSSIER_CSS = """\
.pdf-dossier { display: none; }

@media print {
  @page { size: A4 portrait; margin: 0; }
  * { box-sizing: border-box; -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
  html, body, [data-theme="dark"], [data-theme="light"] {
    margin: 0 !important;
    padding: 0 !important;
    background: #ffffff !important;
    color: #111827 !important;
    font-family: Inter, -apple-system, "Segoe UI", sans-serif !important;
    font-size: 8pt !important;
    line-height: 1.36 !important;
  }
  main.page { display: none !important; }
  .pdf-dossier { display: block !important; }

  .pdf-dossier .pdf-sheet {
    width: 210mm;
    height: 297mm;
    display: grid;
    page-break-after: always;
    break-after: page;
    overflow: hidden;
    background: #ffffff;
    color: #111827;
  }
  .pdf-dossier .pdf-sheet:last-child { page-break-after: auto; break-after: auto; }
  .pdf-dossier .s1 { grid-template-columns: 54mm 1fr; }
  .pdf-dossier .s-int { grid-template-columns: 14mm 1fr; }
  .pdf-dossier .mono { font-family: Consolas, ui-monospace, monospace; font-size: 7.2pt; }
  .pdf-dossier .mono-b { font-family: Consolas, ui-monospace, monospace; font-size: 7.3pt; font-weight: 700; }
  .pdf-dossier .dim { color: #6b7280; }
  .pdf-dossier code { font-family: Consolas, ui-monospace, monospace; font-size: 7.2pt; }
  .pdf-dossier .tmark { display: inline-flex; align-items: center; gap: 4pt; font-weight: 600; font-size: 7.4pt; white-space: nowrap; }
  .pdf-dossier .tic { display: inline-flex; width: 10.5pt; height: 10.5pt; flex-shrink: 0; }
  .pdf-dossier .tic svg { width: 100%; height: 100%; }

  /* Full-height Cobalt Left Rail on Sheet 1 */
  .pdf-dossier .cob-rail {
    background: #1e1b4b;
    color: #f8fafc;
    padding: 12mm 7mm 10mm;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  .pdf-dossier .cr-tag { font-family: Consolas, ui-monospace, monospace; font-size: 7pt; letter-spacing: 0.1em; color: #a5b4fc; text-transform: uppercase; margin-top: 8pt; }
  .pdf-dossier .cr-h1 { font-size: 18pt; font-weight: 800; letter-spacing: -0.03em; line-height: 1.08; margin: 4pt 0 8pt; color: #f8fafc; }
  .pdf-dossier .cr-kpi { border-top: 0.75pt solid #312e81; padding: 8pt 0; }
  .pdf-dossier .cr-big { font-size: 28pt; font-weight: 800; letter-spacing: -0.04em; line-height: 0.95; font-variant-numeric: tabular-nums; color: #f8fafc; }
  .pdf-dossier .cr-big.coral { color: #fda4af; }
  .pdf-dossier .cr-lbl { font-size: 7.3pt; color: #c7d2fe; margin-top: 3pt; }
  .pdf-dossier .cr-meta { font-size: 7.1pt; color: #94a3b8; line-height: 1.55; border-top: 0.75pt solid #312e81; padding-top: 8pt; }
  .pdf-dossier .cr-meta strong { color: #e0e7ff; }

  .pdf-dossier .s1-main { padding: 12mm 12mm 10mm 10mm; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }
  .pdf-dossier .f-sh {
    font-size: 9.2pt;
    font-weight: 800;
    color: #1e1b4b;
    border-bottom: 1.5pt solid #1e1b4b;
    padding-bottom: 3pt;
    margin-bottom: 6pt;
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 8pt;
  }
  .pdf-dossier .f-sh span { font-size: 7.1pt; font-weight: 500; color: #6b7280; }

  /* Leaver Cross-System Exposure Matrix */
  .pdf-dossier .lv-mat { width: 100%; border-collapse: collapse; font-size: 7.2pt; table-layout: fixed; }
  .pdf-dossier .lv-mat th {
    text-align: left;
    font-size: 6.7pt;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    padding: 4.5pt 5pt;
    background: #eef2ff;
    color: #1e1b4b;
    border-bottom: 1pt solid #1e1b4b;
    white-space: nowrap;
  }
  .pdf-dossier .lv-mat td { padding: 5pt 5pt; border-bottom: 0.6pt solid #e5e7eb; vertical-align: top; overflow-wrap: anywhere; }
  .pdf-dossier .lv-bad { color: #b91c1c; font-weight: 700; display: block; line-height: 1.25; }
  .pdf-dossier .lv-wait { color: #b45309; font-weight: 700; display: block; line-height: 1.25; }
  .pdf-dossier .lv-sub { font-size: 6.7pt; color: #4b5563; display: block; margin-top: 1pt; line-height: 1.22; }
  .pdf-dossier .lv-ok { color: #9ca3af; }

  .pdf-dossier .f-tgrid { display: grid; grid-template-columns: 1fr 1fr; gap: 7pt; }
  .pdf-dossier .f-tcard { border: 0.75pt solid #d1d5db; padding: 6.5pt 8pt; min-width: 0; }
  .pdf-dossier .f-ttop { display: flex; justify-content: space-between; align-items: center; margin-bottom: 4pt; gap: 4pt; }
  .pdf-dossier .f-tnum { font-family: Consolas, ui-monospace, monospace; font-weight: 700; color: #b91c1c; font-size: 7.5pt; white-space: nowrap; }
  .pdf-dossier .f-tnum.ok { color: #059669; }
  .pdf-dossier .f-bar { height: 5.5pt; background: #e5e7eb; display: flex; margin-bottom: 4pt; }
  .pdf-dossier .bf { background: #dc2626; }
  .pdf-dossier .bw { background: #f59e0b; }
  .pdf-dossier .bp { background: #10b981; }
  .pdf-dossier .f-tnote { font-size: 7pt; color: #4b5563; line-height: 1.3; }

  .pdf-dossier .f-prio { width: 100%; border-collapse: collapse; font-size: 7.3pt; }
  .pdf-dossier .f-prio td { padding: 4pt 5pt 4pt 0; border-bottom: 0.6pt solid #e5e7eb; vertical-align: top; }

  /* Interior Narrow Cobalt Chapter Spine */
  .pdf-dossier .ch-spine {
    background: #1e1b4b;
    color: #c7d2fe;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    align-items: center;
    padding: 11mm 0 9mm;
    font-family: Consolas, ui-monospace, monospace;
    font-size: 7.2pt;
  }
  .pdf-dossier .ch-vert { writing-mode: vertical-rl; transform: rotate(180deg); letter-spacing: 0.14em; text-transform: uppercase; font-weight: 700; white-space: nowrap; }
  .pdf-dossier .int-main { padding: 11mm 12mm 9mm 9mm; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }

  .pdf-dossier .f-item { display: grid; grid-template-columns: 18mm 1fr; gap: 7pt; padding: 5.5pt 0; border-bottom: 0.75pt solid #d1d5db; break-inside: avoid; }
  .pdf-dossier .f-imain { min-width: 0; }
  .pdf-dossier .f-id { font-family: Consolas, ui-monospace, monospace; font-size: 9.5pt; font-weight: 800; color: #1e1b4b; }
  .pdf-dossier .f-st { font-family: Consolas, ui-monospace, monospace; font-size: 6.9pt; font-weight: 700; color: #dc2626; margin-top: 1pt; }
  .pdf-dossier .f-st.wait { color: #b45309; }
  .pdf-dossier .f-itop { display: flex; justify-content: space-between; align-items: center; margin-bottom: 2pt; gap: 6pt; }
  .pdf-dossier .f-ititle { font-weight: 800; font-size: 8.4pt; color: #111827; }
  .pdf-dossier .f-idesc { font-size: 7.3pt; color: #374151; margin-bottom: 3pt; }
  .pdf-dossier .fc-bar {
    display: flex;
    align-items: center;
    flex-wrap: nowrap;
    gap: 3pt;
    padding: 3.6pt 5.5pt;
    margin: 2.5pt 0 4pt;
    background: #f5f7ff;
    border: 0.6pt solid #dbeafe;
    border-left: 2pt solid #1e1b4b;
  }
  .pdf-dossier .fc-tag { font-family: Consolas, ui-monospace, monospace; font-size: 6.4pt; font-weight: 800; letter-spacing: 0.07em; color: #312e81; text-transform: uppercase; min-width: 18pt; margin-right: 2pt; white-space: nowrap; }
  .pdf-dossier .fc-n { display: inline-flex; align-items: center; gap: 2.8pt; padding: 1.5pt 4.6pt; font-family: Consolas, ui-monospace, monospace; font-size: 6.55pt; line-height: 1.2; white-space: nowrap; }
  .pdf-dossier .fc-n.ok { background: #ffffff; border: 0.75pt solid #c7d2fe; border-left: 2pt solid #1e1b4b; color: #1e1b4b; font-weight: 600; }
  .pdf-dossier .fc-n.fail { background: #fef2f2; border: 0.85pt solid #dc2626; border-left: 2.2pt solid #b91c1c; color: #991b1b; font-weight: 700; }
  .pdf-dossier .fc-n.wait { background: #fffbeb; border: 0.85pt solid #d97706; border-left: 2.2pt solid #b45309; color: #92400e; font-weight: 700; }
  .pdf-dossier .fc-n.skip { background: #f8fafc; border: 0.75pt dashed #cbd5e1; color: #64748b; font-weight: 500; }
  .pdf-dossier .fc-g.ok { color: #0d9488; font-weight: 900; }
  .pdf-dossier .fc-g.fail { color: #dc2626; font-weight: 900; }
  .pdf-dossier .fc-g.wait { color: #d97706; font-weight: 900; }
  .pdf-dossier .fc-g.skip { color: #94a3b8; }
  .pdf-dossier .fc-arr { flex-shrink: 0; display: inline-block; }
  .pdf-dossier .f-igrid {
    display: grid;
    grid-template-columns: 1.15fr 1fr;
    gap: 8pt;
    font-size: 7.2pt;
    background: #f9fafb;
    padding: 4.5pt 6pt;
    border-left: 2pt solid #1e1b4b;
  }
  .pdf-dossier .f-igrid > div { min-width: 0; overflow-wrap: anywhere; }
  .pdf-dossier .f-k { font-weight: 700; color: #1e1b4b; }
  .pdf-dossier .aline { margin-bottom: 1.5pt; line-height: 1.28; overflow-wrap: anywhere; }

  .pdf-dossier .f-pgrid { display: grid; grid-template-columns: 1fr 1fr; gap: 3pt 12pt; }
  .pdf-dossier .f-pcell { font-size: 7.1pt; padding: 2.8pt 0; border-bottom: 0.5pt solid #e5e7eb; min-width: 0; }

  .pdf-dossier .f-core { background: #1e1b4b; color: #ffffff; padding: 11pt 13pt; margin-top: 10pt; }
  .pdf-dossier .f-ch { font-size: 13.5pt; font-weight: 800; letter-spacing: -0.02em; margin: 0 0 4pt; color: #ffffff; }
  .pdf-dossier .f-cgrid { display: grid; grid-template-columns: 1.2fr 1fr; gap: 12pt; margin-top: 7pt; align-items: center; font-size: 7.4pt; color: #e0e7ff; }
  .pdf-dossier .f-cmd { font-family: Consolas, ui-monospace, monospace; font-size: 7.3pt; background: #0f0e2a; padding: 7pt 9pt; border: 0.75pt solid #4338ca; color: #ffffff; line-height: 1.5; }
  .pdf-dossier .f-foot { display: flex; justify-content: space-between; font-size: 7pt; color: #6b7280; border-top: 0.6pt solid #d1d5db; padding-top: 4pt; }
}
"""


def render_pdf_dossier_html(
    snapshot: dict[str, Any],
    *,
    tool_svg_fn: Callable[[str, str], str],
) -> str:
    """Render the `<div class="pdf-dossier">...</div>` Concept F A4 sheets."""
    summary = snapshot.get("summary") or {}
    tests: list[dict[str, Any]] = list(snapshot.get("tests") or [])
    cov = snapshot.get("coverage") or {}
    counts = snapshot.get("counts") or {}
    leavers: list[dict[str, Any]] = list(snapshot.get("leavers") or [])

    tenant_name = str(snapshot.get("tenant_name") or "Workspace")
    idp_name = str(snapshot.get("idp_label") or "Identity Provider")
    spec_short = _short_spec_label(str(snapshot.get("spec_source") or ""))
    observed_utc = _fmt_observed_utc(str(snapshot.get("scanned_at") or ""))
    people_count = int(counts.get("people") or 0)

    total = int(summary.get("total") or len(tests))
    failing = int(summary.get("failing") or 0)
    pending = int(summary.get("pending") or 0)
    passing = int(summary.get("passing") or 0)
    pass_pct = round(100 * passing / max(total, 1))
    verified_share = float(cov.get("verified_share") or 0.0)

    failing_tests = [t for t in tests if t.get("status") == "failing"]
    pending_tests = [t for t in tests if t.get("status") == "pending"]
    unproven_tests = [t for t in tests if t.get("status") == "not_provable"]
    passing_tests = [t for t in tests if t.get("status") == "passing"]
    non_conformant = failing_tests + pending_tests + unproven_tests

    apps = _ordered_apps(tests)
    matrix_apps = apps[:5]  # keep table clean on A4 right canvas
    leaver_rows, exposed_leavers = _build_leaver_matrix_data(leavers, tests, matrix_apps)
    leavers_total = len(leavers)

    # Paginate Section 02 & Section 03 first so we know exact total_pages for every sheet
    sec2_sheets = _paginate_non_conformant(non_conformant, idp_name=idp_name, tool_svg_fn=tool_svg_fn)
    sec3_passing_sheets, core_fits_on_last = _paginate_passing(passing_tests, idp_name=idp_name)
    sec3_total_sheets = len(sec3_passing_sheets) + (0 if core_fits_on_last else 1)
    total_pages = 1 + len(sec2_sheets) + sec3_total_sheets

    # ---- Sheet 1: Cobalt Rail + Executive Canvas ----
    if leavers_total > 0:
        kpi4_num = f"{exposed_leavers}\u00a0/\u00a0{leavers_total}"
        kpi4_cls = "cr-big coral" if exposed_leavers > 0 else "cr-big"
        kpi4_lbl = "Departed staff still holding access"
    else:
        kpi4_num = str(pending)
        kpi4_cls = "cr-big"
        kpi4_lbl = "In\u2011flight transitions within SLA"

    # 1a. Departed-Employee Residual Access Matrix
    if leaver_rows:
        display_leavers = leaver_rows[:5]
        lv_sub = (
            f"Cross-system exposure for all {leavers_total} recorded leavers"
            if leavers_total <= 5
            else f"Top 5 of {leavers_total} recorded leavers · full evidence in Section 02"
        )
        # Allocate column widths proportionally to tool label length so headers never collide
        app_labels_disp = [_short_app(a, lbl, idp_name) for a, lbl in matrix_apps]
        weights = [max(len(d.replace("\u00a0", " ")), 10) for d in app_labels_disp]
        total_w = sum(weights) or 1
        col_widths = [round(79.0 * w / total_w, 1) for w in weights]
        th_cells = ['<th style="width:21%">Departed User</th>'] + [
            f'<th style="width:{w}%">{_esc(disp)}</th>'
            for w, disp in zip(col_widths, app_labels_disp, strict=False)
        ]
        tb_rows = []
        for row in display_leavers:
            meta_sub = (
                f"Left {row['left_at'].replace('-', '\u2011')}"
                if row["left_at"]
                else (row["status"].replace("_", " ").title() or "Exited")
            )
            tds = [
                f"<td><strong>{_esc(row['name'])}</strong><br/>"
                f'<span class="dim">{_esc(meta_sub)}</span></td>'
            ]
            for a, _ in matrix_apps:
                hits = row["by_app"].get(a) or []
                if not hits:
                    ok_lbl = (
                        "Deactivated"
                        if a == "idp" and row["idp_status"].lower() in ("deactivated", "deprovisioned")
                        else "Clean"
                    )
                    tds.append(f'<td><span class="lv-ok">{_esc(ok_lbl)}</span></td>')
                else:
                    all_pending = all(h[0] == "pending" for h in hits)
                    cls = "lv-wait" if all_pending else "lv-bad"
                    primary_title = _tidy_prose(hits[0][1])
                    extra_html = ""
                    if len(hits) > 1:
                        extra_html = f'<span class="lv-sub">+ {len(hits) - 1} more check{"s" if len(hits) > 2 else ""}</span>'
                    elif hits[0][2]:
                        extra_html = f'<span class="lv-sub mono">{_wbr_ident(hits[0][2])}</span>'
                    tds.append(f'<td><span class="{cls}">{_esc(primary_title)}</span>{extra_html}</td>')
            tb_rows.append(f"<tr>{''.join(tds)}</tr>")
        leaver_matrix_html = (
            f'<table class="lv-mat"><thead><tr>{"".join(th_cells)}</tr></thead>'
            f'<tbody>{"".join(tb_rows)}</tbody></table>'
        )
    else:
        lv_sub = "No departed staff recorded in this snapshot"
        leaver_matrix_html = (
            '<div style="font-size:7.3pt;color:#4b5563;padding:6pt 8pt;background:#f9fafb;border-left:2pt solid #1e1b4b">'
            "No departed users were reported by the directory during this read-only run. "
            "Active access and configuration controls are summarized below."
            "</div>"
        )

    # 1b. System Health Across Connected Tools
    tool_cards = []
    for a, lbl in apps[:4]:
        t_app = [t for t in tests if str(t.get("app") or "") == a]
        t_tot = len(t_app)
        t_f = sum(1 for t in t_app if t.get("status") == "failing")
        t_w = sum(1 for t in t_app if t.get("status") in ("pending", "not_provable"))
        t_p = sum(1 for t in t_app if t.get("status") == "passing")
        top_titles = [str(t.get("title") or "") for t in t_app if t.get("status") == "failing"][:3]
        note_str = (
            _tidy_prose(" · ".join(top_titles))
            if top_titles
            else _tidy_prose("All evaluated controls passing.")
        )
        num_cls = "f-tnum ok" if t_f == 0 else "f-tnum"
        tool_cards.append(
            '<div class="f-tcard">'
            f'<div class="f-ttop">{_tool_inline(a, lbl, idp_name, tool_svg_fn)}'
            f'<span class="{num_cls}">{t_f}/{t_tot}\u00a0fail</span></div>'
            f'<div class="f-bar">'
            f'<span style="width:{round(100 * t_f / max(t_tot, 1), 1)}%" class="bf"></span>'
            f'<span style="width:{round(100 * t_w / max(t_tot, 1), 1)}%" class="bw"></span>'
            f'<span style="width:{round(100 * t_p / max(t_tot, 1), 1)}%" class="bp"></span>'
            "</div>"
            f'<div class="f-tnote">{_esc(note_str)}</div>'
            "</div>"
        )

    # 1c. End-to-End Chain & SLA Traces (up to 2 representative traces)
    access_failing = [t for t in failing_tests if t.get("category") == "access"]
    access_pending = [t for t in pending_tests if t.get("category") == "access"]
    rep_traces: list[tuple[str, list[tuple[str, str]]]] = []
    if access_failing:
        h = _chain_hops_for_test(access_failing[0], idp_name)
        if h:
            rep_traces.append((str(access_failing[0].get("display_id") or ""), h))
    if access_pending:
        h = _chain_hops_for_test(access_pending[0], idp_name)
        if h:
            rep_traces.append((str(access_pending[0].get("display_id") or ""), h))
    elif len(access_failing) > 1:
        h = _chain_hops_for_test(access_failing[1], idp_name)
        if h:
            rep_traces.append((str(access_failing[1].get("display_id") or ""), h))

    pending_ids_str = ", ".join(str(t.get("display_id") or "") for t in pending_tests[:6] if t.get("display_id"))
    trace_sub = (
        f"{len(access_failing)} broken delivery chain{'s' if len(access_failing) != 1 else ''}"
        + (f" · {pending} in\u2011flight within SLA ({pending_ids_str})" if pending > 0 else " · 0 in\u2011flight")
    )
    if rep_traces:
        traces_html = "".join(_cobalt_chain_html(hops, tag=tag) for tag, hops in rep_traces)
    else:
        traces_html = (
            '<div style="font-size:7.2pt;color:#4b5563;padding:4pt 6pt;background:#f5f7ff;border-left:2pt solid #1e1b4b">'
            "No broken multi-hop access delivery chains detected in this run."
            "</div>"
        )

    # 1d. Top 5 Remediations
    top5 = _rank_top_remediations(failing_tests)
    if top5:
        prio_rows = []
        for t in top5:
            did = str(t.get("display_id") or "")
            t_title = _tidy_prose(str(t.get("title") or ""))
            t_sum = _tidy_prose(str(t.get("summary") or ""))
            prio_rows.append(
                f'<tr><td class="mono-b" style="width:42pt;color:#1e1b4b">{_esc(did)}</td>'
                f"<td><strong>{_esc(t_title)}</strong> — {_esc(t_sum)}</td></tr>"
            )
        prio_html = f'<table class="f-prio">{"".join(prio_rows)}</table>'
    else:
        prio_html = (
            '<div style="font-size:7.3pt;color:#059669;font-weight:600;padding:4pt 0">'
            "All evaluated tests passed — no immediate remediations required."
            "</div>"
        )

    sheet1_html = f"""<section class="pdf-sheet s1">
  <aside class="cob-rail">
    <div>
      {_BRAND_WHITE_SVG}
      <div class="cr-tag">Muster Audit</div>
      <h1 class="cr-h1">{_esc(_tidy_prose(f"{tenant_name} Posture Brief"))}</h1>
      <div class="cr-kpi">
        <div class="cr-big{" coral" if failing > 0 else ""}">{failing}</div>
        <div class="cr-lbl">Failing tests of {total} evaluated</div>
      </div>
      <div class="cr-kpi">
        <div class="cr-big">{pass_pct}%</div>
        <div class="cr-lbl">Conformant rate ({passing} passing)</div>
      </div>
      <div class="cr-kpi">
        <div class="cr-big">{verified_share:.1f}%</div>
        <div class="cr-lbl">Proven directly at target app</div>
      </div>
      <div class="cr-kpi">
        <div class="{kpi4_cls}">{_esc(kpi4_num)}</div>
        <div class="cr-lbl">{_esc(kpi4_lbl)}</div>
      </div>
    </div>
    <div class="cr-meta">
      <div><strong>Observed:</strong><br/>{_esc(observed_utc)}</div>
      <div style="margin-top:4pt"><strong>Baseline Spec:</strong><br/>{_esc(spec_short)} ({people_count}\u00a0users)</div>
      <div style="margin-top:4pt"><strong>In\u2011Flight SLA:</strong><br/>{pending} pending transition{"s" if pending != 1 else ""}</div>
      <div style="margin-top:8pt;color:#a5b4fc">Page 1 of {total_pages}</div>
    </div>
  </aside>

  <div class="s1-main">
    <div>
      <div class="f-sh">Departed-Employee Residual Access Matrix <span>{_esc(lv_sub)}</span></div>
      {leaver_matrix_html}
    </div>

    <div>
      <div class="f-sh">System Health Across Connected Tools <span>1 Root Cause attaches to 1 owning tool</span></div>
      <div class="f-tgrid">{"".join(tool_cards)}</div>
    </div>

    <div>
      <div class="f-sh">End-to-End Chain &amp; SLA Traces <span>{_esc(trace_sub)}</span></div>
      <div style="font-size:7.1pt;color:#374151;margin-bottom:3.5pt">Muster verifies each hop from HR and {_esc(idp_name)} to cloud IAM, isolating real breaks from active sync\u00a0windows:</div>
      {traces_html}
    </div>

    <div>
      <div class="f-sh">Top 5 Remediations <span>Highest immediate risk reduction</span></div>
      {prio_html}
    </div>

    <div class="f-foot"><span>Muster Verification Report · {_esc(tenant_name)}</span><span>{_esc(spec_short)} · Read-Only Snapshot</span></div>
  </div>
</section>"""

    # ---- Section 02: All Non-Conformant Findings ----
    all_sheets: list[str] = [sheet1_html]
    page_num = 2
    sec2_count = len(sec2_sheets)
    for idx, blocks in enumerate(sec2_sheets):
        sec2_heading = (
            f"All {len(non_conformant)} Non-Conformant Findings"
            if idx == 0
            else f"Non-Conformant Findings (Page {idx + 1} of {sec2_count})"
        )
        all_sheets.append(
            f'<section class="pdf-sheet s-int">'
            f'<aside class="ch-spine">{_BRAND_WHITE_SVG}'
            f'<span class="ch-vert">Section 02 // Non-Conformant Findings</span>'
            f"<span>{page_num:02d}/{total_pages:02d}</span></aside>"
            f'<div class="int-main">'
            f'<div><div class="f-sh">{_esc(sec2_heading)} '
            f"<span>Permanent 6-digit Test IDs · Full untruncated resource evidence</span></div>"
            f'{"".join(blocks)}</div>'
            f'<div class="f-foot"><span>Muster Verification Report · {_esc(tenant_name)}</span>'
            f"<span>Page {page_num} of {total_pages}</span></div>"
            f"</div></section>"
        )
        page_num += 1

    # ---- Section 03: All Passing Controls + Muster Core Closer ----
    pending_codes_html = ", ".join(
        f"<code>{_esc(t.get('display_id') or '')}</code>" for t in pending_tests[:6]
    )
    pending_clause = (
        f"Today’s CLI run leaves {pending} in\u2011flight transition{'s' if pending != 1 else ''} "
        f"({pending_codes_html}) "
        "unsettled and cannot catch tomorrow’s manual group edits."
        if pending > 0
        else "A point-in-time CLI snapshot cannot catch tomorrow’s manual group edits, silent sync halts, or overdue leaver deactivations."
    )
    spec_cmd_arg = spec_short if spec_short.endswith((".yaml", ".yml")) else "spec.yaml"
    core_cta_html = (
        '<div class="f-core">'
        '<div style="font-family:Consolas,ui-monospace,monospace;font-size:6.8pt;color:#a5b4fc;letter-spacing:0.08em;text-transform:uppercase">'
        "Continuous Self-Hosted Verification</div>"
        '<h2 class="f-ch">Turn This One-Time Snapshot into Live Drift Protection with Muster\u00a0Core</h2>'
        f'<p style="margin:0;font-size:7.6pt;color:#c7d2fe">{pending_clause} Deploy <strong>Muster\u00a0Core</strong> inside your VPC using your existing read-only\u00a0tokens.</p>'
        '<div class="f-cgrid">'
        '<ul style="margin:0;padding-left:14pt;line-height:1.48">'
        "<li><strong>Per-tool SLA windows:</strong> Alerts only when propagation exceeds expected sync time.</li>"
        "<li><strong>30\u2011day SOC 2 evidence:</strong> Continuous compliance strips &amp; immutable run snapshots.</li>"
        "<li><strong>Interactive UI:</strong> Live <code>/tests</code>, <code>/people</code>, and <code>/access</code> hop-chain explorer.</li>"
        "</ul>"
        f'<div class="f-cmd">$ muster init --spec {_esc(spec_cmd_arg)}<br/>'
        "$ docker compose up -d<br/>"
        "# Open http://localhost:8000/tests</div>"
        "</div></div>"
    )

    for idx, cells in enumerate(sec3_passing_sheets):
        is_last_passing = idx == len(sec3_passing_sheets) - 1
        heading = (
            f"All {passing} Conformant Controls"
            if idx == 0
            else "Conformant Controls (continued)"
        )
        grid_html = (
            f'<div class="f-pgrid">{"".join(cells)}</div>'
            if cells
            else '<div class="dim" style="font-size:7.5pt;padding:6pt 0">No passing controls recorded in this run.</div>'
        )
        tail_core = core_cta_html if (is_last_passing and core_fits_on_last) else ""
        all_sheets.append(
            f'<section class="pdf-sheet s-int">'
            f'<aside class="ch-spine">{_BRAND_WHITE_SVG}'
            f'<span class="ch-vert">Section 03 // Conformance &amp; Muster Core</span>'
            f"<span>{page_num:02d}/{total_pages:02d}</span></aside>"
            f'<div class="int-main">'
            f'<div><div class="f-sh">{_esc(heading)} '
            f"<span>Verified passing at {_esc(observed_utc)}</span></div>"
            f"{grid_html}{tail_core}</div>"
            f'<div class="f-foot"><span>Muster Verification Report · {_esc(tenant_name)}</span>'
            f"<span>Page {page_num} of {total_pages}</span></div>"
            f"</div></section>"
        )
        page_num += 1

    if not core_fits_on_last:
        all_sheets.append(
            f'<section class="pdf-sheet s-int">'
            f'<aside class="ch-spine">{_BRAND_WHITE_SVG}'
            f'<span class="ch-vert">Section 03 // Conformance &amp; Muster Core</span>'
            f"<span>{page_num:02d}/{total_pages:02d}</span></aside>"
            f'<div class="int-main">'
            f'<div><div class="f-sh">Continuous Verification Next Steps '
            f"<span>Self-hosted inside your VPC</span></div>"
            f"{core_cta_html}</div>"
            f'<div class="f-foot"><span>Muster Verification Report · {_esc(tenant_name)}</span>'
            f"<span>Page {page_num} of {total_pages}</span></div>"
            f"</div></section>"
        )

    return f'<div class="pdf-dossier" aria-hidden="true">{"".join(all_sheets)}</div>'


def render_print_html_report(
    snapshot: dict[str, Any],
    *,
    tool_svg_fn: Callable[[str, str], str],
) -> str:
    """Render a standalone print-only HTML document for direct PDF inspection/tests."""
    tenant_name = str(snapshot.get("tenant_name") or "Workspace")
    dossier = render_pdf_dossier_html(snapshot, tool_svg_fn=tool_svg_fn)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8"/>'
        f"<title>Muster Verification Report — {_esc(tenant_name)}</title>"
        f"<style>{PDF_DOSSIER_CSS}\n.pdf-dossier {{ display: block !important; }}</style>"
        f"</head><body>{dossier}</body></html>"
    )
