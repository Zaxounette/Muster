// URLs for the dashboard. Small and dependency-free: the app has a fixed set
// of pages at root (/), so the History API is enough.
//
//   /tests[?lifecycle=leavers]           Tests (default landing page)
//   /tests/rc/<id>                       Test detail
//   /people[?show=moved|left]            People; /people/<id> opens the drawer
//   /access                              Access (grants)
//   /reports[?show=proof]                Reports
//   /setup                               Setup checklist
//   /integrations                        Integrations
//   /settings/grace-periods              Settings > Grace Period Settings
//   /settings/baselines                  Settings > Baselines
//   /settings/baselines/new              Baseline editor (new)
//   /settings/baselines/<id>             Baseline editor (existing)
//   /settings/api-tokens                 Settings > API tokens
//   /settings/<commercial-tab>           Commercial Settings tabs
//   ?grant=<id> | ?risk=<id>             Access/risk drawer on any page
//
// Legacy URLs (/ui/*, /, /home, /issues, /baseline/*, /leavers/*) normalize
// cleanly to their root equivalents. URLs hold ids only: never names or emails.

import { useCallback, useEffect, useState } from 'react'
import type { MouseEvent } from 'react'
import { findSettingsTabByPath } from './extensions'
import type { Product } from './types'

export const BASE = (import.meta.env.BASE_URL ?? '/').replace(/\/+$/, '')
/** App and panels re-read the URL when this event fires (after pushState). */
export const NAVIGATE_EVENT = 'bw:navigate'

const PAGES = [
  'findings', 'grants', 'coverage', 'people',
  'leaver-findings', 'connectors', 'grace-periods', 'baselines', 'setup', 'api-tokens', 'finding-types',
] as const
export type RoutePage = (typeof PAGES)[number]

/** Each view: its root path segment(s) and the query that selects it. */
const VIEW: Record<RoutePage, { path: string; query?: Record<string, string> }> = {
  findings: { path: 'tests' },
  'leaver-findings': { path: 'tests', query: { lifecycle: 'leavers' } },
  grants: { path: 'access' },
  people: { path: 'people' },
  coverage: { path: 'reports' },
  setup: { path: 'setup' },
  connectors: { path: 'integrations' },
  'grace-periods': { path: 'settings/grace-periods' },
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
  /** An open test detail (/tests/rc/<id>). */
  rc: string | null
  /** The person in the drawer (/people/<id>). */
  personId: string | null
  /** A check's own page (legacy Settings > Checks). */
  typeId?: string | null
  /** A dedicated full-width BaselineEditor target ('new' or baseline id). */
  baselineEditId?: string | null
  /** A commercial Settings tab registered via extensions.ts. */
  commercialTab?: string | null
}

const EMPTY: Route = {
  product: null,
  page: null,
  rc: null,
  personId: null,
  typeId: null,
  baselineEditId: null,
  commercialTab: null,
}

function stripLegacyPrefix(pathname: string): string {
  let rest =
    BASE && (pathname === BASE || pathname.startsWith(`${BASE}/`))
      ? pathname.slice(BASE.length)
      : pathname
  if (rest === '/ui' || rest.startsWith('/ui/')) {
    rest = rest.slice('/ui'.length)
  }
  return rest
}

function parts(pathname: string): string[] {
  return stripLegacyPrefix(pathname)
    .split('/')
    .filter(Boolean)
    .map((p) => {
      try {
        return decodeURIComponent(p)
      } catch {
        return p
      }
    })
}

const LEGACY_SETTINGS: Record<string, RoutePage> = {
  integrations: 'connectors',
  connectors: 'connectors',
  connections: 'connectors',
  'grace-periods': 'grace-periods',
  slas: 'grace-periods',
  baselines: 'baselines',
  'finding-types': 'finding-types',
  checks: 'finding-types',
  'api-tokens': 'api-tokens',
}
const LEGACY_SEGMENT: Record<string, RoutePage> = {
  retained: 'leaver-findings',
  overview: 'findings',
}

