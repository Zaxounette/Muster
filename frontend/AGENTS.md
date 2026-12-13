# Muster Frontend Design & Layout Governance

Every frontend change MUST conform to the Glossary, Canonical Page Blueprints, Component Primitives, and Token Rules below. Custom page layouts, ad-hoc status chips, and unstyled CSS classes are prohibited.

## 1. Canonical UI Glossary & Routing Rules

| Concept | Required UI Term | Banned UI Terms |
| :--- | :--- | :--- |
| Continuous verification rules | `Tests` / `Test` | `Checks`, `Rules` (as page noun), `Root causes` |
| Access verification failures | `Access` (kind) / `Failing` (status) | `Breaks`, `Drifts` |
| Expected / observed entitlements | `Access` / `Resource` | `Grants` (in user-facing labels) |
| Evaluated directory people | `Users` / `People` | `Subjects`, `Principals` |
| User lifecycle stages | `Active` / `Leaver` (filter: `All`, `Active`, `Leavers`) | `Mover`, `Movers`, `Config` (on user rows) |
| Conformant state | `Passing` (`tone="ok"`) | `Conformant`, `OK`, `Healthy` |
| Drift inside effective SLA window | `Pending` (`tone="warn"`, **no countdown**) | `Failing` (inside SLA), `Syncing`, `In progress`, `22m left` |
| Breach past SLA or 0-SLA risk | `Failing for Xh Ym` (`tone="bad"`) | Separate `Past the SLA` + `Age` columns |
| Integration display | `<ToolIcon>` + `6px` gap + human name (`Google Cloud (GCP)`, `Okta`) | Raw IDs (`gcp`, `idp`, `demo_data`), `"Demo data"` in `Reported by`, or text without logo |

### Root Routing & Global Shell Rules
- **No `/ui` prefix:** All product routes live at the root (`/tests`, `/tests/rc/:id`, `/people`, `/access`, `/integrations`, `/reports`, `/setup`, `/settings/*`). Legacy `/ui/*`, `/settings/integrations`, and `/settings/slas` URLs normalize/redirect cleanly to their canonical paths.
- **No `Home` dashboard:** `/` and `/home` redirect to `/tests`. `AppSidebar` displays five primary pillars (`Tests | People | Access | Integrations | Reports`), plus a conditional `Finish setup` (`X of Y`) progress card at the top **only** while required setup steps remain open.
- **Prominent Theme Switch:** `AppSidebar` footer renders a compact `Light | Dark | Auto` `SegmentedControl` right above `Account` (collapsing to a single cycle button below `1199px`). Never bury theme selection exclusively inside `AccountDrawer`.
- **No Raw Tenant UUIDs:** Never display internal tenant UUIDs (`7f3c8e20-...`) in the sidebar, page headers, or `AccountDrawer`.

## 2. Four Canonical Page Blueprints (No Custom Layouts)

Read `.agents/skills/ui-blueprint/SKILL.md` for copy-pasteable JSX skeletons before building or editing a view.

### Blueprint A — Posture & Coverage Report (`Reports`)
- Structure: `.page-head` -> `.card` sections with `Chart | Table` `SegmentedControl` and consistent horizontal card padding.

### Blueprint B — Directory / Index Table (`Tests`, `People`, `Access`, `Settings` lists)
- Structure: `<PostureHero>` (`C1` Soft Indigo surface in Light theme + `C2` Neutral Slate Deck in Dark theme; uniform default pod backgrounds across `Failing`, `Pending`, and `Passing` that tint only when selected as an active filter; warm golden-amber `Pending` dot, count, and track segment; one-click `Clear ×` pill when filtered) -> single `.card` with `.card-head` + `.toolbar` (`FilterMenu` + `InputGroup.search-field` with `InputClear.search-clear` + `Clear filters`) -> `.table-wrap` -> semantic `<table>`.
- **`People` Table (`4` Columns):** `User | Lifecycle | Accounts | Status`. `User` displays only user name and email (`no email` fallback). `Lifecycle` renders the green `Active` pill (`tone="ok"`) for active directory users, or the exception pill (`Offboarding`, `Offboarded`, `On leave`, `Upcoming`, `Not managed by <IdP>`). Always show `<ToolIcon>` on both active and inactive accounts, with a duplicate count badge (`×2`) when a user holds multiple accounts in one app. `Status` renders a single-line `<TestStatusPill>` with no stacked `N issues` subtitle.
- Never include a standalone `Age` or `Time taken` column when `<TestStatusPill>` already communicates SLA status.

