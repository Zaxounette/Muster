import { useCallback, useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { searchKey } from '../format'
import { useFindings } from '../hooks'
import { theIdp } from '../idp'
import { appLabel, label, plural } from '../labels'
import { appName } from '../rootCause'
import { buildPath, useUrlParam } from '../router'
import { toolForApp } from '../tools'
import type { ActionKind, Finding, Overview, PersonFilter, Product, UnifiedTestRow, UnifiedTestsResponse } from '../types'
import { ActionDialog } from './ActionDialog'
import { AddToBaselineDialog } from './AddToBaselineDialog'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { FindingsTable } from './FindingsTable'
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
  overview?: Overview | null
}

const DEFAULT_STATUSES = ['failing', 'pending', 'passing', 'not_provable'] as const

const ACTION_DONE: Record<ActionKind, string> = {
  acknowledge: 'Acknowledged',
  mute: 'Muted',
  assign: 'Assigned',
  reopen: 'Opened again',
}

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

function findingMatches(finding: Finding, q: string): boolean {
  const needle = searchKey(q.trim())
  if (!needle) return true
  const g = finding.grant
  const hay = [
    g?.person.name ?? '',
    g?.group ?? '',
    g ? appLabel(g.app) : '',
    finding.hop.name,
    label('kind', finding.kind),
  ]
  return hay.some((text) => searchKey(text).includes(needle))
}

