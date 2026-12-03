"""Self-contained static HTML and Markdown report renderers for `muster scan`.

Zero external network requests (no CDN scripts, fonts, or stylesheets).
Uses the exact Muster design tokens (`tokens.css` + `posture-hero.css`) across
Light (`C1` Soft Indigo hero) and Dark (`C2` Neutral Slate Deck hero) themes,
with Option 1 test-to-test visual separation (banded header, continuous 4px
status spine, and inter-test canvas gap when expanded or printed to A4 PDF).
"""

from __future__ import annotations

import html
import json
from typing import Any

from .test_ids import format_test_id, test_id_search_tokens

_LEVEL_META: list[tuple[str, str, str]] = [
    ("verified_at_app", "Verified at app", "seq-5"),
    ("app_presence", "App presence", "seq-4"),
    ("config_and_logs", "Config & logs", "seq-3"),
    ("idp_signals_only", "IdP signals only", "seq-2"),
    ("unverifiable", "Not provable", "seq-1"),
]

_TOOL_SVGS: dict[str, str] = {
    "okta": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<rect width="24" height="24" rx="6" fill="#007dc1"/>'
        '<circle cx="12" cy="12" r="5.5" fill="none" stroke="#fff" stroke-width="2.5"/>'
        "</svg>"
    ),
    "workspace": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<path fill="#4285F4" d="M23.5 12.27c0-.85-.08-1.66-.22-2.45H12v4.64h6.45c-.28 1.49-1.13 2.75-2.4 3.6v3h3.88c2.27-2.09 3.57-5.17 3.57-8.79z"/>'
        '<path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3c-1.08.72-2.45 1.15-4.05 1.15-3.12 0-5.76-2.11-6.7-4.95H1.28v3.1C3.24 21.3 7.32 24 12 24z"/>'
        '<path fill="#FBBC05" d="M5.3 14.29c-.24-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29v-3.1H1.28C.46 8.32 0 10.12 0 12s.46 3.68 1.28 5.39l4.02-3.1z"/>'
        '<path fill="#EA4335" d="M12 4.77c1.76 0 3.34.61 4.58 1.79l3.44-3.44C17.95 1.19 15.24 0 12 0 7.32 0 3.24 2.7 1.28 6.61l4.02 3.1C6.24 6.88 8.88 4.77 12 4.77z"/>'
        "</svg>"
    ),
    "gcp": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<path d="M12 1.5 L21 6.5 L21 12" fill="none" stroke="#EA4335" stroke-width="2.4" stroke-linecap="round"/>'
        '<path d="M21 12 L21 17.5 L12 22.5" fill="none" stroke="#FBBC05" stroke-width="2.4" stroke-linecap="round"/>'
        '<path d="M12 22.5 L3 17.5 L3 12" fill="none" stroke="#34A853" stroke-width="2.4" stroke-linecap="round"/>'
        '<path d="M3 12 L3 6.5 L12 1.5" fill="none" stroke="#4285F4" stroke-width="2.4" stroke-linecap="round"/>'
        '<circle cx="12" cy="12" r="3.4" fill="var(--panel)" stroke="#5f6368" stroke-width="1.6"/>'
        "</svg>"
    ),
    "github": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<path fill="currentColor" fill-rule="evenodd" clip-rule="evenodd" '
        'd="M12 1.5C6.2 1.5 1.5 6.2 1.5 12c0 4.65 3.01 8.59 7.19 9.98.53.1.72-.23.72-.51 0-.25-.01-.92-.01-1.8-2.92.63-3.54-1.41-3.54-1.41-.48-1.22-1.17-1.54-1.17-1.54-.95-.65.07-.64.07-.64 1.05.07 1.61 1.08 1.61 1.08.94 1.6 2.46 1.14 3.06.87.09-.68.37-1.14.67-1.4-2.33-.26-4.78-1.17-4.78-5.19 0-1.15.41-2.08 1.08-2.82-.11-.26-.47-1.33.1-2.77 0 0 .88-.28 2.89 1.08a10.1 10.1 0 0 1 5.26 0c2-1.36 2.89-1.08 2.89-1.08.57 1.44.21 2.51.1 2.77.68.74 1.08 1.67 1.08 2.82 0 4.03-2.46 4.92-4.8 5.18.38.33.71.97.71 1.96 0 1.41-.01 2.55-.01 2.9 0 .28.19.61.73.51A10.51 10.51 0 0 0 22.5 12c0-5.8-4.7-10.5-10.5-10.5Z"/>'
        "</svg>"
    ),
    "slack": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<rect x="9.9" y="2" width="4.2" height="7.6" rx="2.1" fill="#36c5f0"/>'
        '<rect x="9.9" y="14.4" width="4.2" height="7.6" rx="2.1" fill="#e01e5a"/>'
        '<rect x="2" y="9.9" width="7.6" height="4.2" rx="2.1" fill="#ecb22e"/>'
        '<rect x="14.4" y="9.9" width="7.6" height="4.2" rx="2.1" fill="#2eb67d"/>'
        "</svg>"
    ),
    "workday": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<rect width="24" height="24" rx="6" fill="#f28a00"/>'
        '<text x="12" y="16.5" text-anchor="middle" font-size="11.5" font-weight="700" fill="#fff" font-family="system-ui, sans-serif">W</text>'
        "</svg>"
    ),
    "idp": (
        '<svg viewBox="0 0 24 24" aria-hidden="true">'
        '<rect width="24" height="24" rx="6" fill="var(--muted)"/>'
        '<circle cx="12" cy="9.5" r="3.4" fill="var(--on-brand)"/>'
        '<path d="M5.8 18.5c.9-3 3.3-4.5 6.2-4.5s5.3 1.5 6.2 4.5" fill="none" stroke="var(--on-brand)" stroke-width="2.2" stroke-linecap="round"/>'
        "</svg>"
    ),
}

_BRAND_SVG = (
    '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">'
    '<rect width="24" height="24" rx="6" fill="var(--brand)"/>'
    '<path d="M6.5 16.5V7.5L12 12.5L17.5 7.5V16.5" fill="none" stroke="var(--on-brand)" '
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
    "</svg>"
)


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _tool_svg(app: str, app_label: str = "") -> str:
    key = app.strip().lower()
    if key == "idp" and "okta" in app_label.lower():
        key = "okta"
    svg = _TOOL_SVGS.get(key) or _TOOL_SVGS["idp"]
    return f'<span class="tool-icon">{svg}</span>'


def _format_duration(minutes: int | None) -> str:
    if not minutes or minutes <= 0:
        return ""
    if minutes < 60:
        return f"{minutes}m"
    hours, rem = divmod(minutes, 60)
    if hours < 24:
        return f"{hours}h {rem}m" if rem else f"{hours}h"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h}h" if rem_h else f"{days}d"


def _status_pill_html(status: str, overdue_minutes: int | None) -> str:
    if status == "passing":
        return '<span class="pill ok"><span class="pill-dot"></span>Passing</span>'
    if status == "pending":
        return '<span class="pill warn"><span class="pill-dot"></span>Pending</span>'
    if status == "not_provable":
        return '<span class="pill unk"><span class="pill-dot"></span>Not provable</span>'
    if status == "deactivated":
        return '<span class="pill neutral"><span class="pill-dot"></span>Deactivated</span>'
    dur = _format_duration(overdue_minutes)
    label = f"Failing for {dur}" if dur else "Failing"
    return f'<span class="pill bad"><span class="pill-dot"></span>{_esc(label)}</span>'


def _safe_href(url: str) -> str | None:
    trimmed = url.strip()
    if trimmed.startswith(("https://", "http://")):
        return trimmed
    return None


def _plural_unit(count: int, unit: str) -> str:
    if unit == "resources":
        return "resource" if count == 1 else "resources"
    return "user" if count == 1 else "users"


def _norm_sentence(text: str) -> str:
    return " ".join(text.strip().rstrip(".").lower().split())


