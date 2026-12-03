import { isRiskKey, riskIdOf } from './subject'
import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage, isAbortError } from './api'
import { setIdpName } from './idp'
import type {
  FindingFilters,
  FindingsResponse,
  GrantDetail,
  GrantFilters,
  GrantsResponse,
  Overview,
  Product,
  SetupState,
  UnifiedTestsResponse,
} from './types'

export interface QueryState<T> {
  data: T | null
  error: string | null
  loading: boolean
  reload: () => void
}

interface Result<T> {
  key: string
  data: T | null
  error: string | null
}

function useQuery<T>(
  loader: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
  enabled = true,
): QueryState<T> {
  const [nonce, setNonce] = useState(0)
  const [result, setResult] = useState<Result<T> | null>(null)
  const key = `${JSON.stringify(deps)}#${nonce}`

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    loader(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ key, data, error: null })
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted && !isAbortError(error)) {
          setResult((previous) => ({
            key,
            data: previous?.data ?? null,
            error: errorMessage(error),
          }))
        }
      })
    return () => {
      controller.abort()
    }
  }, [loader, key, enabled])

  const reload = useCallback(() => setNonce((value) => value + 1), [])

  // A result belongs to a specific loader/nonce pair. Anything else is stale,
  // so loading is derived instead of being set synchronously from the effect.
  const loading = enabled && result?.key !== key

  return {
    data: result?.data ?? null,
    error: loading ? null : (result?.error ?? null),
    loading,
    reload,
  }
}

export function useOverview(
  version: number,
  product: Product = 'baseline',
  enabled = true,
): QueryState<Overview> {
  const load = useCallback((signal: AbortSignal) => api.overview(product, signal), [product])
  return useQuery(load, [version, product], enabled)
}

export function useTestsSummary(
  version: number,
  enabled = true,
): QueryState<UnifiedTestsResponse['summary']> {
  const load = useCallback(
    async (signal: AbortSignal) => {
      const response = await api.tests({ lifecycle: 'all' }, signal)
      return response.summary
    },
    [],
  )
  return useQuery(load, [version], enabled)
}

export function useFindings(
  filters: FindingFilters,
  version: number,
): QueryState<FindingsResponse> {
  const { status, severity, kind, app, product = 'baseline', person, mine = false, issues = 'breaks', lifecycle = 'all' } = filters
  const load = useCallback(
    (signal: AbortSignal) =>
      api.findings(
        {
          status,
          severity: severity === 'all' ? undefined : severity,
          kind: kind === 'all' ? undefined : kind,
          app: app === 'all' ? undefined : app,
          product,
          person,
          mine: mine ? 'true' : undefined,
          issues,
          lifecycle,
        },
        signal,
      ),
    [status, severity, kind, app, product, person, mine, issues, lifecycle],
  )
  return useQuery(load, [status, severity, kind, app, product, person, mine, issues, lifecycle, version])
}

export function useGrants(
  filters: GrantFilters,
  version: number,
): QueryState<GrantsResponse> {
  const { app, result, q, lifecycle = 'active' } = filters
  const load = useCallback(
    (signal: AbortSignal) =>
      api.grants(
        {
          app: app === 'all' ? undefined : app,
          result: result === 'all' ? undefined : result,
          q: q.trim() || undefined,
          limit: 500,
          // M8: one lifecycle at a time (the Access page's filter).
          product: 'all',
          lifecycle,
        },
        signal,
      ),
    [app, result, q, lifecycle],
  )
  return useQuery(load, [app, result, q, lifecycle, version])
}

export function useGrantDetail(
  id: string | null,
): QueryState<GrantDetail | null> {
  const load = useCallback(
    (signal: AbortSignal) =>
      id ? (isRiskKey(id) ? api.risk(riskIdOf(id), signal) : api.grant(id, signal)) : Promise.resolve(null),
    [id],
  )
  return useQuery(load, [id])
}

/** The first-run setup state (design critique, Later 13). */
export function useSetup(version: number, enabled = true): QueryState<SetupState> {
  const load = useCallback(async (signal: AbortSignal) => {
    const data = await api.setup(signal)
    setIdpName(data.idp_name)
    return data
  }, [])
  return useQuery(load, [version], enabled)
}

const KNOWN_APPS_TTL_MS = 60_000
let knownAppsCache: { apps: string[]; expiresAt: number } | null = null
let knownAppsInFlight: Promise<string[]> | null = null

function fetchKnownApps(): Promise<string[]> {
  const now = Date.now()
  if (knownAppsCache && knownAppsCache.expiresAt > now) {
    return Promise.resolve(knownAppsCache.apps)
  }
  if (!knownAppsInFlight) {
    knownAppsInFlight = Promise.allSettled([api.connectors(), api.baselines()])
      .then(([connectors, baselines]) => {
        const found = new Set<string>()
        if (connectors.status === 'fulfilled') {
          connectors.value.connectors
            .filter((c) => c.enabled)
            .forEach((c) => c.apps.forEach((a) => found.add(a)))
        }
        if (baselines.status === 'fulfilled') {
          baselines.value.baselines.forEach((b) => b.grant.forEach((g) => found.add(g.app)))
        }
        const sorted = [...found].sort()
        if (connectors.status === 'fulfilled' || baselines.status === 'fulfilled') {
          knownAppsCache = { apps: sorted, expiresAt: Date.now() + KNOWN_APPS_TTL_MS }
        }
        return sorted
      })
      .finally(() => {
        knownAppsInFlight = null
      })
  }
  return knownAppsInFlight
}

/**
 * The apps this tenant uses: from the enabled connectors and the baselines,
 * so forms list no vendors of their own (design critique, Later 14).
 */
export function useKnownApps(): string[] {
  const [apps, setApps] = useState<string[]>(() =>
    knownAppsCache && knownAppsCache.expiresAt > Date.now() ? knownAppsCache.apps : [],
  )
  useEffect(() => {
    let cancelled = false
    void fetchKnownApps().then((result) => {
      if (!cancelled) setApps(result)
    })
    return () => {
      cancelled = true
    }
  }, [])
  return apps
}
