import { useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { formatRelative, searchKey } from '../format'
import { idpName, theIdp } from '../idp'
import { label } from '../labels'
import { NAVIGATE_EVENT } from '../router'
import { accountTool, accountToolName } from '../tools'
import type { PeopleResponse, PersonAccount, PersonEntry } from '../types'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { ToolIcon } from './ToolIcon'

type EmploymentBucket = 'upcoming' | 'active' | 'on_leave' | 'offboarding' | 'offboarded'
type ResultBucket = 'failing' | 'passing'

const EMPLOYMENT_OPTIONS: { value: EmploymentBucket; label: string }[] = [
  { value: 'upcoming', label: 'Upcoming' },
  { value: 'active', label: 'Active' },
  { value: 'on_leave', label: 'On leave' },
  { value: 'offboarding', label: 'Offboarding in progress' },
  { value: 'offboarded', label: 'Offboarded' },
]

const STATUS_OPTIONS: { value: ResultBucket; label: string }[] = [
  { value: 'failing', label: 'Failing' },
  { value: 'passing', label: 'Passing' },
]

function isUnmanaged(p: PersonEntry): boolean {
  return p.flags.includes('not_in_idp') || p.idp_status === null
}

function employmentBucket(p: PersonEntry): EmploymentBucket | null {
  if (isUnmanaged(p)) return null
  if (p.lifecycle === 'leaver') {
    return p.findings.open > 0 ? 'offboarding' : 'offboarded'
  }
  const st = (p.idp_status ?? '').toUpperCase()
  if (st === 'STAGED' || st === 'PROVISIONED' || st === 'UPCOMING') return 'upcoming'
  if (st === 'SUSPENDED' || st === 'ON_LEAVE') return 'on_leave'
  return 'active'
}

function employmentLabel(bucket: EmploymentBucket): string {
  return EMPLOYMENT_OPTIONS.find((o) => o.value === bucket)?.label ?? 'Active'
}

function resultBucket(p: PersonEntry): ResultBucket | null {
  if (isUnmanaged(p)) return null
  return p.findings.lifecycle_past_sla + p.findings.lifecycle_inside_sla > 0 ? 'failing' : 'passing'
}

function sortRank(p: PersonEntry): number {
  if (p.findings.lifecycle_past_sla > 0) return 0
  if (p.findings.lifecycle_inside_sla > 0) return 1
  return 2
}

function accountLabel(account: PersonAccount): string {
  return accountToolName(account.app, account.source)
}

function accountIcon(account: PersonAccount) {
  return accountTool(account.app, account.source)
}

function readShowParam(): string | null {
  return new URLSearchParams(window.location.search).get('show')
}

interface PeoplePanelProps {
  version: number
  /** A click on a person opens the user pane (attributes, groups, results). */
  onOpenPerson: (person: PersonEntry) => void
}

/**
 * The users directory: each user that a connector reads (the identity
 * provider and each app), merged by email.
 */
export function PeoplePanel({ version, onOpenPerson }: PeoplePanelProps) {
  const [data, setData] = useState<PeopleResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [q, setQ] = useState('')
  const [statusFilter, setStatusFilter] = useState<string[]>([])
  const [employmentFilter, setEmploymentFilter] = useState<string[]>(() =>
    readShowParam() === 'left' ? ['offboarding', 'offboarded'] : [],
  )
  const [movedRecently, setMovedRecently] = useState(() => readShowParam() === 'moved')

  useEffect(() => {
    const syncFromUrl = () => {
      const show = readShowParam()
      if (show === 'left') {
        setEmploymentFilter(['offboarding', 'offboarded'])
        setMovedRecently(false)
      } else if (show === 'moved') {
        setMovedRecently(true)
        setEmploymentFilter([])
      }
    }
    window.addEventListener(NAVIGATE_EVENT, syncFromUrl)
    window.addEventListener('popstate', syncFromUrl)
    return () => {
      window.removeEventListener(NAVIGATE_EVENT, syncFromUrl)
      window.removeEventListener('popstate', syncFromUrl)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    api
      .people()
      .then((body) => {
        if (!cancelled) {
          setData(body)
          setError(null)
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [version, reload])

  const allPeople = useMemo(() => data?.people ?? [], [data])

  const statusCounts = useMemo(() => {
    const counts: Record<ResultBucket, number> = { failing: 0, passing: 0 }
    for (const p of allPeople) {
      const rb = resultBucket(p)
      if (rb) counts[rb]++
    }
    return counts
  }, [allPeople])

  const employmentCounts = useMemo(() => {
    const counts: Record<EmploymentBucket, number> = {
      upcoming: 0,
      active: 0,
      on_leave: 0,
      offboarding: 0,
      offboarded: 0,
    }
    for (const p of allPeople) {
      const eb = employmentBucket(p)
      if (eb) counts[eb]++
    }
    return counts
  }, [allPeople])

  const people = useMemo(() => {
    const needle = searchKey(q.trim())
    return allPeople
      .filter((p) => {
        const rb = resultBucket(p)
        const eb = employmentBucket(p)
        if (statusFilter.length > 0 && (!rb || !statusFilter.includes(rb))) return false
        if (employmentFilter.length > 0 && (!eb || !employmentFilter.includes(eb))) return false
        if (movedRecently && p.lifecycle !== 'mover') return false
        if (!needle) return true
        return searchKey(p.name).includes(needle) || searchKey(p.email).includes(needle)
      })
      .sort((a, b) => sortRank(a) - sortRank(b) || a.name.localeCompare(b.name))
  }, [allPeople, q, statusFilter, employmentFilter, movedRecently])

  if (error) return <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
  if (!data) return <div className="panel-state">Loading users…</div>

  const lifecyclePeople = people.filter((p) => !isUnmanaged(p))
  const pastSlaCount = lifecyclePeople.filter((p) => p.findings.lifecycle_past_sla > 0).length
  const insideSlaCount = lifecyclePeople.filter(
    (p) => p.findings.lifecycle_past_sla === 0 && p.findings.lifecycle_inside_sla > 0,
  ).length
  const passingCount = lifecyclePeople.filter(
    (p) => p.findings.lifecycle_past_sla === 0 && p.findings.lifecycle_inside_sla === 0,
  ).length
  const hasFilters = statusFilter.length > 0 || employmentFilter.length > 0 || movedRecently || q.trim().length > 0

  const clearFilters = () => {
    setStatusFilter([])
    setEmploymentFilter([])
    setMovedRecently(false)
    setQ('')
  }

  return (
    <div className="people">
      <div className="card summary-strip" aria-label="Numbers for the active filters">
        <div className="summary-cell">
          <span className="eyebrow">Shown</span>
          <div className="summary-big">
            <strong>{people.length}</strong>
            <span className="muted">of {data.total} users</span>
          </div>
          {lifecyclePeople.length > 0 && (
            <div className="summary-bar" role="img" aria-label={`${pastSlaCount} past the SLA, ${insideSlaCount} inside the SLA, ${passingCount} passing`}>
              {pastSlaCount > 0 && <span style={{ flex: pastSlaCount, background: 'var(--drift)' }} />}
              {insideSlaCount > 0 && <span style={{ flex: insideSlaCount, background: 'var(--warn)' }} />}
              {passingCount > 0 && <span style={{ flex: passingCount, background: 'var(--ok)' }} />}
            </div>
          )}
        </div>
        <div className="summary-cell">
          <span className="eyebrow">Past the SLA</span>
          <div className="summary-big bad">{pastSlaCount}</div>
          <span className="list-sub">Lifecycle access overdue</span>
        </div>
        <div className="summary-cell">
          <span className="eyebrow">Inside the SLA</span>
          <div className="summary-big warn">{insideSlaCount}</div>
          <span className="list-sub">Lifecycle access in flight</span>
        </div>
        <div className="summary-cell">
          <span className="eyebrow">Passing</span>
          <div className="summary-big ok">{passingCount}</div>
          <span className="list-sub">Lifecycle access matches baselines</span>
        </div>
      </div>

      <section className="card" aria-label="Users">
        <div className="toolbar">
          <div role="group" aria-label="Filters" className="filter-group">
            <FilterMenu
              label="Status"
              options={STATUS_OPTIONS.map((o) => ({ value: o.value, label: o.label, count: statusCounts[o.value] }))}
              selected={statusFilter}
              onChange={setStatusFilter}
            />
            <FilterMenu
              label="Employment status"
              options={EMPLOYMENT_OPTIONS.map((o) => ({ value: o.value, label: o.label, count: employmentCounts[o.value] }))}
              selected={employmentFilter}
              onChange={setEmploymentFilter}
            />
            <button
              type="button"
              className={`fb${movedRecently ? ' on' : ''}`}
              aria-pressed={movedRecently}
              title="Users who moved in the last 90 days."
              onClick={() => setMovedRecently((v) => !v)}
            >
              Moved recently
            </button>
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
              aria-label="Search users"
              placeholder="Search users…"
              value={q}
              onValueChange={(value) => setQ(value)}
            />
            <InputClear className="search-clear" aria-label="Clear search">
              ×
            </InputClear>
          </InputGroup>
        </div>

        {people.length === 0 ? (
          <EmptyState
            filtered={
              allPeople.length === 0
                ? 'No connector has read users yet. The next full pass reads them.'
                : 'No users match these filters.'
            }
          />
        ) : (
          <div className="people-table-wrap">
            <table className="table people-table">
              <thead>
                <tr>
                  <th>User</th>
                  <th>Accounts</th>
                  <th>Employment status</th>
                  <th>Lifecycle status</th>
                  <th>Risks</th>
                </tr>
              </thead>
              <tbody>
                {people.map((person) => {
                  const unmanaged = isUnmanaged(person)
                  const emp = employmentBucket(person)
                  const lifecycleFailing = person.findings.lifecycle_past_sla + person.findings.lifecycle_inside_sla
                  const notManagedHelp = `An app has this account, but ${theIdp()} does not. No baseline applies to it.`
                  const notManagedLabel = `Not managed by ${idpName() || 'the identity provider'}`
                  return (
                    <tr key={person.key} className="person-tr" onClick={() => onOpenPerson(person)}>
                      <td>
                        <button
                          type="button"
                          className="person-open-btn"
                          onClick={(e) => {
                            e.stopPropagation()
                            onOpenPerson(person)
                          }}
                        >
                          <span className="row-title">{person.name}</span>
                          <span className="list-sub">{person.email || 'no email'}</span>
                        </button>
                      </td>
                      <td>
                        <div className="person-accounts">
                          {person.accounts.map((account) =>
                            account.status === 'active' ? (
                              <span
                                key={`${account.source}-${account.app}-${account.external_id}`}
                                className="person-app-ico"
                                title={`${accountLabel(account)} · ${label('account', account.status)} · read ${formatRelative(account.last_seen)}`}
                              >
                                <ToolIcon tool={accountIcon(account)} size={18} label />
                              </span>
                            ) : (
                              <span
                                key={`${account.source}-${account.app}-${account.external_id}`}
                                className="person-account-chip"
                                title={`${accountLabel(account)} · ${label('account', account.status)} · read ${formatRelative(account.last_seen)}`}
                              >
                                {accountLabel(account)} {label('account', account.status).toLowerCase()}
                              </span>
                            ),
                          )}
                          {unmanaged && (
                            <span className="pill warn" title={notManagedHelp}>
                              {notManagedLabel}
                            </span>
                          )}
                        </div>
                      </td>
                      <td>
                        {emp === null ? (
                          <span className="muted">—</span>
                        ) : (
                          <div className="person-tags">
                            <span className={`pill ${emp === 'offboarding' ? 'warn' : emp === 'offboarded' ? 'neutral' : 'ok'}`}>
                              {employmentLabel(emp)}
                            </span>
                            {person.lifecycle === 'mover' && <span className="tag">Mover</span>}
                          </div>
                        )}
                      </td>
                      <td>
                        {unmanaged ? (
                          <span className="muted">—</span>
                        ) : lifecycleFailing > 0 ? (
                          <span className={`pill ${person.findings.lifecycle_past_sla > 0 ? 'bad' : 'warn'}`}>
                            <span className="pill-dot" aria-hidden="true" />
                            {lifecycleFailing} failing
                          </span>
                        ) : (
                          <span className="pill ok">
                            <span className="pill-dot" aria-hidden="true" />
                            Passing
                          </span>
                        )}
                      </td>
                      <td>
                        {person.findings.risks > 0 ? (
                          <span className="pill neutral">
                            {person.findings.risks} {person.findings.risks === 1 ? 'risk' : 'risks'}
                          </span>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