function RawFindingsView({
  version,
  canWrite,
  canEditSpec,
  onOpenGrant,
  onNotify,
  onMutated,
  product,
  person,
  mine,
  lifecycle,
}: {
  version: number
  canWrite: boolean
  canEditSpec: boolean
  onOpenGrant: (grantId: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated: () => void
  product: Product
  person: PersonFilter | null
  mine: boolean
  lifecycle: 'active' | 'mover' | 'all'
}) {
  const [status] = useUrlParam('status', 'open')
  const [app] = useUrlParam('app', 'all')
  const [q] = useUrlParam('q', '')
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [bulkAssignee, setBulkAssignee] = useState('')
  const [bulkBusy, setBulkBusy] = useState(false)
  const [addFor, setAddFor] = useState<Finding | null>(null)
  const [dialog, setDialog] = useState<{
    finding: Finding
    kind: Exclude<ActionKind, 'reopen'>
  } | null>(null)

  const { data, error, loading, reload } = useFindings(
    {
      status: DEFAULT_STATUSES.some((s) => status.includes(s)) ? 'open' : status,
      severity: 'all',
      kind: 'all',
      app: app.includes(',') ? 'all' : app,
      product,
      person: person?.id ?? undefined,
      mine,
      issues: 'breaks',
      lifecycle,
    },
    version,
  )

  const shownFindings = (data?.findings ?? []).filter((f) => findingMatches(f, q))

  const toggle = (id: string, on: boolean) =>
    setSelected((current) => {
      const next = new Set(current)
      if (on) next.add(id)
      else next.delete(id)
      return next
    })

  const runBulk = async (action: ActionKind) => {
    if (action === 'assign' && !bulkAssignee.trim()) {
      onNotify('error', 'Write an assignee before you assign.')
      return
    }
    setBulkBusy(true)
    try {
      const result = await api.bulkFindings({
        finding_ids: [...selected],
        action,
        assignee: action === 'assign' || action === 'acknowledge' ? bulkAssignee.trim() || undefined : undefined,
        minutes: action === 'mute' ? 240 : undefined,
      })
      onNotify(
        'ok',
        `${ACTION_DONE[action]}: ${result.changed} ${result.changed === 1 ? 'finding' : 'findings'}` +
          (result.skipped ? `. ${result.skipped} did not have a status for this action.` : ''),
      )
      setSelected(new Set())
      onMutated()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBulkBusy(false)
    }
  }

  const perform = async (
    kind: ActionKind,
    finding: Finding,
    values: { assignee?: string; note?: string; minutes?: number },
  ) => {
    try {
      let updated: Finding
      if (kind === 'acknowledge') {
        updated = await api.acknowledge(finding.id, { assignee: values.assignee, note: values.note })
      } else if (kind === 'mute') {
        updated = await api.mute(finding.id, { minutes: values.minutes ?? 240, note: values.note })
      } else if (kind === 'assign') {
        updated = await api.assign(finding.id, { assignee: values.assignee ?? '' })
      } else {
        updated = await api.reopen(finding.id)
      }
      onNotify('ok', `${ACTION_DONE[kind]}: ${updated.grant?.person.name ?? 'finding'}`)
      setDialog(null)
      onMutated()
    } catch (actionError) {
      onNotify('error', errorMessage(actionError))
      throw actionError
    }
  }

  if (error) {
    return (
      <div className="error-box">
        <span>{error}</span>
        <button type="button" className="btn small" onClick={reload}>
          Try again
        </button>
      </div>
    )
  }
  if (!data && loading) return <div className="panel-state">Loading tests…</div>
  if (data && shownFindings.length === 0) {
    return (
      <EmptyState
        filtered={
          person
            ? `${person.name} has no findings that agree with these filters.`
            : q.trim()
              ? `No findings agree with these filters and the search "${q.trim()}".`
              : 'No findings agree with these filters.'
        }
      />
    )
  }
  if (!data) return null

  return (
    <>
      <FindingsTable
        shownFindings={shownFindings}
        status={status}
        canWrite={canWrite}
        canEditSpec={canEditSpec}
        selected={selected}
        setSelected={setSelected}
        toggle={toggle}
        bulkAssignee={bulkAssignee}
        setBulkAssignee={setBulkAssignee}
        bulkBusy={bulkBusy}
        runBulk={runBulk}
        onOpenGrant={onOpenGrant}
        perform={perform}
        onOpenActionDialog={(finding, kind) => setDialog({ finding, kind })}
        onOpenAddBaseline={setAddFor}
      />
      {addFor && (
        <AddToBaselineDialog
          findingId={addFor.id}
          onClose={() => setAddFor(null)}
          onMuteInstead={() => {
            setDialog({ finding: addFor, kind: 'mute' })
            setAddFor(null)
          }}
          onDone={(text) => {
            setAddFor(null)
            onNotify('ok', text)
            onMutated()
          }}
          onError={(text) => onNotify('error', text)}
        />
      )}
      {dialog && (
        <ActionDialog
          kind={dialog.kind}
          target="finding"
          subject={`${dialog.finding.grant?.person.name ?? 'This grant'} · ${label(
            'kind',
            dialog.finding.kind,
          )} · ${dialog.finding.hop.name}`}
          initialAssignee={dialog.finding.assignee}
          initialNote={dialog.finding.note}
          onClose={() => setDialog(null)}
          onSubmit={(values) => perform(dialog.kind, dialog.finding, values)}
        />
      )}
    </>
  )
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
  person = null,
  onClearPerson,
  focusGroup = null,
  onOpenFindingType,
  signedIn = false,
  onFocusGroup,
  overview = null,
}: FindingsPanelProps) {
  const [viewParam] = useUrlParam('view', 'causes')
  const rawMode = !focusGroup && (viewParam === 'findings' || Boolean(person))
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
    if (focusGroup || rawMode) return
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
  }, [focusGroup, rawMode, apiLifecycle, apiStatus, apiPhase, appMenu, apiKind, q, version, localReload])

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
      />
    )
  }

  const items = data?.items ?? []
  const shown = items.filter((row) => {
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

  const appCounts = new Map<string, { label: string; count: number }>()
  for (const row of items) {
    const prev = appCounts.get(row.app)
    appCounts.set(row.app, { label: row.app_label || appLabel(row.app), count: (prev?.count ?? 0) + 1 })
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

  const filterBySummary = (nextStatus: string[], nextPhase = '') => {
    setStatusParam(toCsvParam(nextStatus, DEFAULT_STATUSES))
    setPhaseParam(nextPhase)
  }

  return (
    <>
      {!person && !rawMode && (
        <div className="card summary-strip" aria-label="Test summary">
          <div className="summary-cell">
            <span className="eyebrow">Shown</span>
            <div className="summary-big">
              <strong>{shown.length}</strong>
              <span className="muted">of {summary.total} tests</span>
            </div>
            {summary.total > 0 && (
              <div
                className="summary-bar"
                role="img"
                aria-label={`${summary.failing} failing, ${summary.pending ?? summary.transient} pending, ${summary.passing} passing`}
              >
                {summary.failing > 0 && <span style={{ flex: summary.failing, background: 'var(--drift)' }} />}
                {(summary.pending ?? summary.transient) > 0 && (
                  <span style={{ flex: summary.pending ?? summary.transient, background: 'var(--warn)' }} />
                )}
                {summary.passing > 0 && <span style={{ flex: summary.passing, background: 'var(--ok)' }} />}
              </div>
            )}
          </div>
          <button
            type="button"
            className="summary-cell"
            onClick={() => filterBySummary(['failing'], '')}
          >
            <span className="eyebrow">Failing</span>
            <div className="summary-big bad">{summary.failing}</div>
            <span className="list-sub">Past SLA or immediate risk</span>
          </button>
          <button
            type="button"
            className="summary-cell"
            onClick={() => filterBySummary(['pending'], '')}
          >
            <span className="eyebrow">Pending</span>
            <div className="summary-big warn">{summary.pending ?? summary.transient}</div>
            <span className="list-sub">Within SLA window</span>
          </button>
          <button
            type="button"
            className="summary-cell"
            onClick={() => filterBySummary(['passing'], '')}
          >
            <span className="eyebrow">Passing</span>
            <div className="summary-big ok">{summary.passing}</div>
            <span className="list-sub">Conformant tests</span>
          </button>
          <button
            type="button"
            className="summary-cell"
            onClick={() => filterBySummary(['deactivated'], '')}
          >
            <span className="eyebrow">Deactivated</span>
            <div className="summary-big">{summary.deactivated}</div>
            <span className="list-sub">Hidden by default</span>
          </button>
        </div>
      )}

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Tests</h2>
          <span className="card-sub">Continuous access and risk tests run on every sync.</span>
          <span className="count">{rawMode ? '' : shown.length}</span>
        </div>

        {person && (
          <div className="person-filter" role="status">
            <span>
              Findings for <strong>{person.name}</strong>
              {person.email && <span className="list-sub"> · {person.email}</span>}
            </span>
            {onClearPerson && (
              <button type="button" className="btn ghost small" onClick={onClearPerson}>
                Show everyone
              </button>
            )}
          </div>
        )}

        {person && !person.id ? (
          <div className="empty">
            {person.notInIdp
              ? `${person.email || person.name} is not in ${theIdp()}, so no baseline applies. Remove the app account or add the user to ${theIdp()}.`
              : `No expected access or issues for ${person.name}.`}
          </div>
        ) : rawMode ? (
          <RawFindingsView
            version={version}
            canWrite={canWrite}
            canEditSpec={canEditSpec}
            onOpenGrant={onOpenGrant}
            onNotify={onNotify}
            onMutated={onMutated}
            product={product}
            person={person}
            mine={false}
            lifecycle={apiLifecycle === 'leaver' || apiLifecycle === 'all' ? 'all' : apiLifecycle}
          />
        ) : (
          <>
            <div className="toolbar">
              <FilterMenu
                label="Status"
                options={[
                  { value: 'failing', label: 'Failing' },
                  { value: 'pending', label: 'Pending' },
                  { value: 'passing', label: 'Passing' },
                  { value: 'not_provable', label: 'Not provable' },
                  { value: 'deactivated', label: 'Deactivated' },
                ]}
                selected={statusMenu}
                defaultSelected={[...DEFAULT_STATUSES]}
                onChange={(next) => setStatusParam(toCsvParam(next, DEFAULT_STATUSES))}
              />
              <FilterMenu
                label="Kind"
                options={[
                  { value: 'access', label: 'Access' },
                  { value: 'risk', label: 'Risk' },
                ]}
                selected={kindMenu}
                onChange={(next) => setKindParam(next.join(','))}
              />
              <FilterMenu
                label="Lifecycle"
                options={[
                  { value: 'active', label: 'Active' },
                  { value: 'leaver', label: 'Leavers' },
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
                  { value: 'unassigned', label: 'Unassigned' },
                  { value: 'assigned', label: 'Assigned' },
                  ...(signedIn ? [{ value: 'mine', label: 'Assigned to me' }] : []),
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
                  placeholder="Search test, app or summary…"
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
                      <th>Test</th>
                      <th>Integration</th>
                      <th>Kind</th>
                      <th>Status</th>
                      <th>Evaluated</th>
                      <th>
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
                            {row.summary && <div className="list-sub">{row.summary}</div>}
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
                          <td className="muted">
                            {row.evaluated_unit === 'resources'
                              ? row.status === 'failing' || row.status === 'pending'
                                ? plural(row.affected_count, 'resource')
                                : row.evaluated_count > 0
                                  ? plural(row.evaluated_count, 'resource')
                                  : '—'
                              : row.status === 'failing' || row.status === 'pending'
                                ? `${row.affected_count} of ${row.evaluated_count || row.affected_count}`
                                : row.evaluated_count > 0
                                  ? plural(row.evaluated_count, 'user')
                                  : '—'}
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
          </>
        )}
      </section>
    </>
  )
}
