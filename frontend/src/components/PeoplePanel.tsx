import { useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { formatRelative, searchKey } from '../format'
import { idpName, theIdp } from '../idp'
import { label } from '../labels'
import { NAVIGATE_EVENT, useUrlParam } from '../router'
import { accountTool, accountToolName } from '../tools'
import type { PeopleResponse, PersonAccount, PersonEntry } from '../types'
import { EmptyState } from './EmptyState'
import { FilterMenu } from './FilterMenu'
import { PostureHero, type PostureBucket } from './PostureHero'
import { TestStatusPill } from './StatusChip'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

type LifecycleFilterBucket = 'active' | 'offboarding' | 'offboarded' | 'unmanaged'
type ExceptionBadge = 'offboarding' | 'offboarded' | 'on_leave' | 'upcoming' | 'unmanaged'
type PersonStatusBucket = 'failing' | 'pending' | 'passing'

const LIFECYCLE_OPTIONS: { value: LifecycleFilterBucket; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'offboarding', label: 'Offboarding' },
  { value: 'offboarded', label: 'Offboarded' },
  { value: 'unmanaged', label: 'Unmanaged' },
]

const STATUS_OPTIONS: { value: PersonStatusBucket; label: string }[] = [
  { value: 'failing', label: 'Failing' },
  { value: 'pending', label: 'Pending' },
  { value: 'passing', label: 'Passing' },
]

function isUnmanaged(p: PersonEntry): boolean {
  return p.flags.includes('not_in_idp') || p.idp_status === null
}

function lifecycleFilterBucket(p: PersonEntry): LifecycleFilterBucket {
  if (isUnmanaged(p)) return 'unmanaged'
  if (p.lifecycle === 'leaver') {
    return p.findings.open > 0 ? 'offboarding' : 'offboarded'
  }
  return 'active'
}

function exceptionBadge(p: PersonEntry): { kind: ExceptionBadge; label: string; tone: 'warn' | 'neutral' } | null {
  if (isUnmanaged(p)) {
    return {
      kind: 'unmanaged',
      label: `Not managed by ${idpName() || 'the identity provider'}`,
      tone: 'warn',
    }
  }
  if (p.lifecycle === 'leaver') {
    return p.findings.open > 0
      ? { kind: 'offboarding', label: 'Offboarding', tone: 'warn' }
      : { kind: 'offboarded', label: 'Offboarded', tone: 'neutral' }
  }
  const st = (p.idp_status ?? '').toUpperCase()
  if (st === 'SUSPENDED' || st === 'ON_LEAVE') {
    return { kind: 'on_leave', label: 'On leave', tone: 'neutral' }
  }
  if (st === 'STAGED' || st === 'PROVISIONED' || st === 'UPCOMING') {
    return { kind: 'upcoming', label: 'Upcoming', tone: 'neutral' }
  }
  return null
}

function personStatusBucket(p: PersonEntry): PersonStatusBucket {
  if (p.findings.lifecycle_past_sla > 0 || p.findings.risks > 0) return 'failing'
  if (p.findings.lifecycle_inside_sla > 0) return 'pending'
  if (p.findings.open > 0) return 'failing'
  return 'passing'
}

function sortRank(p: PersonEntry): number {
  const b = personStatusBucket(p)
  if (b === 'failing') return 0
  if (b === 'pending') return 1
  return 2
}

interface GroupedAccount {
  key: string
  account: PersonAccount
  count: number
}

function groupAccounts(accounts: PersonAccount[]): GroupedAccount[] {
  const map = new Map<string, GroupedAccount>()
  for (const account of accounts) {
    const tool = accountTool(account.app, account.source)
    const status = account.status === 'active' ? 'active' : account.status
    const key = `${tool}:${status}`
    const existing = map.get(key)
    if (existing) {
      existing.count += 1
    } else {
      map.set(key, { key, account, count: 1 })
    }
  }
  return [...map.values()]
}

function accountLabel(account: PersonAccount): string {
  return accountToolName(account.app, account.source)
}

function accountIcon(account: PersonAccount) {
  return accountTool(account.app, account.source)
}

function accountAppKey(account: PersonAccount): string {
  const tool = accountTool(account.app, account.source)
  return tool !== 'generic' ? tool : account.app
}