### Blueprint C — Full-Width Entity Detail / Editor View (`Test Detail`, `Baseline Editor`)
- **Zero sub-pages & zero narrow inline table forms:**
  - `Test Detail` (`/tests/rc/:id`) uses full width across `@ui-sdk/react/tabs` (`Results`, `Evidence`, `History`), with `<h1>` matching `/tests`, `.rcp-meta` showing `<TestStatusPill>` + `Last synced` with inline retest + `Owner` + `<ToolIcon>` + single-scenario `Grace period` link (on `Access` tests, pointing to `/settings/grace-periods?focus=<key>&from=<group_id>`; omitted on `0m` `Risk` tests) + `Tickets` (no `Baseline`, `Scope`, `Chain`, or `.incident-banner`), 5-column `Evaluated users` (`User | Lifecycle | Baseline | Resource | Status`), and 3-column `Inspected resources` (`Resource | Detail | Status`).
  - `Baseline Editor` (`/settings/baselines/new` and `/settings/baselines/:id`) uses a centered `860px` single-column Sentence Flow layout with a `← Baselines` breadcrumb: `/settings/baselines/new` opens the Stage 1 Guided Starter (`Discovered from <IdP>`, starter patterns, `+ Start from scratch`, `Paste YAML block…`), and Stage 2 stacks Baseline ID + `Visual | YAML` `SegmentedControl`, `Who matches` (with integrated Value Combobox), `Expected access` (progressive `gcp` fields, zero proof-depth pills), Action Bar, and unified `Preview` card (3-KPI strip, expandable matched users, `Next Sync` `X users impacted`, `Reason (Required)`, and `Save` CTA; never expand an inline `<tr>` editor inside `<table>` and never use a sticky right sidebar).
- **`Resource` Cell Rule (All Rows):** Every row (`Failing`, `Pending`, and `Passing`) MUST render two consistent lines:
  1. Line 1: Short resource identifier only (no project prefix or prose paragraph), linked (`fin-analysts ↗`) to the exact vendor object URL **only** when valid for that object type.
  2. Line 2: Accurate, concise `resource_type` (`IAM binding`, `OAuth grant`, `External member`, `Service account key`, `API token`, `Directory group`, etc.).

### Blueprint D — Context Drawer (`GrantDrawer`, `PersonDrawer`, `ConnectorDrawer`, `AccountDrawer`)
- `500px` right-hand sheet (`DrawerClose` `×` button MUST always dismiss the drawer, alongside `Escape` and backdrop clicks).
- `PersonDrawer` omits any top `Open issues` button (and `?person=` `RawFindingsView` is retired); instead, each failed access or risk row links directly to its `/tests/rc/:id` detail view, and its `Access` table uses `Resource | Status` with `<ToolIcon>` + `<TestStatusPill>` so `500px` sheets never overflow horizontally.

## 3. Approved Primitives & Styling Rules
- **UI SDK Primitives Only:** Use `Tabs`, `SegmentedControl`, `Menu`, `InputGroup` + `InputClear`, `FormSelect`, `FilterMenu`, `FormDialog`, `PersonPicker`, and `StatusPill` / `TestStatusPill`.
- **Strictly Banned:** Native `<select>`, `window.confirm`, `window.alert`, `window.prompt`, retired `.chip`, hardcoded hex/rgb/hsl colors in CSS or TSX, `!important` outside `prefers-reduced-motion`, static spacing/color inline `style={{}}`, and undeclared CSS class names.
