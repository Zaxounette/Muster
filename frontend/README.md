# Muster Dashboard

React 19 + Vite + TypeScript frontend for the Muster API. It is a read-mostly
client: writes are limited to issue workflow actions (acknowledge, waive,
reopen), baseline and integration settings, and manual syncs.

Interactive components use [UI SDK](https://github.com/vercel-labs/ui)
(`@ui-sdk/core` + `@ui-sdk/react`, beta): Tabs, SegmentedControl, Select, Input,
Dialog, Drawer, Toast, and Timeline. Styling uses plain CSS in `src/styles.css`
and `src/styles/`, with `className` and `data-*` state attributes. Two beta gaps
are patched locally and noted in code (Escape and outside-press dismissal for
controlled, triggerless Dialog/Drawer). See
[CONTRIBUTING.md](../CONTRIBUTING.md) before contributing UI changes.

The access trace renders as a Timeline flow (`components/FlowTrace.tsx`): hops
in order with a marker per tool, spine segments colored by hop status, the break
point marked `aria-current="step"` with a `"broke here"` tag, and a strip of
tool icons (`components/ToolIcon.tsx` + `src/tools.ts`). When the backend links
a failure to an earlier hop (`Hop.caused_by`), both hops are highlighted
(`"root cause"` and `"impacted"`) with a solid red spine between them.

## Develop

Requires Node.js 20.19+ or 22.12+ (CI runs on Node 25).

```bash
npm install
npm run dev      # http://localhost:5173, proxies /api to http://127.0.0.1:8080
```

Start the backend separately from the repository root:

```bash
MUSTER_ENV=dev MUSTER_ALLOW_OPEN_API=true MUSTER_CONNECTORS=demo_data uvicorn muster.main:app --port 8080
```

## Build and Verify

```bash
npm run typecheck  # tsc -b
npm run lint       # oxlint && node scripts/check-css.mjs
npm run build      # tsc -b && vite build -> dist/
```

The production build uses `/ui/` as its base path because FastAPI serves it from
that mount (`MUSTER_FRONTEND_DIR`, default `frontend/dist`). If the directory is
absent, the API still runs and `/` returns a JSON service descriptor.

## Auth and Timestamps

Muster supports two browser authentication mechanisms, both handled in
`src/api/client.ts`:

- **Team mode (`MUSTER_AUTH_MODE=team`)**: signing in via `/api/v1/auth/login`
  sets an `HttpOnly` session cookie (sent automatically with
  `credentials: 'include'`) and a readable `muster_csrf` cookie. For every
  state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`), the client reads
  `muster_csrf` and sends it back in the `X-CSRF-Token` header (double-submit
  CSRF protection).
- **Bearer API tokens (`MUSTER_API_TOKENS`)**: tokens entered on the sign-in
  screen are sent as `Authorization: Bearer <token>` and stored in
  `sessionStorage` for the current tab only.

Any `401` response clears the stored token, dispatches `muster:unauthorized`,
and returns you to the sign-in screen.

API datetimes are naive UTC, so `src/format.ts` normalizes timestamps with a
trailing `Z` before passing them to `Date`.

## Layout

```
src/
  api/            modular API clients
  api.ts          fetch wrapper, bearer token, and re-exports
  hooks.ts        query hooks with derived loading/cancel behavior
  format.ts       UTC parsing, relative time, age, title case
  types/          modular API response types
  types.ts        shared API response type re-exports
  App.tsx         shell, tabs, auth state, manual sync
  components/     overview, tests, issues, access, drawers, dialogs
  styles/         component and page stylesheets
  styles.css      design tokens and base layout
```