def _render_test_detail(test: dict[str, Any]) -> str:
    status = str(test.get("status") or "passing")
    summary_norm = _norm_sentence(str(test.get("summary") or ""))
    raw_wh: list[str] = [str(s).strip() for s in (test.get("what_happened") or []) if str(s).strip()]
    # Omit sentences that merely duplicate the generic test summary already shown in the header.
    what_happened = [s for s in raw_wh if _norm_sentence(s) != summary_norm]
    fix_steps: list[str] = [str(s).strip() for s in (test.get("fix") or []) if str(s).strip()]
    members: list[dict[str, Any]] = list(test.get("members") or [])
    total_members = int(test.get("total_members") or len(members))
    verifies = str(test.get("verifies") or "").strip()

    if status == "passing":
        evaluated = int(test.get("evaluated_count") or 0)
        unit = str(test.get("evaluated_unit") or "users")
        unit_lbl = _plural_unit(evaluated, unit)
        result_lines = what_happened or [
            f"All {evaluated} evaluated {unit_lbl} conform." if evaluated > 0 else "No open issues found."
        ]
        parts_ok: list[str] = ['<div class="detail-grid">']
        if verifies and _norm_sentence(verifies) != summary_norm:
            parts_ok.append(
                '<div class="detail-box">'
                '<div class="detail-kicker">What this test verifies</div>'
                f"<p>{_esc(verifies)}</p>"
                "</div>"
            )
        res_html = "".join(f"<p>{_esc(line)}</p>" for line in result_lines)
        parts_ok.append(
            '<div class="detail-box">'
            '<div class="detail-kicker">Result</div>'
            f"{res_html}"
            "</div>"
        )
        parts_ok.append("</div>")
        return "".join(parts_ok)

    parts: list[str] = []
    if what_happened or fix_steps:
        grid_cls = "detail-grid" if (what_happened and fix_steps) else "detail-grid single"
        parts.append(f'<div class="{grid_cls}">')
        if what_happened:
            wh_html = "".join(f"<p>{_esc(line)}</p>" for line in what_happened)
            parts.append(
                '<div class="detail-box">'
                '<div class="detail-kicker">What happened</div>'
                f"{wh_html}"
                "</div>"
            )
        if fix_steps:
            steps_html = "".join(f"<li>{_esc(step)}</li>" for step in fix_steps)
            parts.append(
                '<div class="detail-box">'
                '<div class="detail-kicker">How to fix</div>'
                f'<ol class="fix-list">{steps_html}</ol>'
                "</div>"
            )
        parts.append("</div>")

    if members:
        is_resource_list = test.get("evaluated_unit") == "resources" or not any(
            str(m.get("person_email") or "").strip() for m in members
        )
        rows_html: list[str] = []
        for m in members:
            res_name = str(m.get("resource") or "—")
            res_type = str(m.get("resource_type") or "")
            m_detail = str(m.get("detail") or "").strip()
            href = _safe_href(str(m.get("resource_url") or ""))
            if href:
                res_cell = f'<a class="res-link" href="{_esc(href)}" target="_blank" rel="noreferrer noopener">{_esc(res_name)} ↗</a>'
            else:
                res_cell = f'<span class="mono-sm">{_esc(res_name)}</span>'
            if res_type:
                res_cell += f'<div class="cell-sub">{_esc(res_type)}</div>'

            m_status = str(m.get("status") or status)
            m_pill = _status_pill_html(m_status, m.get("overdue_minutes"))

            if not is_resource_list:
                if m_detail and m_detail != res_name and m_detail != res_type:
                    res_cell += f'<div class="cell-sub">{_esc(m_detail)}</div>'
                person_name = str(m.get("person_name") or m.get("person_email") or "—")
                person_email = str(m.get("person_email") or "")
                user_cell = f'<div class="cell-title">{_esc(person_name)}</div>'
                if person_email and person_email != person_name:
                    user_cell += f'<div class="cell-sub">{_esc(person_email)}</div>'
                lc_raw = str(m.get("lifecycle") or "").strip().lower()
                lc_label = "Leaver" if lc_raw == "leaver" else "Active"
                baseline = str(m.get("baseline_id") or "—")
                rows_html.append(
                    "<tr>"
                    f"<td>{user_cell}</td>"
                    f'<td><span class="tag">{_esc(lc_label)}</span></td>'
                    f'<td class="mono-sm">{_esc(baseline)}</td>'
                    f"<td>{res_cell}</td>"
                    f"<td>{m_pill}</td>"
                    "</tr>"
                )
            else:
                detail_txt = m_detail or "—"
                rows_html.append(
                    "<tr>"
                    f"<td>{res_cell}</td>"
                    f"<td>{_esc(detail_txt)}</td>"
                    f"<td>{m_pill}</td>"
                    "</tr>"
                )

        if not is_resource_list:
            thead = "<tr><th>User</th><th>Lifecycle</th><th>Baseline</th><th>Resource</th><th>Status</th></tr>"
            heading = f"Evaluated users ({total_members})"
            sub_cls = "table sub-table sub-table-users"
        else:
            thead = "<tr><th>Resource</th><th>Detail</th><th>Status</th></tr>"
            heading = f"Inspected resources ({total_members})"
            sub_cls = "table sub-table sub-table-resources"

        trunc_note = (
            f'<div class="cell-sub">Showing first {len(members)} of {total_members} items.</div>'
            if total_members > len(members)
            else ""
        )
        parts.append(
            '<div class="detail-members">'
            f'<div class="detail-kicker">{_esc(heading)}</div>'
            '<div class="table-wrap sub-table-wrap">'
            f'<table class="{sub_cls}"><thead>{thead}</thead><tbody>{"".join(rows_html)}</tbody></table>'
            "</div>"
            f"{trunc_note}"
            "</div>"
        )

    return "".join(parts)


def render_markdown_report(snapshot: dict[str, Any]) -> str:
    """Render a concise Markdown summary suitable for terminal or PR comments."""
    summary = snapshot.get("summary") or {}
    total = int(summary.get("total") or 0)
    failing = int(summary.get("failing") or 0)
    pending = int(summary.get("pending") or 0)
    passing = int(summary.get("passing") or 0)
    pass_pct = round(100 * passing / max(total, 1))
    cov = snapshot.get("coverage") or {}
    verified_share = float(cov.get("verified_share") or 0.0)

    lines: list[str] = [
        f"# Muster One-Time Audit — {snapshot.get('tenant_name', 'Workspace')}",
        "",
        f"- **Posture:** {pass_pct}% ({passing} of {total} tests conformant)",
        f"- **Breakdown:** {failing} failing · {pending} pending · {passing} passing",
        f"- **Proof strength:** {verified_share:.1f}% verified at app ({cov.get('grants', 0)} access entries)",
        f"- **Scanned at:** {snapshot.get('scanned_at', '')} ({snapshot.get('duration_seconds', 0)}s, mode: {snapshot.get('mode', 'live')})",
        "",
    ]

    failing_tests = [t for t in (snapshot.get("tests") or []) if t.get("status") == "failing"]
    if failing_tests:
        lines.append(f"## Failing tests ({len(failing_tests)})")
        lines.append("")
        lines.append("| ID | Test | Integration | Kind | Affected | Status |")
        lines.append("| :--- | :--- | :--- | :--- | ---: | :--- |")
        for idx, t in enumerate(failing_tests):
            dur = _format_duration(t.get("overdue_minutes"))
            status_lbl = f"Failing for {dur}" if dur else "Failing"
            kind_lbl = "Access" if t.get("category") == "access" else "Risk"
            disp_id = str(t.get("display_id") or format_test_id(int(t.get("test_number") or (idx + 1))))
            lines.append(
                f"| `{disp_id}` | {t.get('title', '')} | {t.get('app_label', '')} | {kind_lbl} | "
                f"{t.get('affected_count', 0)} | {status_lbl} |"
            )
        lines.append("")
    else:
        lines.append("All verification tests passed.")
        lines.append("")

    return "\n".join(lines)


