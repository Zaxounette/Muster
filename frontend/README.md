# Muster dashboard

React 19 + Vite + TypeScript dashboard for the Muster API. It is a
read-mostly client: the only writes are finding workflow actions
(acknowledge, mute, reopen), baseline/connector settings, and a manual reconcile.

Interactive components are built on [UI SDK](https://github.com/vercel-labs/ui)
(`@ui-sdk/core` + `@ui-sdk/react`, beta): Tabs, SegmentedControl, Select, Input,
Dialog, Drawer, Toast and Timeline. Styling is plain CSS in `src/styles.css`;
parts take `className` and expose `data-*` state attributes. Two beta gaps are
patched locally and noted in code: Escape/outside-press dismissal for a
controlled, triggerless Dialog/Drawer. See [CONTRIBUTING.md](../CONTRIBUTING.md)
before contributing UI changes.

The grant trace is a Timeline flow (`components/FlowTrace.tsx`): hops in order
with a marker per tool, spine segments colored by hop status, the break point
marked `aria-current="step"` with a "broke here" tag, and a chain strip of tool
logos. When the backend knows a failure stems from an earlier hop
(`Hop.caused_by`), both elements are highlighted — "root cause" on the cause,
"impacted" on the failure — and the spine between them turns solid red.
Favicon-style tool marks live in `components/ToolIcon.tsx` + `src/tools.ts`.

## Develop

```bash
npm install
npm run dev      # http://localhost:5173, proxies /api to http://127.0.0.1:8080
```

Run the backend separately with `uvicorn muster.main:app --port 8080` from
the repository root.

## Build

```bash
npm run build    # tsc -b && vite build -> dist/
```

The production build uses `/ui/` as its base path because FastAPI serves it from
that mount (`MUSTER_FRONTEND_DIR`, default `frontend/dist`). When the directory does
not exist the API still runs and `/` returns a JSON service descriptor.

`npm run lint` runs oxlint and `npm run typecheck` runs `tsc -b`.

## Auth

`MUSTER_API_TOKENS` tokens are accepted as `Authorization: Bearer <token>`. The app
stores the token in `sessionStorage` for the current tab only. A `401` clears it
and shows the token gate again.

API datetimes are naive UTC, so timestamps are normalized with a trailing `Z`
before they reach `Date` (see `src/format.ts`).

## Layout

```
src/
  api.ts          fetch wrapper, bearer token, endpoint functions
  hooks.ts        query hooks with derived loading/cancel behaviour
  format.ts       UTC parsing, relative time, age, title case
  types.ts        API response types
  App.tsx         shell, tabs, auth state, reconcile
  components/     overview, findings, grants, drawer, dialog, gates
  styles.css      design tokens and layout
```