export function parseRoute(pathname: string, search: string = window.location.search): Route {
  const p = parts(pathname)
  const q = new URLSearchParams(search)
  if (p.length === 0) {
    return { ...EMPTY, page: 'findings' }
  }
  if (p[0] === 'settings') {
    if (p[1] === 'grace-periods' || p[1] === 'slas') {
      return { ...EMPTY, page: 'grace-periods' }
    }
    const ext = p[1] ? findSettingsTabByPath(`settings/${p[1]}`) : null
    if (ext) return { ...EMPTY, page: 'grace-periods', commercialTab: ext.id }
    const page = LEGACY_SETTINGS[p[1] ?? ''] ?? 'grace-periods'
    if (page === 'finding-types' && !p[2]) return { ...EMPTY, page: 'findings' }
    if (page === 'baselines') {
      return { ...EMPTY, page: 'baselines', baselineEditId: p[2] ?? null }
    }
    return { ...EMPTY, page, typeId: page === 'finding-types' ? (p[2] ?? null) : null }
  }
  switch (p[0]) {
    case 'home':
    case 'overview':
      return { ...EMPTY, page: 'findings' }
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
    case 'integrations':
      return { ...EMPTY, page: 'connectors' }
    case 'reports':
      return { ...EMPTY, page: 'coverage' }
    case 'setup':
      return { ...EMPTY, page: 'setup' }
  }
  // Old URLs: /<baseline|leavers>/<page>[/rc/<id>|/<person id>].
  if (p[0] !== 'baseline' && p[0] !== 'leavers') return EMPTY
  const raw = p[1] ? (LEGACY_SEGMENT[p[1]] ?? p[1]) : null
  const page = raw && (PAGES as readonly string[]).includes(raw) ? (raw as RoutePage) : null
  return {
    ...EMPTY,
    product: p[0],
    page: page ?? (p[0] === 'leavers' ? 'people' : 'findings'),
    rc: (page === 'findings' || page === 'leaver-findings') && p[2] === 'rc' ? (p[3] ?? null) : null,
    personId: page === 'people' ? (p[2] ?? null) : null,
  }
}

/** True for a URL in an old or retired form (rewritten once at start). */
export function isLegacyUrl(pathname: string): boolean {
  if (pathname === '/ui' || pathname.startsWith('/ui/')) return true
  const p = parts(pathname)
  if (p.length === 0) return true
  if (
    p[0] === 'home' ||
    p[0] === 'overview' ||
    p[0] === 'issues' ||
    p[0] === 'baseline' ||
    p[0] === 'leavers' ||
    p[0] === 'movers' ||
    p[0] === 'exits'
  ) {
    return true
  }
  return (
    p[0] === 'settings' &&
    ['integrations', 'connectors', 'connections', 'finding-types', 'slas'].includes(p[1] ?? '')
  )
}

/** The root URL of a view. `product` is kept for callers and no longer changes the URL (M12). */
export function buildPath(
  _product: Product | null,
  page: RoutePage,
  rc?: string | null,
  personId?: string | null,
  typeId?: string | null,
  baselineEditId?: string | null,
): string {
  const view = VIEW[page]
  let path = `${BASE}/${view.path}`
  if (page === 'finding-types' && typeId) path += `/${encodeURIComponent(typeId)}`
  if (page === 'baselines' && baselineEditId) path += `/${encodeURIComponent(baselineEditId)}`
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

/** Rewrite an old/retired URL to its root form once, keeping its other query parameters. */
export function normalizeLegacyUrl(): void {
  const { pathname, search } = window.location
  if (!isLegacyUrl(pathname)) return
  const route = parseRoute(pathname, search)
  if (!route.page) return
  const target = buildPath(null, route.page, route.rc, route.personId, route.typeId, route.baselineEditId)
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
