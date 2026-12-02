# Muster Frontend Design & Layout Governance

Every frontend change MUST conform to the Glossary, Canonical Page Blueprints, Component Primitives, and Token Rules below. Custom page layouts, ad-hoc status chips, and unstyled CSS classes are prohibited.

## 1. Canonical UI Glossary

| Concept | Required UI Term | Banned UI Terms |
| :--- | :--- | :--- |
| Continuous verification rules | `Tests` / `Test` | `Checks`, `Rules` (as page noun), `Root causes` |
| Access verification failures | `Access` (kind) / `Failing` (status) | `Breaks`, `Drifts` |
| Expected / observed entitlements | `Access` / `Resource` | `Grants` (in user-facing labels) |
| Evaluated directory people | `Users` / `People` | `Subjects`, `Principals` |
| Conformant state | `Passing` (`tone="ok"`) | `Conformant`, `OK`, `Healthy` |
| Drift inside effective SLA window | `Pending` (`tone="warn"`, **no countdown**) | `Failing` (inside SLA), `Syncing`, `In progress`, `22m left` |
| Breach past SLA or 0-SLA risk | `Failing for Xh Ym` (`tone="bad"`) | Separate `Past the SLA` + `Age` columns |
| Integration display | `<ToolIcon>` + human name (`Google Cloud (GCP)`, `Okta`) | Raw IDs (`gcp`, `idp`, `workspace`) or text without logo |

## 2. Four Canonical Page Blueprints (No Custom Layouts)

Read `.agents/skills/ui-blueprint/SKILL.md` for copy-pasteable JSX skeletons before building or editing a view.

### Blueprint A — Dashboard View (`Home`, `Reports`)
- Structure: `.page-head` -> executive `.kpis` / triage `.card` -> full-width `.card` sections.
- `Home` executive posture stays binary (`Passing` / `Failing`): `Pending` items inside their SLA window never count as `Failing` on `Home`.

### Blueprint B — Directory / Index Table (`Tests`, `People`, `Access`, `Settings` lists)
- Structure: optional 4- or 5-cell `.summary-strip` -> single `.card` with `.card-head` + `.toolbar` (`FilterMenu` + `InputGroup.search-field` with `InputClear.search-clear` + `Clear filters`) -> `.table-wrap` -> semantic `<table>`.
- Never include a standalone `Age` column when `<TestStatusPill>` already displays `Failing for Xh Ym`.

### Blueprint C — Full-Width Entity Detail View (`Test Detail`)
- **Zero sub-pages & zero side rails:** Never create orphan detail pages (such as `FindingTypePage`) or `1/3`-width right-hand metadata rails. All test information lives on one full-width page across `@ui-sdk/react/tabs` (`Results`, `Evidence`, `History`).
- **Header (`.rcp-head`):**
  - `<h1>` renders the test title only (no duplicate `28px` `<ToolIcon>` in `<h1>`).
  - `.rcp-actions` renders `Retest now`, `Acknowledge`, `Assign`, `Activate`/`Deactivate`, and `More` — **never** a generic overarching vendor console button.
  - `.rcp-meta` renders on one clean line: `<TestStatusPill>` + `<ToolIcon size={15} /> {appName(app)}` + `Owner` + `Tickets`. Never render `Baseline`, `Past the SLA`, `SLA`, `Scope`, or `Chain` in `.rcp-meta`.
- **`Results` Tab:**
  - Top status card: `What happened` + `How to fix` only (or calm `Pending` / `Passing` / `Deactivated` summary). Never render `Observed state and proof` or `Show raw event` on `Results`.
  - `Evaluated users` table: `SegmentedControl` (`All`, `Failing`, `Pending`, `Passing`) + search + **5 columns**: `User | Lifecycle | Baseline | Resource | Status`.
  - **`Resource` Cell Rule (All Rows):** Every row (`Failing`, `Pending`, and `Passing`) MUST render two consistent lines:
    1. Line 1: Resource name only (no project prefix in the label), linked (`fin-analysts ↗`) to the exact vendor object URL when available.
    2. Line 2: Consistent `resource_type` (`IAM binding`, `Federation pool`, `Directory group`, `Workspace group`, etc.).
- **`Evidence` Tab:**
  - Card 1 (`Rule logic`): Plain-language description, metadata `<dl>` (`Kind`, `Integration` with `<ToolIcon>`, `Minimum SLA floor`, `Effective SLAs`, `Test ID` — no `Where in the chain`), and **all** matching baseline definitions for the integration.
  - Card 2 (`Run evidence`): 1-row-per-run table (`Run time | Cadence | Result | Evaluated | Summary`). Selecting any past run row updates `Selected run evidence` below with that run's exact step reads and raw payloads.
- **`History` Tab:**
  - 30-day `SLA met` / `SLA missed` / `Unmonitored` strip (zero duration numbers) + per-user SLA outcome table.

### Blueprint D — Context Drawer (`GrantDrawer`, `PersonDrawer`, `ConnectorDrawer`, `AccountDrawer`)
- `500px` right-hand sheet used when clicking a user or integration row to inspect the per-user failure chain without losing table scroll state.

## 3. Approved Primitives & Styling Rules
- **UI SDK Primitives Only:** Use `Tabs`, `SegmentedControl`, `Menu`, `InputGroup` + `InputClear`, `FormSelect`, `FilterMenu`, `FormDialog`, `PersonPicker`, and `StatusPill` / `TestStatusPill`.
- **Strictly Banned:** Native `<select>`, `window.confirm`, `window.alert`, `window.prompt`, retired `.chip`, hardcoded hex/rgb/hsl colors in CSS or TSX, `!important` outside `prefers-reduced-motion`, static spacing/color inline `style={{}}`, and undeclared CSS class names.
