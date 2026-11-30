import { isRiskKey, riskIdOf } from './subject'
import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from './api'
import type {
  FindingFilters,
  FindingsResponse,
  GrantDetail,
  GrantFilters,
  GrantsResponse,
  Overview,
  Product,
  SetupState,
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

function useQuery<T>(loader: () => Promise<T>, deps: unknown[]): QueryState<T> {
  const [nonce, setNonce] = useState(0)
  const [result, setResult] = useState<Result<T> | null>(null)
  const key = `${JSON.stringify(deps)}#${nonce}`

  useEffect(() => {
    let cancelled = false
    loader()
      .then((data) => {
        if (!cancelled) setResult({ key, data, error: null })
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setResult((previous) => ({
            key,
            data: previous?.data ?? null,
            error: errorMessage(error),
          }))
        }
      })
    return () => {
      cancelled = true
    }
  }, [loader, key])

  // A result belongs to a specific loader/nonce pair. Anything else is stale,
  // so loading is derived instead of being set synchronously from the effect.
  const loading = result?.key !== key

  return {
    data: result?.data ?? null,
    error: loading ? null : (result?.error ?? null),
    loading,
    reload: () => setNonce((value) => value + 1),
  }
}

export function useOverview(version: number, product: Product = 'baseline'): QueryState<Overview> {
  const load = useCallback(() => api.overview(product), [product])
  return useQuery(load, [version, product])
}

export function useFindings(
  filters: FindingFilters,
  version: number,
): QueryState<FindingsResponse> {
  const { status, severity, kind, app, product = 'baseline', person, mine = false, issues = 'breaks', lifecycle = 'all' } = filters
  const load = useCallback(
    () =>
      api.findings({
        status,
        severity: severity === 'all' ? undefined : severity,
        kind: kind === 'all' ? undefined : kind,
        app: app === 'all' ? undefined : app,
        product,
        person,
        mine: mine ? 'true' : undefined,
        issues,
        lifecycle,
      }),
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
    () =>
      api.grants({
        app: app === 'all' ? undefined : app,
        result: result === 'all' ? undefined : result,
        q: q.trim() || undefined,
        limit: 500,
        // M8: one lifecycle at a time (the Access page's filter).
        product: 'all',
        lifecycle,
      }),
    [app, result, q, lifecycle],
  )
  return useQuery(load, [app, result, q, lifecycle, version])
}

export function useGrantDetail(
  id: string | null,
): QueryState<GrantDetail | null> {
  const load = useCallback(
    () => (id ? (isRiskKey(id) ? api.risk(riskIdOf(id)) : api.grant(id)) : Promise.resolve(null)),
    [id],
  )
  return useQuery(load, [id])
}

/** The first-run setup state (design critique, Later 13). */
export function useSetup(version: number): QueryState<SetupState> {
  const load = useCallback(() => api.setup(), [])
  return useQuery(load, [version])
}

/**
 * The apps this tenant uses: from the enabled connectors and the baselines,
 * so forms list no vendors of their own (design critique, Later 14).
 */
export function useKnownApps(): string[] {
  const [apps, setApps] = useState<string[]>([])
  useEffect(() => {
    let cancelled = false
    void Promise.allSettled([api.connectors(), api.baselines()]).then(([connectors, baselines]) => {
      if (cancelled) return
      const found = new Set<string>()
      if (connectors.status === 'fulfilled') {
        connectors.value.connectors.filter((c) => c.enabled).forEach((c) => c.apps.forEach((a) => found.add(a)))
      }
      if (baselines.status === 'fulfilled') {
        baselines.value.baselines.forEach((b) => b.grant.forEach((g) => found.add(g.app)))
      }
      setApps([...found].sort())
    })
    return () => {
      cancelled = true
    }
  }, [])
  return apps
}