_REPORT_CSS = """\
:root {
  --white: #ffffff;
  --black: #000000;
  --gray-25: #fcfcfd;
  --gray-50: #f9fafb;
  --gray-100: #f5f6f8;
  --gray-200: #f2f4f7;
  --gray-250: #f0f1f4;
  --gray-300: #e4e7ec;
  --gray-350: #c7cdd8;
  --gray-400: #b9c0cc;
  --gray-450: #98a2b3;
  --gray-500: #667085;
  --gray-600: #475467;
  --gray-700: #344054;
  --gray-800: #1e293b;
  --gray-850: #1a2234;
  --gray-900: #101828;
  --gray-950: #0b1120;

  --indigo-50: #eef2ff;
  --indigo-100: #e0e4fd;
  --indigo-200: #b4bdfb;
  --indigo-300: #a5b4fc;
  --indigo-400: #818cf8;
  --indigo-500: #6366f1;
  --indigo-600: #4f46e5;
  --indigo-700: #4338ca;
  --indigo-800: #3730a3;
  --indigo-900: #312e81;

  --green-50: #ecfdf3;
  --green-200: #a6f4c5;
  --green-300: #6ce9a6;
  --green-400: #32d583;
  --green-500: #12b76a;
  --green-700: #067647;

  --red-50: #fef3f2;
  --red-200: #fecdca;
  --red-300: #fda29b;
  --red-500: #f04438;
  --red-700: #b42318;

  --amber-50: #fffaeb;
  --amber-200: #fedf89;
  --amber-300: #fec84b;
  --amber-500: #f79009;
  --amber-700: #b54708;

  --purple-50: #f4f3ff;
  --purple-200: #d9d6fe;
  --purple-300: #c4b5fd;
  --purple-700: #6941c6;

  --mono: ui-monospace, "Cascadia Code", Consolas, monospace;
  --sans: -apple-system, "Segoe UI", Inter, Roboto, sans-serif;

  --text-xs: 11px;
  --text-sm: 12px;
  --text-base: 14px;
  --text-md: 16px;
  --text-lg: 20px;

  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-5: 20px;
  --space-6: 24px;

  --radius-control: 6px;
  --radius-btn: 8px;
  --radius-card: 12px;
  --radius-pill: 999px;
}

:root, [data-theme="light"] {
  color-scheme: light;
  --bg: var(--gray-100);
  --panel: var(--white);
  --surface-2: var(--gray-25);
  --band-bg: var(--gray-200);
  --line: var(--gray-300);
  --line-soft: var(--gray-250);
  --line-strong: var(--gray-350);
  --line-heavy: var(--gray-400);
  --ink: var(--gray-900);
  --ink-2: var(--gray-700);
  --muted: var(--gray-500);
  --brand: var(--indigo-600);
  --brand-ink: var(--indigo-800);
  --brand-soft: var(--indigo-50);
  --brand-strong: var(--indigo-700);
  --on-brand: var(--white);
  --ok: var(--green-700);
  --ok-bg: var(--green-50);
  --ok-line: var(--green-200);
  --drift: var(--red-700);
  --drift-bg: var(--red-50);
  --drift-line: var(--red-200);
  --warn: var(--amber-700);
  --warn-bg: var(--amber-50);
  --warn-line: var(--amber-200);
  --unk: var(--purple-700);
  --unk-bg: var(--purple-50);
  --unk-line: var(--purple-200);
  --neutral-bg: var(--gray-200);
  --seq-1: var(--indigo-100);
  --seq-2: var(--indigo-200);
  --seq-3: var(--indigo-400);
  --seq-4: var(--indigo-600);
  --seq-5: var(--indigo-900);
  --shade-06: rgba(16, 24, 40, 0.06);
  --shade-24: rgba(16, 24, 40, 0.24);
  --glow-18: rgba(255, 255, 255, 0.18);
}

[data-theme="dark"] {
  color-scheme: dark;
  --bg: var(--gray-950);
  --panel: var(--gray-900);
  --surface-2: var(--gray-850);
  --band-bg: var(--gray-800);
  --line: #273244;
  --line-soft: var(--gray-800);
  --line-strong: #374151;
  --line-heavy: #4b5563;
  --ink: var(--gray-50);
  --ink-2: var(--gray-200);
  --muted: var(--gray-450);
  --brand: var(--indigo-400);
  --brand-ink: var(--indigo-200);
  --brand-soft: rgba(99, 102, 241, 0.18);
  --brand-strong: var(--indigo-300);
  --on-brand: var(--gray-950);
  --ok: var(--green-300);
  --ok-bg: rgba(18, 183, 106, 0.16);
  --ok-line: rgba(108, 233, 166, 0.35);
  --drift: var(--red-300);
  --drift-bg: rgba(240, 68, 56, 0.16);
  --drift-line: rgba(253, 162, 155, 0.35);
  --warn: var(--amber-300);
  --warn-bg: rgba(247, 144, 9, 0.16);
  --warn-line: rgba(254, 200, 75, 0.35);
  --unk: var(--purple-300);
  --unk-bg: rgba(158, 119, 237, 0.16);
  --unk-line: rgba(196, 181, 253, 0.35);
  --neutral-bg: var(--gray-800);
  --seq-1: var(--gray-700);
  --seq-2: var(--indigo-900);
  --seq-3: var(--indigo-600);
  --seq-4: var(--indigo-400);
  --seq-5: var(--indigo-200);
  --shade-06: rgba(0, 0, 0, 0.18);
  --shade-24: rgba(0, 0, 0, 0.52);
  --glow-18: rgba(255, 255, 255, 0.12);
}

* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; min-height: 100%; }
body {
  background: var(--bg);
  color: var(--ink);
  font: var(--text-base)/1.5 var(--sans);
  -webkit-font-smoothing: antialiased;
}
button, input { font: inherit; color: inherit; }
:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }

.page {
  max-width: 1280px;
  margin: 0 auto;
  padding: var(--space-6) var(--space-6) 48px;
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  margin-bottom: var(--space-5);
}
.brand-group { display: flex; align-items: center; gap: 12px; }
.brand-title { font-size: var(--text-lg); font-weight: 700; letter-spacing: -0.02em; margin: 0; }
.brand-meta { font-size: var(--text-sm); color: var(--muted); display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mode-tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--brand-soft);
  color: var(--brand-ink);
  font-size: var(--text-xs);
  font-weight: 600;
}

.topbar-actions { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.seg {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: var(--radius-btn);
  background: var(--neutral-bg);
  border: 1px solid var(--line);
}
.seg-btn {
  border: 0;
  background: transparent;
  color: var(--ink-2);
  padding: 4px 10px;
  border-radius: var(--radius-control);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
}
.seg-btn[aria-pressed="true"] {
  background: var(--panel);
  color: var(--ink);
  box-shadow: 0 1px 2px var(--shade-06);
}
.btn {
  border: 1px solid var(--line-strong);
  background: var(--panel);
  color: var(--ink);
  padding: 6px 12px;
  border-radius: var(--radius-btn);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
}
.btn:hover { border-color: var(--brand); color: var(--brand-ink); }

/* Unified Posture Hero: C1 Soft Indigo (Light) + C2 Elevated Slate (Dark) */
.pm-c-hero {
  margin-bottom: var(--space-4);
  border-radius: var(--radius-card);
  padding: 18px 20px;
  background: linear-gradient(
    135deg,
    color-mix(in srgb, var(--indigo-100) 72%, var(--gray-100)) 0%,
    color-mix(in srgb, var(--indigo-50) 82%, var(--white)) 55%,
    var(--gray-50) 100%
  );
  border: 1px solid color-mix(in srgb, var(--indigo-300) 58%, var(--line));
  box-shadow: 0 1px 3px var(--shade-06);
  color: var(--ink);
}
[data-theme="dark"] .pm-c-hero {
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--gray-700) 55%, var(--gray-800)) 0%,
    var(--gray-800) 100%
  );
  border-color: var(--line-heavy);
  box-shadow: inset 0 1px 0 var(--glow-18), 0 6px 18px var(--shade-24);
}
.pm-c-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
}
.pm-c-title-block { display: flex; flex-direction: column; gap: 4px; }
.pm-c-eyebrow {
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--brand-strong);
}
[data-theme="dark"] .pm-c-eyebrow { color: var(--gray-350); }
.pm-c-headline {
  display: flex;
  align-items: baseline;
  gap: var(--space-2);
  font-size: 30px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.1;
}
.pm-c-headline-sub { font-size: var(--text-base); font-weight: 500; color: var(--ink-2); }
.pm-c-pods {
  display: grid;
  grid-template-columns: repeat(3, minmax(160px, 1fr));
  gap: 10px;
  flex: 1;
  max-width: 690px;
}
.pm-c-pod {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  padding: 11px 14px;
  border-radius: var(--radius-btn);
  border: 1px solid var(--line);
  background: var(--panel);
  box-shadow: 0 1px 2px var(--shade-06);
  color: var(--ink);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.12s, transform 0.12s, opacity 0.12s, box-shadow 0.12s;
}
[data-theme="dark"] .pm-c-pod {
  background: color-mix(in srgb, var(--gray-950) 68%, var(--gray-900));
  border-color: color-mix(in srgb, var(--gray-400) 22%, var(--line));
}
.pm-c-pod:hover { border-color: var(--line-strong); transform: translateY(-1px); }
.pm-c-pod.sel-bad { background: var(--drift-bg); border-color: var(--red-500); box-shadow: 0 0 0 1.5px var(--red-500); }
[data-theme="dark"] .pm-c-pod.sel-bad { background: color-mix(in srgb, var(--red-500) 20%, var(--gray-950)); border-color: var(--red-300); box-shadow: 0 0 0 1.5px var(--red-300); }
.pm-c-pod.sel-warn { background: var(--warn-bg); border-color: var(--amber-500); box-shadow: 0 0 0 1.5px var(--amber-500); }
[data-theme="dark"] .pm-c-pod.sel-warn { background: color-mix(in srgb, var(--amber-500) 24%, var(--gray-950)); border-color: var(--amber-300); box-shadow: 0 0 0 1.5px var(--amber-300); }
.pm-c-pod.sel-ok { background: var(--ok-bg); border-color: var(--green-500); box-shadow: 0 0 0 1.5px var(--green-500); }
[data-theme="dark"] .pm-c-pod.sel-ok { background: color-mix(in srgb, var(--green-500) 20%, var(--gray-950)); border-color: var(--green-300); box-shadow: 0 0 0 1.5px var(--green-300); }
.pm-c-pod.dim { opacity: 0.72; }
.pm-c-pod.dim:hover { opacity: 0.98; }
.pm-c-pod-head { display: flex; align-items: center; justify-content: space-between; width: 100%; gap: var(--space-2); }
.pm-c-pod-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--ink-2);
}
.pm-dot { display: inline-block; width: 8px; height: 8px; border-radius: var(--radius-pill); flex-shrink: 0; }
.pm-dot-bad { background: var(--red-500); }
.pm-dot-warn { background: var(--amber-500); }
.pm-dot-ok { background: var(--green-500); }
.pm-c-num { font-size: 26px; font-weight: 800; line-height: 1.1; font-variant-numeric: tabular-nums; }
.pm-c-num-bad { color: var(--drift); }
.pm-c-num-warn { color: color-mix(in srgb, var(--amber-500) 72%, var(--amber-700)); }
[data-theme="dark"] .pm-c-num-warn { color: var(--amber-300); }
.pm-c-num-ok { color: var(--ok); }
.pm-c-pod-sub { font-size: var(--text-xs); color: var(--muted); }
.pm-c-active-chip {
  font-size: var(--text-xs);
  font-weight: 700;
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  background: var(--panel);
  color: var(--ink);
  border: 1px solid var(--line);
  display: none;
}
.pm-c-pod.sel-bad .pm-c-active-chip,
.pm-c-pod.sel-warn .pm-c-active-chip,
.pm-c-pod.sel-ok .pm-c-active-chip { display: inline-block; }
.pm-c-reset {
  display: none;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--line-strong);
  background: var(--panel);
  color: var(--ink-2);
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
}
.pm-c-reset.visible { display: inline-flex; }
.pm-c-reset:hover { border-color: var(--brand); color: var(--brand-ink); }
.pm-c-track {
  display: flex;
  height: 8px;
  gap: 3px;
  border-radius: var(--radius-pill);
  overflow: hidden;
  margin-top: 14px;
  background: color-mix(in srgb, var(--indigo-200) 38%, var(--line-soft));
}
[data-theme="dark"] .pm-c-track { background: var(--gray-950); }
.pm-rail-seg-bad { background: var(--red-500); }
.pm-rail-seg-warn { background: var(--amber-500); }
.pm-rail-seg-ok { background: var(--green-500); }
.pm-rail-dim { opacity: 0.25; }

/* Card & Toolbar */
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  margin-bottom: var(--space-4);
  overflow: hidden;
}
.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.card-title { font-size: var(--text-md); font-weight: 700; margin: 0; }
.card-sub { font-size: var(--text-sm); color: var(--muted); }
.count {
  margin-left: auto;
  font-size: var(--text-xs);
  font-weight: 700;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  background: var(--neutral-bg);
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}

.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--line-soft);
  flex-wrap: wrap;
}
.search-wrap {
  position: relative;
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 220px;
}
.search-icon {
  position: absolute;
  left: 10px;
  color: var(--muted);
  pointer-events: none;
  font-size: var(--text-sm);
}
.search-input {
  width: 100%;
  padding: 6px 30px 6px 28px;
  border-radius: var(--radius-btn);
  border: 1px solid var(--line-strong);
  background: var(--surface-2);
  color: var(--ink);
  font-size: var(--text-sm);
}
input[type="search"]::-webkit-search-cancel-button {
  -webkit-appearance: none;
  appearance: none;
}
.search-clear {
  position: absolute;
  right: 6px;
  border: 0;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  padding: 2px 6px;
  display: none;
}
.search-clear.visible { display: inline-block; }
.filter-pills { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: var(--radius-btn);
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
}
.filter-btn[aria-pressed="true"] {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--brand-ink);
}
.link-btn {
  border: 0;
  background: transparent;
  color: var(--brand-strong);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  padding: 4px 6px;
}
.link-btn:hover { text-decoration: underline; }
.link-btn[hidden] { display: none; }

/* Option 1: Banded Header + Continuous 4px Status Spine + Inter-Test Gap */
.tests-grid-head {
  display: grid;
  grid-template-columns: minmax(0, 2.5fr) minmax(145px, 1.05fr) 78px minmax(140px, 1.05fr) minmax(115px, 0.8fr);
  gap: 12px;
  align-items: center;
  padding: 10px 16px 10px 20px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--line);
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--muted);
}
.tests-list {
  display: flex;
  flex-direction: column;
  background: var(--bg);
}
.test-unit {
  background: var(--panel);
  border-bottom: 1px solid var(--line);
  border-left: 4px solid var(--line-heavy);
  transition: margin 0.12s, border-color 0.12s, box-shadow 0.12s;
}
.test-unit[hidden] { display: none; }
.test-unit.is-open {
  margin: 10px 10px;
  border: 1px solid var(--line-strong);
  border-left-width: 4px;
  border-radius: var(--radius-btn);
  box-shadow: 0 2px 6px var(--shade-06);
  overflow: hidden;
}
.test-unit[data-status="failing"] { border-left-color: var(--red-500); }
.test-unit[data-status="pending"] { border-left-color: var(--amber-500); }
.test-unit[data-status="passing"] { border-left-color: var(--green-500); }
.test-unit[data-status="not_provable"] { border-left-color: var(--purple-700); }
.test-unit[data-status="deactivated"] { border-left-color: var(--line-heavy); }
.test-unit-head {
  display: grid;
  grid-template-columns: minmax(0, 2.5fr) minmax(145px, 1.05fr) 78px minmax(140px, 1.05fr) minmax(115px, 0.8fr);
  gap: 12px;
  align-items: center;
  padding: 12px 16px;
  background: var(--band-bg);
  cursor: pointer;
  transition: filter 0.1s;
}
.test-unit-head:hover { filter: brightness(0.98); }
[data-theme="dark"] .test-unit-head:hover { filter: brightness(1.06); }
.test-unit.is-open .test-unit-head {
  border-bottom: 1px solid var(--line);
}
.test-unit-title-col { min-width: 0; }
.row-toggle {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--ink);
  font-size: 14.5px;
  font-weight: 700;
  line-height: 1.3;
  text-align: left;
  cursor: pointer;
}
.row-toggle:hover { color: var(--brand-strong); }
.test-idx {
  font-family: var(--mono);
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--muted);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 4px;
  padding: 1px 5px;
  flex-shrink: 0;
}
.chev {
  display: inline-block;
  width: 12px;
  color: var(--muted);
  transition: transform 0.15s;
  flex-shrink: 0;
}
.row-toggle[aria-expanded="true"] .chev { transform: rotate(90deg); }

.test-unit-body {
  background: var(--panel);
  padding: 14px 18px 18px;
}
.test-unit-body[hidden] { display: none; }

.table-wrap { overflow-x: auto; }
.table { width: 100%; border-collapse: collapse; font-size: var(--text-sm); }
.table th {
  text-align: left;
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--muted);
  padding: 10px 14px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--line);
  white-space: nowrap;
}
.table td {
  padding: 10px 14px;
  border-bottom: 1px solid var(--line-soft);
  vertical-align: middle;
}

.cell-title { font-weight: 600; color: var(--ink); }
.cell-sub { font-size: var(--text-xs); color: var(--muted); margin-top: 3px; line-height: 1.4; }
.muted { color: var(--muted); font-size: var(--text-sm); }
.nowrap { white-space: nowrap; }
.mono-sm { font-family: var(--mono); font-size: var(--text-xs); }
.tag {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: var(--radius-control);
  background: var(--panel);
  color: var(--ink-2);
  border: 1px solid var(--line);
  font-size: var(--text-xs);
  font-weight: 600;
  white-space: nowrap;
}
.tool-cell { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; font-size: var(--text-sm); }
.tool-icon { display: inline-flex; width: 16px; height: 16px; flex-shrink: 0; }
.tool-icon svg { width: 100%; height: 100%; }

.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  font-weight: 600;
  border: 1px solid transparent;
  white-space: nowrap;
}
.pill-dot { width: 6px; height: 6px; border-radius: var(--radius-pill); background: currentColor; }
.pill.ok { background: var(--ok-bg); color: var(--ok); border-color: var(--ok-line); }
.pill.bad { background: var(--drift-bg); color: var(--drift); border-color: var(--drift-line); }
.pill.warn { background: var(--warn-bg); color: var(--warn); border-color: var(--warn-line); }
.pill.unk { background: var(--unk-bg); color: var(--unk); border-color: var(--unk-line); }
.pill.neutral { background: var(--neutral-bg); color: var(--ink-2); border-color: var(--line); }

.detail-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); margin-bottom: var(--space-3); }
.detail-grid.single { grid-template-columns: 1fr; }
.detail-box { background: var(--surface-2); border: 1px solid var(--line); border-radius: var(--radius-btn); padding: 12px 14px; min-width: 0; }
.detail-box p { margin: 4px 0 0; font-size: var(--text-sm); color: var(--ink-2); }
.detail-kicker {
  font-size: var(--text-xs);
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
  margin-bottom: 6px;
}
.fix-list { margin: 4px 0 0; padding-left: 18px; color: var(--ink-2); font-size: var(--text-sm); }
.fix-list li { margin-bottom: 4px; }
.detail-members { margin-top: var(--space-3); }
.sub-table-wrap { border: 1px solid var(--line); border-radius: var(--radius-btn); background: var(--panel); }
.sub-table th { padding: 8px 12px; }
.sub-table td { padding: 8px 12px; }
.res-link { color: var(--brand-strong); font-family: var(--mono); font-size: var(--text-xs); text-decoration: none; }
.res-link:hover { text-decoration: underline; }

/* Proof Strength */
.card-body { padding: 16px 18px; }
.cov-bar {
  display: flex;
  height: 12px;
  border-radius: var(--radius-pill);
  overflow: hidden;
  gap: 2px;
  background: var(--line-soft);
  margin-bottom: 12px;
}
.cov-seg.seq-5 { background: var(--seq-5); }
.cov-seg.seq-4 { background: var(--seq-4); }
.cov-seg.seq-3 { background: var(--seq-3); }
.cov-seg.seq-2 { background: var(--seq-2); }
.cov-seg.seq-1 { background: var(--seq-1); }
.cov-legend { display: flex; gap: 16px; flex-wrap: wrap; font-size: var(--text-xs); color: var(--ink-2); margin-bottom: 14px; }
.cov-legend-item { display: inline-flex; align-items: center; gap: 6px; }
.cov-swatch { width: 10px; height: 10px; border-radius: 3px; border: 1px solid var(--line-strong); }
.cov-swatch.seq-5 { background: var(--seq-5); }
.cov-swatch.seq-4 { background: var(--seq-4); }
.cov-swatch.seq-3 { background: var(--seq-3); }
.cov-swatch.seq-2 { background: var(--seq-2); }
.cov-swatch.seq-1 { background: var(--seq-1); }

.backlog-list { display: flex; flex-direction: column; gap: 10px; margin-top: 12px; }
.backlog-item {
  border: 1px solid var(--line);
  border-radius: var(--radius-btn);
  padding: 12px 14px;
  background: var(--surface-2);
}
.backlog-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 4px; }
.backlog-apps { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.backlog-next { font-size: var(--text-sm); color: var(--ink-2); margin-top: 4px; }

.empty-state {
  text-align: center;
  padding: 28px 16px;
  color: var(--muted);
  font-size: var(--text-sm);
  background: var(--panel);
}
.empty-state[hidden] { display: none; }
.footer {
  margin-top: var(--space-5);
  font-size: var(--text-xs);
  color: var(--muted);
  display: flex;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

@media (max-width: 1024px) {
  .page { padding: var(--space-4) var(--space-4) 36px; }
  .pm-c-pods { grid-template-columns: 1fr; max-width: none; }
  .tests-grid-head { display: none; }
  .test-unit-head {
    grid-template-columns: 1fr auto;
    gap: 8px;
  }
  .detail-grid { grid-template-columns: 1fr; }
}

@media print {
  [data-theme="dark"] {
    color-scheme: light;
    --bg: #f5f6f8;
    --panel: #ffffff;
    --surface-2: #f9fafb;
    --band-bg: #f2f4f7;
    --line: #e4e7ec;
    --line-soft: #f0f1f4;
    --line-strong: #c7cdd8;
    --line-heavy: #b9c0cc;
    --ink: #101828;
    --ink-2: #344054;
    --muted: #667085;
    --brand: #4f46e5;
    --brand-ink: #3730a3;
    --brand-soft: #eef2ff;
    --brand-strong: #4338ca;
    --ok: #067647;
    --ok-bg: #ecfdf3;
    --ok-line: #a6f4c5;
    --drift: #b42318;
    --drift-bg: #fef3f2;
    --drift-line: #fecdca;
    --warn: #b54708;
    --warn-bg: #fffaeb;
    --warn-line: #fedf89;
    --unk: #6941c6;
    --unk-bg: #f4f3ff;
    --unk-line: #d9d6fe;
    --neutral-bg: #f2f4f7;
    --seq-1: #e0e4fd;
    --seq-2: #b4bdfb;
    --seq-3: #818cf8;
    --seq-4: #4f46e5;
    --seq-5: #312e81;
  }
  [data-theme="dark"] .pm-c-hero {
    background: #eef2ff;
    border-color: #a5b4fc;
    box-shadow: none;
  }
  [data-theme="dark"] .pm-c-pod {
    background: #ffffff;
    border-color: #e4e7ec;
  }
  [data-theme="dark"] .pm-c-eyebrow { color: #4338ca; }
  [data-theme="dark"] .pm-c-num-warn { color: #b54708; }

  html, body, .pm-c-hero, .pm-c-pod, .pm-dot, .pm-c-track,
  .pm-rail-seg-bad, .pm-rail-seg-warn, .pm-rail-seg-ok,
  .pill, .cov-bar, .cov-seg, .cov-swatch, .mode-tag, .tag,
  .test-unit, .test-unit-head, .test-idx, .tests-list {
    -webkit-print-color-adjust: exact !important;
    print-color-adjust: exact !important;
  }

  .topbar-actions, .toolbar, .pm-c-reset, .chev, .screen-only { display: none !important; }
  body { background: #fff; color: #101828; font-size: 11px; }
  .page { max-width: none !important; padding: 0 !important; }
  .card, .table-wrap, .sub-table-wrap { overflow: visible !important; }
  .card { break-inside: auto !important; page-break-inside: auto !important; box-shadow: none; border-color: #c7cdd8; }
  .pm-c-hero, .detail-grid, .backlog-item, .sub-table tr {
    break-inside: avoid !important;
    page-break-inside: avoid !important;
  }
  .pm-c-hero { padding: 12px 14px; box-shadow: none; }
  .pm-c-top { flex-direction: column; align-items: stretch; gap: 10px; }
  .pm-c-pods { grid-template-columns: repeat(3, minmax(0, 1fr)) !important; max-width: none !important; }

  .tests-grid-head {
    display: grid !important;
    grid-template-columns: 38% 18% 10% 20% 14% !important;
    gap: 0 !important;
    padding: 6px 8px 6px 12px !important;
  }
  .tests-list { background: #ffffff !important; padding: 6px 0 !important; }
  .test-unit {
    overflow: visible !important;
    box-shadow: none !important;
    margin: 0 !important;
  }
  .test-unit[data-status="failing"]:not([hidden]),
  .test-unit[data-status="pending"]:not([hidden]),
  .test-unit[data-status="not_provable"]:not([hidden]) {
    margin: 0 0 12px 0 !important;
    border: 1px solid #c7cdd8 !important;
    border-left-width: 4px !important;
    border-radius: 6px !important;
  }
  .test-unit-head {
    grid-template-columns: 38% 18% 10% 20% 14% !important;
    gap: 0 !important;
    padding: 8px 8px !important;
    background: #f2f4f7 !important;
    border-bottom: 1px solid #d0d5dd !important;
    break-after: avoid !important;
    page-break-after: avoid !important;
  }
  .test-unit-head > * { padding-right: 6px; min-width: 0; overflow-wrap: anywhere; word-break: break-word; }
  .row-toggle { font-size: 12px !important; }
  .test-unit-body { padding: 10px 12px 12px !important; }
  .test-unit[data-status="failing"]:not([hidden]) .test-unit-body,
  .test-unit[data-status="pending"]:not([hidden]) .test-unit-body,
  .test-unit[data-status="not_provable"]:not([hidden]) .test-unit-body {
    display: block !important;
  }
  .detail-kicker { break-after: avoid !important; page-break-after: avoid !important; }

  .table { table-layout: fixed; width: 100% !important; font-size: 11px; }
  .table th, .table td {
    padding: 6px 8px;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .sub-table-users > thead > tr > th:nth-child(1) { width: 25%; }
  .sub-table-users > thead > tr > th:nth-child(2) { width: 11%; }
  .sub-table-users > thead > tr > th:nth-child(3) { width: 15%; }
  .sub-table-users > thead > tr > th:nth-child(4) { width: 29%; }
  .sub-table-users > thead > tr > th:nth-child(5) { width: 20%; }
  .sub-table-resources > thead > tr > th:nth-child(1) { width: 36%; }
  .sub-table-resources > thead > tr > th:nth-child(2) { width: 44%; }
  .sub-table-resources > thead > tr > th:nth-child(3) { width: 20%; }
  .tool-cell, .nowrap, .pill { white-space: normal; }
  .detail-grid { grid-template-columns: 1fr 1fr !important; gap: 10px !important; }
  .detail-grid.single { grid-template-columns: 1fr !important; }
  .detail-box { min-width: 0; padding: 8px 10px; overflow-wrap: anywhere; word-break: break-word; }
  .res-link, .mono-sm { overflow-wrap: anywhere; word-break: break-word; }
}
"""

