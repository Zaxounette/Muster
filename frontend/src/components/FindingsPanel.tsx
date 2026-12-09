import { useCallback, useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { searchKey } from '../format'
import { appLabel } from '../labels'
import { appName } from '../rootCause'
import { buildPath, useUrlParam } from '../router'
import { toolForApp } from '../tools'
import type { Overview, PersonFilter, Product, UnifiedTestRow, UnifiedTestsResponse } from '../types'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { PostureHero, type PostureBucket } from './PostureHero'
import { RootCausePage } from './RootCausePage'
import { RowMenu } from './RowMenu'
import { TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'

interface FindingsPanelProps {
  version: number
  canWrite: boolean
  onOpenGrant: (grantId: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated: () => void
  me: string
  product?: Product
  canEditSpec?: boolean
  canManageTests?: boolean
  canRetest?: boolean
  hasFeature?: (feature: string) => boolean
  person?: PersonFilter | null
  onClearPerson?: () => void
  focusGroup?: string | null
  onOpenFindingType?: (typeId: string) => void
  signedIn?: boolean
  onFocusGroup?: (id: string | null) => void
  onOpenGracePeriods?: (focusKey?: string | null, fromGroupId?: string | null) => void
  overview?: Overview | null
}

type TestSortCol = 'title' | 'app' | 'kind' | 'status'
type TestSortDir = 'asc' | 'desc'

const STATUS_SORT_RANK: Record<UnifiedTestRow['status'], number> = {
  failing: 0,
  pending: 1,
  not_provable: 2,
  passing: 3,
  deactivated: 4,
}

const DEFAULT_STATUSES = ['failing', 'pending', 'passing', 'not_provable'] as const

function parseCsvParam(raw: string, fallback: readonly string[]): string[] {
  if (!raw.trim()) return [...fallback]
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

function toCsvParam(items: string[], fallback: readonly string[]): string {
  if (
    items.length === fallback.length &&
    fallback.every((v) => items.includes(v))
  ) {
    return ''
  }
  return items.join(',')
}

export function FindingsPanel({
  version,
  canWrite,
  onOpenGrant,
  onNotify,
  onMutated,
  me,
  product = 'baseline',
  canEditSpec = false,
  canManageTests = false,
  canRetest = false,
  hasFeature = () => false,
  focusGroup = null,
  onOpenFindingType,
  signedIn = false,
  onFocusGroup,
  onOpenGracePeriods,
  overview = null,
  person = null,
  onClearPerson,
}: FindingsPanelProps) {
  const [statusParam, setStatusParam] = useUrlParam('status', '')
  const [phaseParam, setPhaseParam] = useUrlParam('phase', '')
  const [appParam, setAppParam] = useUrlParam('app', '')
  const [ownerParam, setOwnerParam] = useUrlParam('owner', '')
  const [kindParam, setKindParam] = useUrlParam('kind', '')
  const [issuesParam, setIssuesParam] = useUrlParam('issues', '')
  const [q, setQ] = useUrlParam('q', '')
  const [lifecycleParam, setLifecycleParam] = useUrlParam('lifecycle', 'all')

  const effectiveKindParam = kindParam || (issuesParam === 'risks' ? 'risk' : '')

  const apiLifecycle: 'active' | 'mover' | 'leaver' | 'all' =
    product === 'leavers' || lifecycleParam === 'leavers' || lifecycleParam === 'leaver'
      ? 'leaver'
      : lifecycleParam === 'movers' || lifecycleParam === 'mover'
        ? 'mover'
        : lifecycleParam === 'active'
          ? 'active'
          : 'all'

  const statusMenu = useMemo(() => parseCsvParam(statusParam, DEFAULT_STATUSES), [statusParam])
  const appMenu = useMemo(() => parseCsvParam(appParam, []), [appParam])
  const ownerMenu = useMemo(() => parseCsvParam(ownerParam, []), [ownerParam])
  const kindMenu = useMemo(() => parseCsvParam(effectiveKindParam, []), [effectiveKindParam])

  const [data, setData] = useState<UnifiedTestsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [localReload, setLocalReload] = useState(0)
  const [sortCol, setSortCol] = useState<TestSortCol | null>(null)
  const [sortDir, setSortDir] = useState<TestSortDir>('asc')

  const toggleSort = (col: TestSortCol) => {
    if (sortCol === col) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortCol(col)
      setSortDir('asc')
    }
  }

  const apiStatus = useMemo(() => {
    const valid = statusMenu.filter((s) =>
      ['failing', 'pending', 'passing', 'deactivated', 'not_provable'].includes(s),
    )
    return valid.length > 0 ? valid.join(',') : DEFAULT_STATUSES.join(',')
  }, [statusMenu])

  const apiKind = useMemo<'access' | 'risk' | 'all'>(() => {
    if (kindMenu.length === 1 && (kindMenu[0] === 'access' || kindMenu[0] === 'risk')) {
      return kindMenu[0]
    }
    return 'all'
  }, [kindMenu])

  const apiPhase = useMemo(() => {
    const valid = phaseParam
      .split(',')
      .map((s) => s.trim())
      .filter((s) => s === 'stuck' || s === 'transient' || s === 'no_sla')
    return valid.length > 0 ? valid.join(',') : undefined
  }, [phaseParam])

  useEffect(() => {
    if (focusGroup) return
    const controller = new AbortController()
    api
      .tests(
        {
          lifecycle: apiLifecycle,
          status: apiStatus,
          phase: apiPhase,
          app: appMenu.length > 0 ? appMenu.join(',') : undefined,
          kind: apiKind,
          q: q.trim() || undefined,
        },
        controller.signal,
      )
      .then((body) => {
        if (!controller.signal.aborted) {
          setData(body)
          setError(null)
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err))
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false)
      })
    return () => controller.abort()
  }, [focusGroup, apiLifecycle, apiStatus, apiPhase, appMenu, apiKind, q, version, localReload])

  const detailId = (row: UnifiedTestRow) =>
    row.detail_route.startsWith('/rc/') ? row.detail_route.slice(4) : row.id

  const detailHref = useCallback(
    (row: UnifiedTestRow) =>
      buildPath(null, product === 'leavers' ? 'leaver-findings' : 'findings', detailId(row)),
    [product],
  )

  const openDetail = useCallback(
    (row: UnifiedTestRow) => {
      onFocusGroup?.(detailId(row))
    },
    [onFocusGroup],
  )

  const toggleTest = async (row: UnifiedTestRow) => {
    setBusyId(row.id)
    try {
      const next = !row.enabled
      await api.setCheckEnabled(row.type_id, next)
      onNotify(
        'ok',
        next
          ? `Activated ${row.title}. Runs on the next sync.`
          : `Deactivated ${row.title}. Open issues close on the next sync.`,
      )
      setLocalReload((n) => n + 1)
      onMutated()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusyId(null)
    }
  }

  if (focusGroup) {
    return (
      <RootCausePage
        groupId={focusGroup}
        product={product}
        version={version}
        canWrite={canWrite}
        canEditSpec={canEditSpec}
        canManageTests={canManageTests}
        canRetest={canRetest}
        hasFeature={hasFeature}
        me={me}
        onBack={() => onFocusGroup?.(null)}
        onOpenGrant={onOpenGrant}
        onOpenRootCause={(id) => onFocusGroup?.(id)}
        onNotify={onNotify}
        onMutated={onMutated}
        onOpenFindingType={onOpenFindingType}
        onOpenGracePeriods={onOpenGracePeriods}
        person={person}
        onClearPerson={onClearPerson}
      />
    )
  }

  const items = data?.items ?? []
  const filtered = items.filter((row) => {
    if (ownerMenu.length > 0) {
      const hasOwner = row.owners.length > 0
      const isMine = signedIn && row.owners.some((o) => searchKey(o) === searchKey(me))
      const match =
        (ownerMenu.includes('unassigned') && !hasOwner) ||
        (ownerMenu.includes('assigned') && hasOwner) ||
        (ownerMenu.includes('mine') && isMine)
      if (!match) return false
    }
    return true
  })

  const shown = sortCol
    ? [...filtered].sort((a, b) => {
        const dir = sortDir === 'asc' ? 1 : -1
        if (sortCol === 'title') return dir * a.title.localeCompare(b.title)
        if (sortCol === 'app') {
          const aApp = a.app === 'idp' ? appName('idp') : (a.app_label || appName(a.app))
          const bApp = b.app === 'idp' ? appName('idp') : (b.app_label || appName(b.app))
          return dir * (aApp.localeCompare(bApp) || a.title.localeCompare(b.title))
        }
        if (sortCol === 'kind') {
          return dir * (a.category.localeCompare(b.category) || a.title.localeCompare(b.title))
        }
        const rankDiff = (STATUS_SORT_RANK[a.status] ?? 9) - (STATUS_SORT_RANK[b.status] ?? 9)
        return dir * (rankDiff || a.title.localeCompare(b.title))
      })
    : filtered

  const appCounts = new Map<string, { label: string; count: number }>()
  let accessCount = 0
  let riskCount = 0
  let activeLcCount = 0
  let leaverLcCount = 0
  let unassignedCount = 0
  let assignedCount = 0
  let mineCount = 0

  for (const row of items) {
    const prev = appCounts.get(row.app)
    appCounts.set(row.app, { label: row.app_label || appLabel(row.app), count: (prev?.count ?? 0) + 1 })
    if (row.category === 'access') accessCount += 1
    else if (row.category === 'risk') riskCount += 1

    const lcs = row.lifecycles && row.lifecycles.length > 0 ? row.lifecycles : [row.lifecycle]
    if (lcs.includes('leaver')) leaverLcCount += 1
    if (lcs.some((lc) => lc === 'active' || lc === 'mover' || lc === 'config' || lc === 'all')) {
      activeLcCount += 1
    }

    if (row.owners.length === 0) {
      unassignedCount += 1
    } else {
      assignedCount += 1
      if (signedIn && row.owners.some((o) => searchKey(o) === searchKey(me))) {
        mineCount += 1
      }
    }
  }
  const appOptions = [...appCounts.entries()]
    .sort((a, b) => a[1].label.localeCompare(b[1].label))
    .map(([value, info]) => ({ value, label: info.label, count: info.count }))

  const hasCustomFilters =
    statusParam !== '' ||
    phaseParam !== '' ||
    appParam !== '' ||
    ownerParam !== '' ||
    effectiveKindParam !== '' ||
    (lifecycleParam !== '' && lifecycleParam !== 'all') ||
    q.trim() !== ''

  const clearAllFilters = () => {
    setStatusParam('')
    setPhaseParam('')
    setAppParam('')
    setOwnerParam('')
    setKindParam('')
    setIssuesParam('')
    setLifecycleParam('all')
    setQ('')
  }

  const summary = data?.summary ?? {
    total: 0,
    failing: overview?.needs_action?.stuck ?? 0,
    pending: overview?.needs_action?.transient ?? 0,
    stuck: overview?.needs_action?.stuck ?? 0,
    transient: overview?.needs_action?.transient ?? 0,
    passing: 0,
    deactivated: 0,
    not_provable: 0,
  }

  const activeBucket: PostureBucket =
    statusMenu.length === 1 && statusMenu[0] === 'failing'
      ? 'failing'
      : statusMenu.length === 1 && statusMenu[0] === 'pending'
        ? 'pending'
        : statusMenu.length === 1 && statusMenu[0] === 'passing'
          ? 'passing'
          : 'all'

  const handleSelectBucket = (bucket: PostureBucket) => {
    setPhaseParam('')
    if (bucket === 'all') {
      setStatusParam('')
    } else {
      setStatusParam(toCsvParam([bucket], DEFAULT_STATUSES))
    }
  }

  return (
    <>
      <PostureHero
        total={summary.total}
        shownCount={shown.length}
        failing={summary.failing}
        stuck={summary.stuck}
        pending={summary.pending ?? summary.transient}
        passing={summary.passing}
        activeBucket={activeBucket}
        onSelectBucket={handleSelectBucket}
        onClearFilter={clearAllFilters}
        isFiltered={hasCustomFilters || activeBucket !== 'all'}
        eyebrow="Continuous Verification Posture"
        unitLabel="tests conformant"
        passingSub="Conformant tests"
        ariaLabel="Test summary"
      />

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Tests</h2>
          <span className="card-sub">Continuous access and risk tests run on every sync.</span>
          <span className="count">{shown.length}</span>
        </div>

        <div className="toolbar">
          <FilterMenu
            label="Status"
            options={[
              { value: 'failing', label: 'Failing', count: summary.failing },
              { value: 'pending', label: 'Pending', count: summary.pending ?? summary.transient },
              { value: 'passing', label: 'Passing', count: summary.passing },
              { value: 'not_provable', label: 'Not provable', count: summary.not_provable },
              { value: 'deactivated', label: 'Deactivated', count: summary.deactivated },
            ]}
            selected={statusMenu}
            defaultSelected={[...DEFAULT_STATUSES]}
            onChange={(next) => setStatusParam(toCsvParam(next, DEFAULT_STATUSES))}
          />
          <FilterMenu
            label="Kind"
            options={[
              { value: 'access', label: 'Access', count: accessCount },
              { value: 'risk', label: 'Risk', count: riskCount },
            ]}
            selected={kindMenu}
            onChange={(next) => setKindParam(next.join(','))}
          />
          <FilterMenu
            label="Lifecycle"
            options={[
              { value: 'active', label: 'Active', count: activeLcCount },
              { value: 'leaver', label: 'Leavers', count: leaverLcCount },
            ]}
            selected={apiLifecycle === 'all' ? [] : [apiLifecycle === 'mover' ? 'active' : apiLifecycle]}
            onChange={(next) => setLifecycleParam(next.length === 1 ? next[0] : 'all')}
          />
          <FilterMenu
            label="App"
            options={appOptions}
            selected={appMenu}
            onChange={(next) => setAppParam(next.join(','))}
          />
          <FilterMenu
            label="Owner"
            options={[
              { value: 'unassigned', label: 'Unassigned', count: unassignedCount },
              { value: 'assigned', label: 'Assigned', count: assignedCount },
              ...(signedIn ? [{ value: 'mine', label: 'Assigned to me', count: mineCount }] : []),
            ]}
            selected={ownerMenu}
            onChange={(next) => setOwnerParam(next.join(','))}
          />

          <InputGroup className="field grow search-field">
            <span aria-hidden="true">⌕</span>
            <Input
              type="search"
              value={q}
              onValueChange={setQ}
              placeholder="Search by ID, test, or integration…"
              aria-label="Search tests"
            />
            {q && (
              <InputClear className="search-clear" aria-label="Clear search" onClick={() => setQ('')}>
                ×
              </InputClear>
            )}
          </InputGroup>

          {hasCustomFilters && (
            <button type="button" className="link-btn" onClick={clearAllFilters}>
              Clear filters
            </button>
          )}
        </div>

        {error && !data && (
          <div className="error-box">
            <span>{error}</span>
            <button type="button" className="btn small" onClick={() => setLocalReload((n) => n + 1)}>
              Try again
            </button>
          </div>
        )}

        {!data && loading && <div className="panel-state">Loading tests…</div>}

        {data && shown.length === 0 && (
          <EmptyState
            filtered={
              q.trim()
                ? `No tests match "${q.trim()}" and the active filters.`
                : 'No tests match the active filters.'
            }
          />
        )}

        {data && shown.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  {(
                    [
                      ['title', 'Test'],
                      ['app', 'Integration'],
                      ['kind', 'Kind'],
                      ['status', 'Status'],
                    ] as const
                  ).map(([col, label]) => {
                    const isSorted = sortCol === col
                    return (
                      <th
                        key={col}
                        scope="col"
                        aria-sort={isSorted ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
                        className={isSorted ? 'th-sortable th-sorted' : 'th-sortable'}
                      >
                        <button
                          type="button"
                          className="sort-btn"
                          onClick={() => toggleSort(col)}
                        >
                          <span>{label}</span>
                          <span className="sort-arrow" aria-hidden="true">
                            {isSorted ? (sortDir === 'asc' ? '↑' : '↓') : '↕'}
                          </span>
                        </button>
                      </th>
                    )
                  })}
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => {
                  const actions = [
                    {
                      key: 'open',
                      text: 'Open details',
                      run: () => openDetail(row),
                    },
                    ...(row.can_toggle
                      ? [
                          {
                            key: 'toggle',
                            text: row.enabled ? 'Deactivate' : 'Activate',
                            disabled: !canManageTests || busyId === row.id,
                            reason: !canManageTests ? 'Requires settings:write permission' : undefined,
                            run: () => void toggleTest(row),
                          },
                        ]
                      : []),
                  ]
                  return (
                    <tr
                      key={row.id}
                      className={row.status === 'deactivated' ? 'clickable-row muted-row' : 'clickable-row'}
                      onClick={(e) => {
                        if ((e.target as HTMLElement).closest('button, a, [role="menu"]')) return
                        openDetail(row)
                      }}
                    >
                      <td>
                        <div className="test-title-row">
                          <a
                            href={detailHref(row)}
                            className="link-btn row-title"
                            onClick={(e) => {
                              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return
                              e.preventDefault()
                              openDetail(row)
                            }}
                          >
                            {row.title}
                          </a>
                        </div>
                      </td>
                      <td>
                        <span className="tool-cell">
                          <ToolIcon tool={toolForApp(row.app)} size={16} label />
                          <span>{row.app === 'idp' ? appName('idp') : (row.app_label || appName(row.app))}</span>
                        </span>
                      </td>
                      <td>
                        <span className="tag">{row.category === 'access' ? 'Access' : 'Risk'}</span>
                      </td>
                      <td>
                        <TestStatusPill
                          status={row.status}
                          phase={row.phase}
                          overdueMinutes={row.overdue_minutes}
                        />
                      </td>
                      <td className="align-right">
                        <RowMenu label={`Actions for ${row.title}`} items={actions} />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  )
}