function parseCsvParam(raw: string): string[] {
  if (!raw.trim()) return []
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

function toCsvParam(items: string[]): string {
  return items.join(',')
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
  const [q, setQ] = useUrlParam('q', '')
  const [statusParam, setStatusParam] = useUrlParam('status', '')
  const [lifecycleParam, setLifecycleParam] = useUrlParam('lifecycle', '')
  const [appParam, setAppParam] = useUrlParam('app', '')
  const [showParam, setShowParam] = useUrlParam('show', '')

  const statusFilter = useMemo(() => parseCsvParam(statusParam), [statusParam])
  const lifecycleFilter = useMemo(() => {
    const parsed = parseCsvParam(lifecycleParam)
    if (parsed.length > 0) return parsed
    return showParam === 'left' ? ['offboarding', 'offboarded'] : []
  }, [lifecycleParam, showParam])
  const appFilter = useMemo(() => parseCsvParam(appParam), [appParam])

  const setStatusFilter = (next: string[]) => setStatusParam(toCsvParam(next))
  const setLifecycleFilter = (next: string[]) => {
    if (showParam) setShowParam('')
    setLifecycleParam(toCsvParam(next))
  }
  const setAppFilter = (next: string[]) => setAppParam(toCsvParam(next))

  useEffect(() => {
    const syncShow = () => {
      const show = new URLSearchParams(window.location.search).get('show')
      if (show === 'left' && !new URLSearchParams(window.location.search).get('lifecycle')) {
        setShowParam('left')
      }
    }
    window.addEventListener(NAVIGATE_EVENT, syncShow)
    window.addEventListener('popstate', syncShow)
    return () => {
      window.removeEventListener(NAVIGATE_EVENT, syncShow)
      window.removeEventListener('popstate', syncShow)
    }
  }, [setShowParam])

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
    const counts: Record<PersonStatusBucket, number> = { failing: 0, pending: 0, passing: 0 }
    for (const p of allPeople) {
      counts[personStatusBucket(p)] += 1
    }
    return counts
  }, [allPeople])

  const lifecycleCounts = useMemo(() => {
    const counts: Record<LifecycleFilterBucket, number> = {
      active: 0,
      offboarding: 0,
      offboarded: 0,
      unmanaged: 0,
    }
    for (const p of allPeople) {
      counts[lifecycleFilterBucket(p)] += 1
    }
    return counts
  }, [allPeople])

  const appOptions = useMemo(() => {
    const counts = new Map<string, { value: string; label: string; count: number }>()
    for (const p of allPeople) {
      const seen = new Set<string>()
      for (const account of p.accounts) {
        const key = accountAppKey(account)
        if (seen.has(key)) continue
        seen.add(key)
        const existing = counts.get(key)
        if (existing) {
          existing.count += 1
        } else {
          counts.set(key, { value: key, label: accountLabel(account), count: 1 })
        }
      }
    }
    return [...counts.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
  }, [allPeople])

  const people = useMemo(() => {
    const needle = searchKey(q.trim())
    return allPeople
      .filter((p) => {
        const sb = personStatusBucket(p)
        const lb = lifecycleFilterBucket(p)
        if (statusFilter.length > 0 && !statusFilter.includes(sb)) return false
        if (lifecycleFilter.length > 0 && !lifecycleFilter.includes(lb)) return false
        if (appFilter.length > 0 && !p.accounts.some((a) => appFilter.includes(accountAppKey(a)))) {
          return false
        }
        if (!needle) return true
        return (
          searchKey(p.name).includes(needle) ||
          searchKey(p.email).includes(needle) ||
          (p.department ? searchKey(p.department).includes(needle) : false) ||
          (p.title ? searchKey(p.title).includes(needle) : false) ||
          (p.standing_privileges ?? []).some((priv) => searchKey(priv).includes(needle)) ||
          (p.search_attributes ? searchKey(p.search_attributes).includes(needle) : false)
        )
      })
      .sort((a, b) => sortRank(a) - sortRank(b) || a.name.localeCompare(b.name))
  }, [allPeople, q, statusFilter, lifecycleFilter, appFilter])

  if (error) return <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
  if (!data) return <div className="panel-state">Loading users…</div>

  const hasFilters =
    statusFilter.length > 0 ||
    lifecycleFilter.length > 0 ||
    appFilter.length > 0 ||
    q.trim().length > 0

  const clearFilters = () => {
    setStatusParam('')
    setLifecycleParam('')
    setAppParam('')
    setShowParam('')
    setQ('')
  }

  const activeBucket: PostureBucket =
    statusFilter.length === 1 && (statusFilter[0] === 'failing' || statusFilter[0] === 'pending' || statusFilter[0] === 'passing')
      ? statusFilter[0]
      : 'all'

  const handleSelectBucket = (bucket: PostureBucket) => {
    if (bucket === 'all') {
      setStatusFilter([])
    } else {
      setStatusFilter([bucket])
    }
  }

  return (
    <div className="people">
      <PostureHero
        total={allPeople.length}
        shownCount={people.length}
        failing={statusCounts.failing}
        pending={statusCounts.pending}
        passing={statusCounts.passing}
        activeBucket={activeBucket}
        onSelectBucket={handleSelectBucket}
        onClearFilter={clearFilters}
        isFiltered={hasFilters}
        eyebrow="Directory Verification Posture"
        unitLabel="users passing"
        failingSub="Overdue or open risk"
        pendingSub="Within grace window"
        passingSub="Access matches baselines"
        ariaLabel="Users summary"
      />

      <section className="card" aria-label="Users">
        <div className="card-head">
          <h2 className="card-title">People</h2>
          <span className="card-sub">Every user and account read across connected directories and apps.</span>
          <span className="count">{people.length}</span>
        </div>

        <div className="toolbar">
          <div role="group" aria-label="Filters" className="filter-group">
            <FilterMenu
              label="Status"
              options={STATUS_OPTIONS.map((o) => ({ value: o.value, label: o.label, count: statusCounts[o.value] }))}
              selected={statusFilter}
              onChange={setStatusFilter}
            />
            <FilterMenu
              label="Lifecycle"
              options={LIFECYCLE_OPTIONS.map((o) => ({ value: o.value, label: o.label, count: lifecycleCounts[o.value] }))}
              selected={lifecycleFilter}
              onChange={setLifecycleFilter}
            />
            {appOptions.length > 0 && (
              <FilterMenu
                label="App"
                options={appOptions}
                selected={appFilter}
                onChange={setAppFilter}
              />
            )}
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
              placeholder="Search users, department, role, or app…"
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
                  <th>Lifecycle</th>
                  <th>Accounts</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {people.map((person) => {
                  const badge = exceptionBadge(person)
                  const bucket = personStatusBucket(person)
                  const grouped = groupAccounts(person.accounts)
                  const notManagedHelp = `An app has this account, but ${theIdp()} does not. No baseline applies to it.`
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
                        {badge ? (
                          <span title={badge.kind === 'unmanaged' ? notManagedHelp : undefined}>
                            <StatusPill
                              tone={badge.tone}
                              label={badge.label}
                              dot={badge.tone === 'warn'}
                            />
                          </span>
                        ) : (
                          <StatusPill tone="ok" label="Active" />
                        )}
                      </td>
                      <td>
                        <div className="person-accounts">
                          {grouped.map(({ key, account, count }) =>
                            account.status === 'active' ? (
                              <span
                                key={key}
                                className="person-app-ico"
                                title={`${accountLabel(account)}${count > 1 ? ` (×${count})` : ''} · ${label('account', account.status)} · read ${formatRelative(account.last_seen)}`}
                              >
                                <ToolIcon tool={accountIcon(account)} size={16} label />
                                {count > 1 && <span className="person-app-count">×{count}</span>}
                              </span>
                            ) : (
                              <span
                                key={key}
                                className="person-account-chip"
                                title={`${accountLabel(account)}${count > 1 ? ` (×${count})` : ''} · ${label('account', account.status)} · read ${formatRelative(account.last_seen)}`}
                              >
                                <ToolIcon tool={accountIcon(account)} size={14} />
                                <span>
                                  {accountLabel(account)} {label('account', account.status).toLowerCase()}
                                  {count > 1 ? ` ×${count}` : ''}
                                </span>
                              </span>
                            ),
                          )}
                        </div>
                      </td>
                      <td>
                        <TestStatusPill
                          status={bucket}
                          phase={bucket === 'pending' ? 'transient' : bucket === 'failing' ? 'stuck' : undefined}
                        />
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