_REPORT_JS = """\
(function () {
  var root = document.documentElement;
  var THEME_KEY = 'muster-scan-theme';
  var mq = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)');

  function applyTheme(mode) {
    var resolved = mode === 'auto' ? (mq && mq.matches ? 'dark' : 'light') : mode;
    root.setAttribute('data-theme', resolved);
    document.querySelectorAll('[data-theme-btn]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.getAttribute('data-theme-btn') === mode ? 'true' : 'false');
    });
  }

  var saved = 'auto';
  try { saved = localStorage.getItem(THEME_KEY) || 'auto'; } catch (e) {}
  applyTheme(saved);
  if (mq && mq.addEventListener) {
    mq.addEventListener('change', function () {
      var cur = 'auto';
      try { cur = localStorage.getItem(THEME_KEY) || 'auto'; } catch (e) {}
      if (cur === 'auto') applyTheme('auto');
    });
  }

  document.querySelectorAll('[data-theme-btn]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var mode = btn.getAttribute('data-theme-btn') || 'auto';
      try { localStorage.setItem(THEME_KEY, mode); } catch (e) {}
      applyTheme(mode);
    });
  });

  var state = { bucket: 'all', kind: 'all', app: 'all', q: '' };
  var units = Array.prototype.slice.call(document.querySelectorAll('article.test-unit'));
  var totalCount = units.length;
  var countEl = document.getElementById('shown-count');
  var heroHint = document.getElementById('hero-hint');
  var heroReset = document.getElementById('hero-reset');
  var clearBtn = document.getElementById('clear-filters');
  var emptyRow = document.getElementById('empty-row');
  var searchInput = document.getElementById('search-input');
  var searchClear = document.getElementById('search-clear');

  function updateUI() {
    var shown = 0;
    var needle = state.q.trim().toLowerCase();
    units.forEach(function (unit) {
      var status = unit.getAttribute('data-status') || '';
      var kind = unit.getAttribute('data-kind') || '';
      var app = unit.getAttribute('data-app') || '';
      var hay = unit.getAttribute('data-search') || '';
      var okBucket = state.bucket === 'all' || status === state.bucket;
      var okKind = state.kind === 'all' || kind === state.kind;
      var okApp = state.app === 'all' || app === state.app;
      var okSearch = !needle || hay.indexOf(needle) !== -1;
      var visible = okBucket && okKind && okApp && okSearch;
      unit.hidden = !visible;
      if (!visible) {
        unit.classList.remove('is-open');
        var toggleBtn = unit.querySelector('.row-toggle');
        var bodyEl = unit.querySelector('.test-unit-body');
        if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'false');
        if (bodyEl) bodyEl.hidden = true;
      }
      if (visible) shown += 1;
    });

    if (countEl) countEl.textContent = String(shown);
    if (emptyRow) emptyRow.hidden = shown > 0;
    var isFiltered = state.bucket !== 'all' || state.kind !== 'all' || state.app !== 'all' || Boolean(needle);
    if (clearBtn) clearBtn.hidden = !isFiltered;
    if (heroReset) {
      heroReset.textContent = 'Filtered to ' + shown + ' of ' + totalCount + ' · Clear ×';
      heroReset.classList.toggle('visible', isFiltered);
    }
    if (heroHint) heroHint.hidden = isFiltered;
    if (searchClear) searchClear.classList.toggle('visible', Boolean(state.q));

    document.querySelectorAll('[data-pod]').forEach(function (pod) {
      var b = pod.getAttribute('data-pod');
      pod.classList.remove('sel-bad', 'sel-warn', 'sel-ok', 'dim');
      pod.setAttribute('aria-pressed', state.bucket === b ? 'true' : 'false');
      if (state.bucket === b) {
        pod.classList.add(b === 'failing' ? 'sel-bad' : b === 'pending' ? 'sel-warn' : 'sel-ok');
      } else if (state.bucket !== 'all') {
        pod.classList.add('dim');
      }
    });

    document.querySelectorAll('[data-rail]').forEach(function (seg) {
      var b = seg.getAttribute('data-rail');
      seg.classList.toggle('pm-rail-dim', state.bucket !== 'all' && state.bucket !== b);
    });

    document.querySelectorAll('[data-kind-btn]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.getAttribute('data-kind-btn') === state.kind ? 'true' : 'false');
    });
    document.querySelectorAll('[data-app-btn]').forEach(function (btn) {
      btn.setAttribute('aria-pressed', btn.getAttribute('data-app-btn') === state.app ? 'true' : 'false');
    });
  }

  function resetAll() {
    state.bucket = 'all';
    state.kind = 'all';
    state.app = 'all';
    state.q = '';
    if (searchInput) searchInput.value = '';
    updateUI();
  }

  document.querySelectorAll('[data-pod]').forEach(function (pod) {
    pod.addEventListener('click', function () {
      var b = pod.getAttribute('data-pod') || 'all';
      state.bucket = state.bucket === b ? 'all' : b;
      updateUI();
    });
  });

  document.querySelectorAll('[data-kind-btn]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      state.kind = btn.getAttribute('data-kind-btn') || 'all';
      updateUI();
    });
  });

  document.querySelectorAll('[data-app-btn]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var target = btn.getAttribute('data-app-btn') || 'all';
      state.app = state.app === target ? 'all' : target;
      updateUI();
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', function () {
      state.q = searchInput.value || '';
      updateUI();
    });
  }
  if (searchClear) {
    searchClear.addEventListener('click', function () {
      state.q = '';
      if (searchInput) {
        searchInput.value = '';
        searchInput.focus();
      }
      updateUI();
    });
  }
  if (clearBtn) clearBtn.addEventListener('click', resetAll);
  if (heroReset) heroReset.addEventListener('click', resetAll);

  units.forEach(function (unit) {
    var head = unit.querySelector('.test-unit-head');
    var toggleBtn = unit.querySelector('.row-toggle');
    var bodyEl = unit.querySelector('.test-unit-body');
    if (!head || !toggleBtn || !bodyEl) return;
    function toggleUnit() {
      var open = toggleBtn.getAttribute('aria-expanded') === 'true';
      toggleBtn.setAttribute('aria-expanded', open ? 'false' : 'true');
      bodyEl.hidden = open;
      unit.classList.toggle('is-open', !open);
    }
    toggleBtn.addEventListener('click', function (ev) {
      ev.stopPropagation();
      toggleUnit();
    });
    head.addEventListener('click', function (ev) {
      if (ev.target && ev.target.closest && ev.target.closest('a, button')) return;
      toggleUnit();
    });
  });

  var printBtn = document.getElementById('print-btn');
  if (printBtn) {
    printBtn.addEventListener('click', function () { window.print(); });
  }

  updateUI();
})();
"""


