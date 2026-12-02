// URLs for the dashboard (design critique, Next 5). Small and dependency-free:
// the app has a fixed set of pages, so the History API is enough.
//
//   the pages: see "M8: six pages" below
//   ?grant=<id>                          the access drawer, on any page
//   ?risk=<id>                           the same drawer for a risk (M1)
//   ?person=<id>                         findings filtered to a person
//
// URLs hold ids only: never names or emails.

import { useCallback, useEffect, useState } from 'react'
import type { MouseEvent } from 'react'
import { findSettingsTabByPath } from './extensions'
import type { Product } from './types'

export const BASE = (import.meta.env.BASE_URL ?? '/ui/').replace(/\/+$/, '')
/** App and panels re-read the URL when this event fires (after pushState). */
export const NAVIGATE_EVENT = 'bw:navigate'

// M8: six pages. The internal page ids stay (each panel is a view), and each
// view has one URL: a page path plus, for some views, a query parameter.
//
//   /ui/home                         Home (the overview, the setup steps first)
//   /ui/issues[?lifecycle=leavers]   Issues: Breaks and Risks; Active, Movers, Leavers
//   /ui/issues/rc/<id>               one issue
//   /ui/people[?show=moved|left]     People; /ui/people/<id> opens the person
//   /ui/access                       Access (grants), with its lifecycle filter
//   /ui/reports[?show=proof]         Reports: Audit pack, Proof strength
//   /ui/setup                        the setup steps
//   /ui/settings/<connections|baselines|routing|checks|users>
//
// Old URLs (/ui/<baseline|leavers>/<page>, old settings names) still open the
// same view: normalizeLegacyUrl() rewrites them once.
const PAGES = [
  'overview', 'findings', 'grants', 'coverage', 'people',
  'leaver-findings', 'connectors', 'baselines', 'setup', 'api-tokens', 'finding-types',
] as const
export type RoutePage = (typeof PAGES)[number]

/** Each view: its path segment(s) and the query that selects it. */
const VIEW: Record<RoutePage, { path: string; query?: Record<string, string> }> = {
  overview: { path: 'home' },
  findings: { path: 'tests' },
  'leaver-findings': { path: 'tests', query: { lifecycle: 'leavers' } },
  grants: { path: 'access' },
  people: { path: 'people' },
  coverage: { path: 'reports' },
  setup: { path: 'setup' },
  connectors: { path: 'settings/integrations' },
  baselines: { path: 'settings/baselines' },
  'finding-types': { path: 'settings/checks' },
  'api-tokens': { path: 'settings/api-tokens' },
}

/** The query keys that select a view (set or cleared when the view changes). */
export const VIEW_KEYS = ['show', 'lifecycle'] as const

export interface Route {
  /** Kept for callers; there is one product (M12). */
  product: Product | null
  page: RoutePage | null
  /** An open issue. */
  rc: string | null
  /** The person in the pane. */
  personId: string | null
  /** A check's own page (Settings > Checks). */
  typeId?: string | null
  /** A commercial Settings tab registered via extensions.ts. */
  commercialTab?: string | null
}

const EMPTY: Route = { product: null, page: null, rc: null, personId: null, typeId: null, commercialTab: null }

function parts(pathname: string): string[] {
  const rest =
    BASE && (pathname === BASE || pathname.startsWith(`${BASE}/`))
      ? pathname.slice(BASE.length)
      : pathname
  return rest.split('/').filter(Boolean).map((p) => {
    try {
      return decodeURIComponent(p)
    } catch {
      return p
    }
  })
}

const LEGACY_SETTINGS: Record<string, RoutePage> = {
  integrations: 'connectors', connectors: 'connectors', connections: 'connectors', baselines: 'baselines',
  'finding-types': 'finding-types', checks: 'finding-types', 'api-tokens': 'api-tokens',
}
const LEGACY_SEGMENT: Record<string, RoutePage> = { retained: 'leaver-findings' }

