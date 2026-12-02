---
name: ui-blueprint
description: Canonical Muster UI page blueprints, component patterns, status pill rules, and local verification checklist. Read before creating or modifying any frontend component, page, or stylesheet.
---

# Muster UI Blueprints & Component Reference

Always map every screen or feature to one of the **4 canonical blueprints** below. Never invent custom page grids, side rails, orphan sub-pages, or raw HTML controls.

---

## 1. Status & Integration Patterns

### Unified Status Pill (`TestStatusPill`)
- **Passing:** `<TestStatusPill status="passing" />` -> green `Passing`
- **Within SLA (`Pending`):** `<TestStatusPill status="pending" phase="transient" />` -> amber `Pending` (no countdown)
- **Past SLA / Immediate Risk (`Failing`):** `<TestStatusPill status="failing" phase="stuck" overdueMinutes={overdue} />` -> red `Failing for 5h 2m`

### Integration Cell (Always With Logo)
```tsx
<span className="rcp-inline-tool">
  <ToolIcon tool={toolForApp(app)} size={15} />
  <span>{appName(app)}</span>
</span>
```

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
  <div className="card summary-strip" aria-label="Summary">
    {/* 4 or 5 .summary-cell items */}
  </div>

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

### Blueprint C: Full-Width Entity Detail (`Test Detail`)
```tsx
<div className="rcp">
  <nav className="rcp-crumb" aria-label="Breadcrumb">{/* Crumb */}</nav>

  <header className="rcp-head">
    <div className="rcp-title-row">
      <h1 className="rcp-title">{title}</h1>
      <div className="rcp-actions">{/* Retest now, Acknowledge, Assign, Activate/Deactivate, More */}</div>
    </div>
    <div className="rcp-meta">
      <TestStatusPill phase={phase} status={status} overdueMinutes={overdueMinutes} />
      <span className="rcp-fact tool-cell">
        <ToolIcon tool={toolForApp(app)} size={15} />
        <span>{appName(app)}</span>
      </span>
      {/* Owner + Tickets only; no Baseline, SLA, Scope, or Chain */}
    </div>
  </header>

  <Tabs value={section} onValueChange={(next) => next && setSection(next)}>
    <TabsList className="tabbar" aria-label="Sections">
      <TabsTab value="results" className="tabbar-item">Results</TabsTab>
      <TabsTab value="evidence" className="tabbar-item">Evidence</TabsTab>
      <TabsTab value="history" className="tabbar-item">History</TabsTab>
    </TabsList>
    <TabsPanel value="results" className="rcp-panel">{/* Status card + 5-col Evaluated users */}</TabsPanel>
    <TabsPanel value="evidence" className="rcp-panel">{/* Rule logic card + 1-row-per-run Run evidence */}</TabsPanel>
    <TabsPanel value="history" className="rcp-panel">{/* 30-day SLA strip + user SLA outcomes */}</TabsPanel>
  </Tabs>
</div>
```

---

## 3. Pre-Completion Local Verification Checklist (0 CI Minutes)

Before ending your turn after any frontend edit, run locally:
1. `node .agents/hooks/check-design.mjs`
2. `node frontend/scripts/check-css.mjs` (in Core)
3. `npm --prefix frontend run typecheck` (when `frontend/node_modules` is present)
4. Visually verify desktop (`1440px`) and tablet (`1024px`) in both Light and Dark themes when modifying layouts.
