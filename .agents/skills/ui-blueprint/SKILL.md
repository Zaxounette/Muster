---
name: ui-blueprint
description: Canonical Muster UI page blueprints, component patterns, status pill rules, and local verification checklist. Read before creating or modifying any frontend component, page, or stylesheet.
---

# Muster UI Blueprints & Component Reference

Always map every screen or feature to one of the **4 canonical blueprints** below. Never invent custom page grids, side rails, inline `<tr>` table forms, or raw HTML controls. All product URLs live at root (`/tests`, `/people`, `/access`, `/reports`, `/setup`, `/settings/*`) without `/ui`.

---

## 1. Status, Posture Hero & Integration Patterns

### Unified Status Pill (`TestStatusPill`)
- **Passing:** `<TestStatusPill status="passing" />` -> green `Passing`
- **Within SLA (`Pending`):** `<TestStatusPill status="pending" phase="transient" />` -> amber `Pending` (no countdown)
- **Past SLA / Immediate Risk (`Failing`):** `<TestStatusPill status="failing" phase="stuck" overdueMinutes={overdue} />` -> red `Failing for 5h 2m`

### Unified Posture Hero (`<PostureHero>`)
- Used at the top of `Tests`, `People`, and `Access`.
- **Light theme surface (`C1`):** Soft indigo wash (`--indigo-100` / `--indigo-50` mix) with crisp `--panel` white pods.
- **Dark theme surface (`C2`):** Neutral elevated slate deck (`--gray-700` / `--gray-800` mix, `--line-heavy` border) with recessed dark pods.
- **Pod parity:** All three pods (`Failing`, `Pending`, `Passing`) share the exact same neutral surface by default; a pod tints (`--drift-bg`, `--warn-bg`, `--ok-bg`) **only** when selected as an active filter.
- **Amber `Pending` accents:** `Pending` indicator dot (`--amber-500`), count (`color-mix(in srgb, var(--amber-500) 72%, var(--amber-700))` in Light; `--amber-300` in Dark), and bottom track segment (`--amber-500`) use warm golden amber.

### Integration Cell (Always With Logo)
```tsx
<span className="tool-cell">
  <ToolIcon tool={toolForApp(app)} size={16} label />
  <span>{appName(app)}</span>
</span>
```

### Permanent 6-Digit Numeric Test IDs (`001` / `DDD-DDD`)
- Every test has a permanent, deterministic integer ID (`1..999999`) rendered inside `<span className="test-id">` (never prefixed with `#`):
  - `1..999`: 3 digits only (`001`, `042`, `999` — never `000-001`).
  - `1000..999999`: two 3-digit blocks joined by ASCII hyphen-minus `-` (`001-000`, `125-698` — never em-dash or en-dash).
- Canonical test URLs use `/tests/rc/001` and `/tests/rc/125-698`, while `/tests` search matches all variants (`001`, `000001`, `000-001`, `000 001`, `125-698`, `125 698`, `125698`).
- Test descriptions (`summary` / `what_happened`) must always stay generic (resource-free and count-free); resource-specific observations belong strictly inside each test's affected list.

### Two-Line `Resource` Cell (Consistent Across Failing, Pending, and Passing Rows)
```tsx
<td>
  <div className="cell-title mono-sm">
    {resourceHref ? (
      <a className="rcp-res-link" href={resourceHref} target="_blank" rel="noreferrer noopener">
        {resourceName} ↗
      </a>
    ) : (
      resourceName
    )}
  </div>
  <div className="list-sub">{resourceType}</div>
</td>
```

---

## 2. Blueprint Skeletons

### Blueprint B: Directory / Index Table (`Tests`, `People`, `Access`)
```tsx
<>
  <PostureHero
    total={summary.total}
    shownCount={shown.length}
    failing={summary.failing}
    stuck={stuckCount}
    pending={pendingCount}
    passing={summary.passing}
    activeBucket={activeBucket}
    onSelectBucket={onSelectBucket}
  />

  <section className="card">
    <div className="card-head">
      <h2 className="card-title">Tests</h2>
      <span className="card-sub">Plain-English subtitle.</span>
      <span className="count">{rows.length}</span>
    </div>

    <div className="toolbar">
      <FilterMenu label="Status" options={statusOptions} selected={statusMenu} onChange={onStatusChange} />
      <InputGroup className="field grow search-field">
        <span aria-hidden="true">⌕</span>
        <Input type="search" value={q} onValueChange={setQ} placeholder="Search…" aria-label="Search" />
        {q && <InputClear className="search-clear" aria-label="Clear search" onClick={() => setQ('')}>×</InputClear>}
      </InputGroup>
      {hasCustomFilters && (
        <button type="button" className="link-btn" onClick={clearAllFilters}>
          Clear filters
        </button>
      )}
    </div>

    <div className="table-wrap">
      <table className="table">{/* thead + tbody */}</table>
    </div>
  </section>
</>
```

### Blueprint C: Full-Width Entity Detail / Editor (`Test Detail`, `Baseline Editor`)
```tsx
<div className="rcp">
  <nav className="rcp-crumb" aria-label="Breadcrumb">{/* ← Tests or ← Baselines */}</nav>

  <header className="rcp-head">
    <div className="rcp-title-row">
      <h1 className="rcp-title">{title}</h1>
      <div className="rcp-actions">{/* Contextual primary/secondary actions */}</div>
    </div>
    <div className="rcp-meta">
      <TestStatusPill phase={phase} status={status} overdueMinutes={overdueMinutes} />
      <span className="rcp-fact tool-cell">
        <ToolIcon tool={toolForApp(app)} size={15} />
        <span>{appName(app)}</span>
      </span>
    </div>
  </header>

  {/* Tabs for Test Detail (Results | Evidence | History), or centered 860px single-column Sentence Flow (Stage 1 Starter -> Stage 2 Visual/YAML Editor + Action Bar + Preview card) for Baseline Editor */}
</div>
```

---

## 3. Pre-Completion Local Verification Checklist (0 CI Minutes)

Before ending your turn after any frontend edit, run locally:
1. `node .agents/hooks/check-design.mjs`
2. `node frontend/scripts/check-css.mjs` (in Core)
3. `npm --prefix frontend run typecheck` (when `frontend/node_modules` is present)
4. Visually verify desktop (`1440px`) and tablet (`1024px`) in both Light and Dark themes when modifying layouts.