export function parseRoute(pathname: string, search: string = window.location.search): Route {
  const p = parts(pathname)
  const q = new URLSearchParams(search)
  if (p[0] === 'settings') {
    const ext = p[1] ? findSettingsTabByPath(`settings/${p[1]}`) : null
    if (ext) return { ...EMPTY, page: 'connectors', commercialTab: ext.id }
    const page = LEGACY_SETTINGS[p[1] ?? ''] ?? 'connectors'
    if (page === 'finding-types' && !p[2]) return { ...EMPTY, page: 'findings' }
    return { ...EMPTY, page, typeId: page === 'finding-types' ? (p[2] ?? null) : null }
  }
  switch (p[0]) {
    case 'home':
      return { ...EMPTY, page: 'overview' }
    case 'tests':
    case 'issues': {
      const page: RoutePage = q.get('lifecycle') === 'leavers' ? 'leaver-findings' : 'findings'
      return { ...EMPTY, page, rc: p[1] === 'rc' ? (p[2] ?? null) : null }
    }
    case 'people':
    case 'movers':
    case 'exits':
      return {
        ...EMPTY,
        page: 'people',
        personId: p[0] === 'people' ? (p[1] ?? null) : null,
      }
    case 'access':
      return { ...EMPTY, page: 'grants' }
    case 'reports':
      return { ...EMPTY, page: 'coverage' }
    case 'setup':
      return { ...EMPTY, page: 'setup' }
  }
  // Old URLs: /ui/<baseline|leavers>/<page>[/rc/<id>|/<person id>].
  if (p[0] !== 'baseline' && p[0] !== 'leavers') return EMPTY
  const raw = p[1] ? (LEGACY_SEGMENT[p[1]] ?? p[1]) : null
  const page = raw && (PAGES as readonly string[]).includes(raw) ? (raw as RoutePage) : null
  return {
    product: p[0],
    page: page ?? (p[0] === 'leavers' ? 'people' : 'overview'),
    rc: (page === 'findings' || page === 'leaver-findings') && p[2] === 'rc' ? (p[3] ?? null) : null,
    personId: page === 'people' ? (p[2] ?? null) : null,
  }
}

/** True for a URL in the old form (it is rewritten once at start). */
export function isLegacyUrl(pathname: string): boolean {
  const p = parts(pathname)
  if (p[0] === 'baseline' || p[0] === 'leavers' || p[0] === 'movers' || p[0] === 'exits') return true
  return p[0] === 'settings' && ['connectors', 'finding-types'].includes(p[1] ?? '')
}

/** The URL of a view. `product` is kept for callers and no longer changes the URL (M12). */
export function buildPath(
  _product: Product | null,
  page: RoutePage,
  rc?: string | null,
  personId?: string | null,
  typeId?: string | null,
): string {
  const view = VIEW[page]
  let path = `${BASE}/${view.path}`
  if (page === 'finding-types' && typeId) path += `/${encodeURIComponent(typeId)}`
  if (rc && (page === 'findings' || page === 'leaver-findings')) path += `/rc/${encodeURIComponent(rc)}`
  if (personId && page === 'people') path += `/${encodeURIComponent(personId)}`
  const query = view.query && !rc ? new URLSearchParams(view.query).toString() : ''
  return path + (query ? `?${query}` : '')
}

export function buildCommercialPath(tabPath: string): string {
  const normalized = tabPath.replace(/^\/+|\/+$/g, '')
  return normalized.startsWith('settings/') ? `${BASE}/${normalized}` : `${BASE}/settings/${normalized}`
}

/** The query that selects a view ({} for the page's own view). */
export function viewQuery(page: RoutePage): Record<string, string> {
  return VIEW[page].query ?? {}
}

/** Rewrite an old URL to its new form once, keeping its other query parameters. */
export function normalizeLegacyUrl(): void {
  const { pathname, search } = window.location
  if (!isLegacyUrl(pathname)) return
  const route = parseRoute(pathname, search)
  if (!route.page) return
  const target = buildPath(null, route.page, route.rc, route.personId, route.typeId)
  const [path, query] = target.split('?')
  const params = new URLSearchParams(search)
  const firstPart = parts(pathname)[0]
  if (firstPart === 'movers' && !params.has('show')) params.set('show', 'moved')
  if (firstPart === 'exits' && !params.has('show')) params.set('show', 'left')
  for (const [k, v] of new URLSearchParams(query ?? '')) params.set(k, v)
  const next = params.toString()
  window.history.replaceState(window.history.state, '', path + (next ? `?${next}` : ''))
}

export function inApp(go: () => void) {
  return (event: MouseEvent) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    go()
  }
}

/**
 * One query parameter as state (a page filter). Writes replace the history
 * entry (a filter change is not a new page); the default value is not
 * written, so URLs stay short.
 */
export function useUrlParam(name: string, fallback: string): [string, (value: string) => void] {
  const read = useCallback(
    () => new URLSearchParams(window.location.search).get(name) ?? fallback,
    [name, fallback],
  )
  const [value, setValue] = useState(read)

  useEffect(() => {
    const sync = () => setValue(read())
    window.addEventListener('popstate', sync)
    window.addEventListener(NAVIGATE_EVENT, sync)
    return () => {
      window.removeEventListener('popstate', sync)
      window.removeEventListener(NAVIGATE_EVENT, sync)
    }
  }, [read])

  const update = useCallback(
    (next: string) => {
      setValue(next)
      const params = new URLSearchParams(window.location.search)
      if (next === fallback) params.delete(name)
      else params.set(name, next)
      const search = params.toString()
      const nextUrl = window.location.pathname + (search ? `?${search}` : '')
      if (nextUrl !== window.location.pathname + window.location.search) {
        window.history.replaceState(window.history.state, '', nextUrl)
        window.dispatchEvent(new Event(NAVIGATE_EVENT))
      }
    },
    [name, fallback],
  )
  return [value, update]
}
