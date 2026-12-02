import { useDeferredValue, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { useGrants } from '../hooks'
import { appLabel, baselineName, label } from '../labels'
import { useUrlParam } from '../router'
import type { Grant } from '../types'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { StatusChip, TestStatusPill } from './StatusChip'

interface GrantsPanelProps {
  version: number
  onOpenGrant: (grantId: string) => void
}

const LIFECYCLE_OPTIONS = [
  { value: 'active', label: 'Active' },
  { value: 'movers', label: 'Movers' },
  { value: 'leavers', label: 'Leavers' },
] as const

const APP_OPTIONS = ['workspace', 'gcp', 'slack', 'okta'] as const

const STATUS_OPTIONS = [
  { value: 'drifted', label: 'Failing' },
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
  if (param === 'all') return []
  if (param === 'problems') return ['drifted', 'unverifiable']
  if (param === 'drifted' || param === 'conformant' || param === 'unverifiable') return [param]
  return param.split(',').filter(Boolean)
}

function statusParamFromSelection(selected: string[]): string {
  if (selected.length === 0) return 'all'
  if (selected.length === 1) return selected[0]
  if (selected.length === 2 && selected.includes('drifted') && selected.includes('unverifiable')) return 'problems'
  return 'all'
}

function renderStatusPill(grant: Grant) {
  if (grant.result === 'unverifiable') {
    return (
      <span className="pill neutral">
        <span className="pill-dot" aria-hidden="true" />
        Not provable
      </span>
    )
  }
  return <TestStatusPill result={grant.result} phase={grant.triage ?? grant.phase} />
}

export function GrantsPanel({ version, onOpenGrant }: GrantsPanelProps) {
  const [lifecycleParam, setLifecycleParam] = useUrlParam('lifecycle', 'active')
  const [appParam, setAppParam] = useUrlParam('app', 'all')
  const [resultParam, setResultParam] = useUrlParam('result', 'problems')
  const [q, setQ] = useUrlParam('q', '')
  const [proofFilter, setProofFilter] = useState<string[]>([])

  const grantLifecycle = lifecycleParam === 'movers' ? 'mover' : lifecycleParam === 'leavers' ? 'leaver' : 'active'
  const deferredQ = useDeferredValue(q)

  const selectedStatus = useMemo(() => statusSelectionFromParam(resultParam), [resultParam])
  const selectedApp = useMemo(() => (appParam === 'all' ? [] : appParam.split(',').filter(Boolean)), [appParam])

  const apiApp = selectedApp.length === 1 ? selectedApp[0] : 'all'
  const apiResult =
    selectedStatus.length === 0
      ? 'all'
      : selectedStatus.length === 1
        ? selectedStatus[0]
        : selectedStatus.length === 2 && selectedStatus.includes('drifted') && selectedStatus.includes('unverifiable')
          ? 'problems'
          : 'all'

  const { data, error, loading, reload } = useGrants(
    { app: apiApp, result: apiResult, q: deferredQ, lifecycle: grantLifecycle },
    version,
  )

  const grants = useMemo(() => {
    const rows = data?.grants ?? []
    return rows.filter((g) => {
      if (selectedApp.length > 1 && !selectedApp.includes(g.app)) return false
      if (selectedStatus.length > 0 && !selectedStatus.includes(g.result)) return false
      if (proofFilter.length > 0 && !proofFilter.includes(g.verification)) return false
      return true
    })
  }, [data, selectedApp, selectedStatus, proofFilter])

  const hasFilters =
    lifecycleParam !== 'active' ||
    selectedApp.length > 0 ||
    selectedStatus.length > 0 ||
    proofFilter.length > 0 ||
    q.trim().length > 0

  const clearFilters = () => {
    setLifecycleParam('active')
    setAppParam('all')
    setResultParam('all')
    setProofFilter([])
    setQ('')
  }

  return (
    <section className="card">
      <div className="toolbar">
        <div role="group" aria-label="Filters" className="filter-group">
          <FilterMenu
            label="Lifecycle"
            options={LIFECYCLE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
            selected={[lifecycleParam === 'movers' || lifecycleParam === 'leavers' ? lifecycleParam : 'active']}
            onChange={(next) => {
              const picked = next.find((v) => v !== lifecycleParam) ?? next[0] ?? 'active'
              setLifecycleParam(picked)
            }}
          />
          <FilterMenu
            label="App"
            options={APP_OPTIONS.map((o) => ({ value: o, label: appLabel(o) }))}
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
          <InputClear className="search-clear" aria-label="Clear search">
            ×
          </InputClear>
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
              {grants.map((grant) => (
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
                    <div className="list-sub">{baselineName(grant.baseline_id)}</div>
                  </td>
                  <td>
                    <div className="cell-title mono">{grant.group}</div>
                    <div className="list-sub">{grant.chain}</div>
                    {grant.binding && <div className="list-sub mono">{grant.binding}</div>}
                  </td>
                  <td>{renderStatusPill(grant)}</td>
                  <td>
                    <StatusChip kind="verification" value={grant.verification} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
