import { useDeferredValue, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { useGrants, useKnownApps } from '../hooks'
import { appLabel, baselineName, label } from '../labels'
import { useUrlParam } from '../router'
import { toolForApp } from '../tools'
import type { Grant } from '../types'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { PostureHero, type PostureBucket } from './PostureHero'
import { StatusChip, TestStatusPill } from './StatusChip'
import { ToolIcon } from './ToolIcon'

interface GrantsPanelProps {
  version: number
  onOpenGrant: (grantId: string) => void
}

const LIFECYCLE_OPTIONS = [
  { value: 'active', label: 'Active' },
  { value: 'leavers', label: 'Leavers' },
] as const

const STATUS_OPTIONS = [
  { value: 'failing', label: 'Failing' },
  { value: 'pending', label: 'Pending' },
  { value: 'conformant', label: 'Passing' },
  { value: 'unverifiable', label: 'Not provable' },
] as const

const PROOF_OPTIONS = [
  'verified_at_app',
  'config_and_logs',
  'app_presence',
  'idp_signals_only',
  'unverifiable',
] as const

function statusSelectionFromParam(param: string): string[] {
  if (!param || param === 'all') return []
  if (param === 'problems') return ['failing', 'pending', 'unverifiable']
  if (param === 'drifted') return ['failing', 'pending']
  if (param === 'failing' || param === 'pending' || param === 'conformant' || param === 'unverifiable') {
    return [param]
  }
  return param.split(',').filter(Boolean)
}

function statusParamFromSelection(selected: string[]): string {
  if (selected.length === 0) return 'all'
  if (selected.length === 1) return selected[0]
  return selected.join(',')
}

function grantStatusKey(grant: Grant): 'failing' | 'pending' | 'conformant' | 'unverifiable' {
  if (grant.result === 'unverifiable') return 'unverifiable'
  if (grant.result === 'conformant') return 'conformant'
  const phase = grant.triage ?? grant.phase
  if (phase === 'transient') return 'pending'
  return 'failing'
}

function grantResourceLabel(grant: Grant): string {
  if (grant.group === 'account') {
    return `${appLabel(grant.app)} account`
  }
  return grant.group
}

export function GrantsPanel({ version, onOpenGrant }: GrantsPanelProps) {
  const knownApps = useKnownApps()
  const [lifecycleParam, setLifecycleParam] = useUrlParam('lifecycle', 'all')
  const [appParam, setAppParam] = useUrlParam('app', 'all')
  const [resultParam, setResultParam] = useUrlParam('result', 'all')
  const [q, setQ] = useUrlParam('q', '')
  const [proofFilter, setProofFilter] = useState<string[]>([])

  const grantLifecycle: 'active' | 'mover' | 'leaver' | 'all' =
    lifecycleParam === 'movers'
      ? 'mover'
      : lifecycleParam === 'leavers' || lifecycleParam === 'leaver'
        ? 'leaver'
        : lifecycleParam === 'active'
          ? 'active'
          : 'all'
  const deferredQ = useDeferredValue(q)

  const selectedStatus = useMemo(() => statusSelectionFromParam(resultParam), [resultParam])
  const selectedApp = useMemo(() => (appParam === 'all' ? [] : appParam.split(',').filter(Boolean)), [appParam])

  const apiApp = selectedApp.length === 1 ? selectedApp[0] : 'all'
  const apiResult = selectedStatus.length === 1 ? selectedStatus[0] : 'all'

  const { data, error, loading, reload } = useGrants(
    { app: apiApp, result: apiResult, q: deferredQ, lifecycle: grantLifecycle },
    version,
  )

  const appOptions = useMemo(() => {
    const apps = new Set<string>(knownApps)
    apps.add('idp')
    for (const g of data?.grants ?? []) {
      if (g.app) apps.add(g.app)
    }
    return [...apps]
      .map((value) => ({ value, label: appLabel(value) }))
      .sort((a, b) => a.label.localeCompare(b.label))
  }, [knownApps, data])

  const grants = useMemo(() => {
    const rows = data?.grants ?? []
    return rows.filter((g) => {
      if (selectedApp.length > 1 && !selectedApp.includes(g.app)) return false
      if (selectedStatus.length > 0 && !selectedStatus.includes(grantStatusKey(g))) return false
      if (proofFilter.length > 0 && !proofFilter.includes(g.verification)) return false
      return true
    })
  }, [data, selectedApp, selectedStatus, proofFilter])

  const hasFilters =
    lifecycleParam !== 'all' ||
    selectedApp.length > 0 ||
    selectedStatus.length > 0 ||
    proofFilter.length > 0 ||
    q.trim().length > 0

  const clearFilters = () => {
    setLifecycleParam('all')
    setAppParam('all')
    setResultParam('all')
    setProofFilter([])
    setQ('')
  }

  const summary = useMemo(() => {
    if (data?.summary) return data.summary
    const rows = data?.grants ?? []
    let failing = 0
    let pending = 0
    let passing = 0
    let not_provable = 0
    for (const g of rows) {
      const key = grantStatusKey(g)
      if (key === 'failing') failing += 1
      else if (key === 'pending') pending += 1
      else if (key === 'conformant') passing += 1
      else not_provable += 1
    }
    return { total: rows.length, failing, pending, passing, not_provable }
  }, [data])

  const activeBucket: PostureBucket =
    selectedStatus.length === 1 && selectedStatus[0] === 'failing'
      ? 'failing'
      : selectedStatus.length === 1 && selectedStatus[0] === 'pending'
        ? 'pending'
        : selectedStatus.length === 1 && selectedStatus[0] === 'conformant'
          ? 'passing'
          : 'all'

  const handleSelectBucket = (bucket: PostureBucket) => {
    if (bucket === 'all') {
      setResultParam('all')
    } else if (bucket === 'passing') {
      setResultParam('conformant')
    } else {
      setResultParam(bucket)
    }
  }

  const selectedLifecycle =
    lifecycleParam === 'active'
      ? ['active']
      : lifecycleParam === 'leavers' || lifecycleParam === 'leaver'
        ? ['leavers']
        : []

  return (
    <>
      <PostureHero
        total={summary.total}
        shownCount={grants.length}
        failing={summary.failing}
        pending={summary.pending}
        passing={summary.passing}
        activeBucket={activeBucket}
        onSelectBucket={handleSelectBucket}
        onClearFilter={clearFilters}
        isFiltered={hasFilters}
        eyebrow="Access Verification Posture"
        unitLabel="access entries passing"
        failingSub="Overdue"
        pendingSub="Within grace window"
        passingSub="Access verified"
        ariaLabel="Access summary"
      />

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Access</h2>
          <span className="card-sub">Expected user entitlements verified against connected apps.</span>
          <span className="count">{grants.length}</span>
        </div>

        <div className="toolbar">
          <div role="group" aria-label="Filters" className="filter-group">
            <FilterMenu
              label="Lifecycle"
              options={LIFECYCLE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              selected={selectedLifecycle}
              onChange={(next) => {
                if (next.length === 0 || next.length === LIFECYCLE_OPTIONS.length) {
                  setLifecycleParam('all')
                } else {
                  setLifecycleParam(next[0])
                }
              }}
            />
            <FilterMenu
              label="App"
              options={appOptions}
              selected={selectedApp}
              onChange={(next) => setAppParam(next.length === 0 ? 'all' : next.join(','))}
            />
            <FilterMenu
              label="Status"
              options={STATUS_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              selected={selectedStatus}
              onChange={(next) => setResultParam(statusParamFromSelection(next))}
            />
            <FilterMenu
              label="Proof"
              options={PROOF_OPTIONS.map((o) => ({ value: o, label: label('verification', o) }))}
              selected={proofFilter}
              onChange={setProofFilter}
            />
            {hasFilters && (
              <button type="button" className="link-btn" onClick={clearFilters}>
                Clear filters
              </button>
            )}
          </div>

          <InputGroup className="field grow search-field">
            <span aria-hidden="true">⌕</span>
            <Input
              type="search"
              aria-label="Search user or group"
              placeholder="Search user or group…"
              value={q}
              onValueChange={(value) => setQ(value)}
            />
            {q && (
              <InputClear className="search-clear" aria-label="Clear search" onClick={() => setQ('')}>
                ×
              </InputClear>
            )}
          </InputGroup>
        </div>

        {error && (
          <div className="error-box">
            <span>{error}</span>
            <button type="button" className="btn small" onClick={reload}>
              Try again
            </button>
          </div>
        )}

        {!data && loading && <div className="panel-state">Loading access…</div>}

        {data && grants.length === 0 && (
          <EmptyState filtered="No access agrees with these filters." />
        )}

        {data && grants.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>User</th>
                  <th>Access</th>
                  <th>Status</th>
                  <th>Proof</th>
                </tr>
              </thead>
              <tbody>
                {grants.map((grant) => {
                  const resourceName = grantResourceLabel(grant)
                  const bName = grant.baseline_id ? baselineName(grant.baseline_id) : ''
                  const showBaseline = Boolean(bName) && bName.toLowerCase() !== grant.group.toLowerCase()
                  return (
                    <tr
                      key={grant.id}
                      className="clickable"
                      title="Open the access trace"
                      onClick={() => onOpenGrant(grant.id)}
                    >
                      <td>
                        <button
                          type="button"
                          className="link-btn cell-title"
                          onClick={(event) => {
                            event.stopPropagation()
                            onOpenGrant(grant.id)
                          }}
                        >
                          {grant.person.name}
                        </button>
                        {showBaseline && <div className="list-sub">{bName}</div>}
                      </td>
                      <td>
                        <span className="tool-cell">
                          <ToolIcon tool={toolForApp(grant.app)} size={16} label />
                          <span className="cell-title mono-sm">{resourceName}</span>
                        </span>
                        <div className="list-sub">
                          {appLabel(grant.app)}
                          {grant.binding ? ` · ${grant.binding}` : ''}
                        </div>
                      </td>
                      <td>
                        <TestStatusPill
                          result={grant.result}
                          phase={grant.triage ?? grant.phase}
                          overdueMinutes={grant.overdue_minutes}
                        />
                      </td>
                      <td>
                        <StatusChip kind="verification" value={grant.verification} />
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