def render_html_report(snapshot: dict[str, Any]) -> str:
    """Render a 100% self-contained interactive HTML report for a scan snapshot."""
    summary = snapshot.get("summary") or {}
    tests: list[dict[str, Any]] = list(snapshot.get("tests") or [])
    cov = snapshot.get("coverage") or {}
    counts = snapshot.get("counts") or {}

    total = int(summary.get("total") or len(tests))
    failing = int(summary.get("failing") or 0)
    pending = int(summary.get("pending") or 0)
    passing = int(summary.get("passing") or 0)
    pass_pct = round(100 * passing / max(total, 1))
    stuck_count = sum(
        1
        for t in tests
        if t.get("status") == "failing"
        and t.get("category") == "access"
        and int(t.get("overdue_minutes") or 0) > 0
    )
    failing_sub = (
        f"{stuck_count} past SLA · {failing - stuck_count} immediate risks"
        if 0 < stuck_count < failing
        else "Past SLA or immediate risk"
    )
    verified_share = float(cov.get("verified_share") or 0.0)
    cov_grants = int(cov.get("grants") or 0)
    cov_levels: dict[str, int] = dict(cov.get("levels") or {})

    tenant_name = str(snapshot.get("tenant_name") or "Workspace")
    scanned_at = str(snapshot.get("scanned_at") or "")
    duration_s = snapshot.get("duration_seconds", 0)
    mode_label = "Demo data · Ephemeral scan" if snapshot.get("mode") == "demo" else "One-time ephemeral scan · Read-only"

    app_entries: dict[str, str] = {}
    for t in tests:
        a = str(t.get("app") or "")
        lbl = str(t.get("app_label") or a)
        if a and a not in app_entries:
            app_entries[a] = lbl

    app_filter_html = "".join(
        f'<button type="button" class="filter-btn" data-app-btn="{_esc(a)}" aria-pressed="false">'
        f"{_tool_svg(a, lbl)}<span>{_esc(lbl)}</span></button>"
        for a, lbl in sorted(app_entries.items(), key=lambda kv: kv[1].lower())
    )

    test_units: list[str] = []
    for idx, t in enumerate(tests):
        status = str(t.get("status") or "passing")
        kind = str(t.get("category") or "risk")
        kind_label = "Access" if kind == "access" else "Risk"
        app = str(t.get("app") or "")
        app_label = str(t.get("app_label") or app)
        title = str(t.get("title") or "")
        summary_txt = str(t.get("summary") or "")
        affected = int(t.get("affected_count") or 0)
        evaluated = int(t.get("evaluated_count") or 0)
        unit = str(t.get("evaluated_unit") or "users")
        overdue = t.get("overdue_minutes")

        unit_lbl = _plural_unit(evaluated, unit)
        impact_str = (
            f"{affected} of {evaluated} {unit_lbl}"
            if evaluated > 0 and affected > 0
            else (f"{evaluated} {unit_lbl}" if evaluated > 0 else "—")
        )
        raw_num = t.get("test_number")
        t_num = int(raw_num) if isinstance(raw_num, int) and not isinstance(raw_num, bool) and 1 <= raw_num <= 999_999 else (idx + 1)
        idx_badge = str(t.get("display_id") or format_test_id(t_num))
        id_tokens = test_id_search_tokens(t_num)
        member_search = " ".join(
            f"{m.get('person_name', '')} {m.get('person_email', '')} {m.get('resource', '')} {m.get('detail', '')}"
            for m in (t.get("members") or [])
        )
        search_hay = f"{idx_badge} {id_tokens} {title} {app} {app_label} {kind_label} {summary_txt} {member_search}".lower()
        detail_id = f"test-detail-{idx}"
        sub_html = (
            ""
            if not summary_txt.strip() or summary_txt.strip().lower() == "passing"
            else f'<div class="cell-sub">{_esc(summary_txt)}</div>'
        )

        test_units.append(
            f'<article class="test-unit" data-status="{_esc(status)}" data-kind="{_esc(kind)}" '
            f'data-app="{_esc(app)}" data-search="{_esc(search_hay)}">'
            '<div class="test-unit-head">'
            '<div class="test-unit-title-col">'
            f'<button type="button" class="row-toggle" aria-expanded="false" aria-controls="{detail_id}">'
            f'<span class="chev" aria-hidden="true">▸</span>'
            f'<span class="test-idx">{idx_badge}</span>'
            f"<span>{_esc(title)}</span>"
            "</button>"
            f"{sub_html}"
            "</div>"
            f'<div><span class="tool-cell">{_tool_svg(app, app_label)}<span>{_esc(app_label)}</span></span></div>'
            f'<div><span class="tag">{_esc(kind_label)}</span></div>'
            f"<div>{_status_pill_html(status, overdue)}</div>"
            f'<div class="muted nowrap">{_esc(impact_str)}</div>'
            "</div>"
            f'<div class="test-unit-body" id="{detail_id}" hidden>{_render_test_detail(t)}</div>'
            "</article>"
        )

    track_segs: list[str] = []
    if failing > 0:
        track_segs.append(f'<span class="pm-rail-seg-bad" data-rail="failing" style="flex:{failing}"></span>')
    if pending > 0:
        track_segs.append(f'<span class="pm-rail-seg-warn" data-rail="pending" style="flex:{pending}"></span>')
    if passing > 0:
        track_segs.append(f'<span class="pm-rail-seg-ok" data-rail="passing" style="flex:{passing}"></span>')

    cov_segs: list[str] = []
    cov_legend: list[str] = []
    for key, label, cls in _LEVEL_META:
        cnt = int(cov_levels.get(key) or 0)
        if cnt > 0:
            cov_segs.append(f'<span class="cov-seg {cls}" style="flex:{cnt}" title="{_esc(label)}: {cnt}"></span>')
        cov_legend.append(
            f'<span class="cov-legend-item"><span class="cov-swatch {cls}"></span>'
            f"<span>{_esc(label)}: <strong>{cnt}</strong></span></span>"
        )

    actionable_items: list[dict[str, Any]] = list(cov.get("actionable") or [])
    if actionable_items:
        backlog_cards = []
        for item in actionable_items:
            apps_html = "".join(
                f'<span class="tool-cell">{_tool_svg(a["app"], a["label"])}<span>{_esc(a["label"])}</span></span>'
                for a in (item.get("apps") or [])
            )
            g_cnt = int(item.get("grants") or 0)
            entry_word = "1 access entry" if g_cnt == 1 else f"{g_cnt} access entries"
            backlog_cards.append(
                '<div class="backlog-item">'
                '<div class="backlog-head">'
                f'<span class="cell-title">{_esc(item.get("label", ""))}</span>'
                f'<span class="pill neutral">{_esc(entry_word)}</span>'
                f'<span class="backlog-apps">{apps_html}</span>'
                "</div>"
                f'<div class="cell-sub">{_esc(item.get("explanation", ""))}</div>'
                f'<div class="backlog-next"><strong>Next step:</strong> {_esc(item.get("next_step", ""))}</div>'
                "</div>"
            )
        backlog_html = (
            '<div class="detail-kicker">Actionable improvements</div>'
            f'<div class="backlog-list">{"".join(backlog_cards)}</div>'
        )
    else:
        backlog_html = '<div class="cell-sub">No actionable proof-strength gaps detected.</div>'

    safe_json = (
        json.dumps(snapshot)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )

    return f"""<!doctype html>
<html lang="en" data-theme="light">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Muster One-Time Audit — {_esc(tenant_name)}</title>
  <style>{_REPORT_CSS}</style>
</head>
<body>
  <main class="page">
    <header class="topbar">
      <div class="brand-group">
        {_BRAND_SVG}
        <div>
          <h1 class="brand-title">Muster Verification Report — {_esc(tenant_name)}</h1>
          <div class="brand-meta">
            <span class="mode-tag">{_esc(mode_label)}</span>
            <span>{counts.get("people", 0)} users · {counts.get("access_entries", 0)} access entries · {duration_s}s</span>
          </div>
        </div>
      </div>
      <div class="topbar-actions">
        <div class="seg" role="group" aria-label="Color theme">
          <button type="button" class="seg-btn" data-theme-btn="light" aria-pressed="false">Light</button>
          <button type="button" class="seg-btn" data-theme-btn="dark" aria-pressed="false">Dark</button>
          <button type="button" class="seg-btn" data-theme-btn="auto" aria-pressed="true">Auto</button>
        </div>
        <button type="button" class="btn" id="print-btn">Print / Save PDF</button>
      </div>
    </header>

    <section class="pm-c-hero" role="region" aria-label="Continuous verification posture">
      <div class="pm-c-top">
        <div class="pm-c-title-block">
          <span class="pm-c-eyebrow">Continuous Verification Posture</span>
          <div class="pm-c-headline">
            <span>{pass_pct}%</span>
            <span class="pm-c-headline-sub">{passing} of {total} tests conformant</span>
          </div>
          <div>
            <button type="button" class="pm-c-reset" id="hero-reset"></button>
            <span class="pm-c-pod-sub" id="hero-hint">{verified_share:.1f}% proven by direct app read<span class="screen-only"> · Select any status pod to filter</span></span>
          </div>
        </div>
        <div class="pm-c-pods">
          <button type="button" class="pm-c-pod" data-pod="failing" aria-pressed="false">
            <div class="pm-c-pod-head">
              <span class="pm-c-pod-title"><span class="pm-dot pm-dot-bad"></span>Failing</span>
              <span class="pm-c-active-chip">Active</span>
            </div>
            <div class="pm-c-num pm-c-num-bad">{failing}</div>
            <span class="pm-c-pod-sub">{_esc(failing_sub)}</span>
          </button>
          <button type="button" class="pm-c-pod" data-pod="pending" aria-pressed="false">
            <div class="pm-c-pod-head">
              <span class="pm-c-pod-title"><span class="pm-dot pm-dot-warn"></span>Pending</span>
              <span class="pm-c-active-chip">Active</span>
            </div>
            <div class="pm-c-num pm-c-num-warn">{pending}</div>
            <span class="pm-c-pod-sub">Within SLA window</span>
          </button>
          <button type="button" class="pm-c-pod" data-pod="passing" aria-pressed="false">
            <div class="pm-c-pod-head">
              <span class="pm-c-pod-title"><span class="pm-dot pm-dot-ok"></span>Passing</span>
              <span class="pm-c-active-chip">Active</span>
            </div>
            <div class="pm-c-num pm-c-num-ok">{passing}</div>
            <span class="pm-c-pod-sub">Conformant tests</span>
          </button>
        </div>
      </div>
      <div class="pm-c-track" role="img" aria-label="{failing} failing, {pending} pending, {passing} passing">
        {"".join(track_segs)}
      </div>
    </section>

    <section class="card">
      <div class="card-head">
        <h2 class="card-title">Tests</h2>
        <span class="card-sub screen-only">Click any row to inspect how to fix and which users or resources are affected.</span>
        <span class="count" id="shown-count">{total}</span>
      </div>
      <div class="toolbar">
        <div class="seg" role="group" aria-label="Filter by test kind">
          <button type="button" class="seg-btn" data-kind-btn="all" aria-pressed="true">All</button>
          <button type="button" class="seg-btn" data-kind-btn="access" aria-pressed="false">Access</button>
          <button type="button" class="seg-btn" data-kind-btn="risk" aria-pressed="false">Risk</button>
        </div>
        <div class="filter-pills" role="group" aria-label="Filter by integration">
          {app_filter_html}
        </div>
        <div class="search-wrap">
          <span class="search-icon" aria-hidden="true">⌕</span>
          <input type="search" id="search-input" class="search-input" placeholder="Search by ID, test, or integration…" aria-label="Search tests" />
          <button type="button" id="search-clear" class="search-clear" aria-label="Clear search">×</button>
        </div>
        <button type="button" class="link-btn" id="clear-filters" hidden>Clear filters</button>
      </div>
      <div class="tests-grid-head" aria-hidden="true">
        <div>Test</div>
        <div>Integration</div>
        <div>Kind</div>
        <div>Status</div>
        <div>Evaluated</div>
      </div>
      <div class="tests-list" role="region" aria-label="Verification tests">
        {"".join(test_units)}
        <div id="empty-row" class="empty-state" hidden>No tests match the current filters.</div>
      </div>
    </section>

    <section class="card">
      <div class="card-head">
        <h2 class="card-title">Proof strength</h2>
        <span class="card-sub">How strongly each access entry is verified across connected tools.</span>
        <span class="count">{verified_share:.1f}% verified at app</span>
      </div>
      <div class="card-body">
        <div class="cov-bar" role="img" aria-label="Proof strength distribution across {cov_grants} access entries">
          {"".join(cov_segs)}
        </div>
        <div class="cov-legend">{"".join(cov_legend)}</div>
        {backlog_html}
      </div>
    </section>

    <footer class="footer">
      <span>Generated by Muster ephemeral CLI scan · {_esc(scanned_at)} · Spec: {_esc(snapshot.get("spec_source", ""))}</span>
      <span>Self-contained report · Zero external network requests · No persistent database left behind</span>
    </footer>
  </main>
  <script type="application/json" id="muster-scan-data">{safe_json}</script>
  <script>{_REPORT_JS}</script>
</body>
</html>
"""
