import { useEffect, useState } from 'react'
import { Switch, SwitchThumb } from '@ui-sdk/react/switch'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { buildPath } from '../router'
import type { CheckGroup, FindingTypeView } from '../types'
import { FilterMenu } from './FilterMenu'

type TestStatusValue = 'passing' | 'failing' | 'deactivated'

interface FindingTypesPanelProps {
  version?: number
  canWrite: boolean
  onOpen: (typeId: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onChanged: () => void
}

function testIntegrations(t: FindingTypeView): string[] {
  return t.used_by.length > 0 ? t.used_by : ['Core']
}

export function FindingTypesPanel({ version = 0, canWrite, onOpen, onNotify, onChanged }: FindingTypesPanelProps) {
  const [types, setTypes] = useState<FindingTypeView[] | null>(null)
  const [kinds, setKinds] = useState<FindingTypeView[]>([])
  const [groups, setGroups] = useState<CheckGroup[]>([])
  const [failingCounts, setFailingCounts] = useState<Record<string, number>>({})
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState<string | null>(null)
  const [statusMenu, setStatusMenu] = useState<string[]>([])
  const [integrationMenu, setIntegrationMenu] = useState<string[]>([])
  const [q, setQ] = useState('')

  useEffect(() => {
    let cancelled = false
    Promise.all([
      api.findingTypes(true),
      api.findingGroups({ status: 'open', issues: 'all', lifecycle: 'all' }).catch(() => ({ groups: [] })),
    ])
      .then(([t, fg]) => {
        if (cancelled) return
        const counts: Record<string, number> = {}
        for (const g of fg.groups) {
          const key = g.type_id || g.kind
          if (key) counts[key] = (counts[key] ?? 0) + 1
        }
        setTypes(t.types)
        setKinds(t.kinds)
        setGroups(t.groups ?? [])
        setFailingCounts(counts)
        setError(null)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [reload, version])

  if (error && !types) return <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
  if (!types) return <div className="panel-state">Loading tests…</div>

  const toggle = async (t: FindingTypeView, enabled: boolean) => {
    setBusy(t.id)
    try {
      await api.setCheckEnabled(t.id, enabled)
      onNotify(
        'ok',
        enabled
          ? `Activated ${t.title}. Runs on the next sync.`
          : `Deactivated ${t.title}. Open issues close on the next sync.`,
      )
      setReload((n) => n + 1)
      onChanged()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(null)
    }
  }

  const allTests = [...types, ...kinds]
  const statusOf = (t: FindingTypeView): TestStatusValue => {
    if (t.enabled === false) return 'deactivated'
    return (failingCounts[t.id] ?? 0) > 0 ? 'failing' : 'passing'
  }

  // Never mix deactivated tests into active Passing / Failing counts.
  const activePassingCount = allTests.filter((t) => statusOf(t) === 'passing').length
  const activeFailingCount = allTests.filter((t) => statusOf(t) === 'failing').length
  const deactivatedCount = allTests.filter((t) => statusOf(t) === 'deactivated').length

  const integrationCounts = new Map<string, number>()
  for (const t of allTests) {
    for (const label of testIntegrations(t)) {
      integrationCounts.set(label, (integrationCounts.get(label) ?? 0) + 1)
    }
  }
  const integrationOptions = [...integrationCounts.entries()]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([label, count]) => ({ value: label, label, count }))

  const needle = q.trim().toLowerCase()
  const matchesFilters = (t: FindingTypeView) => {
    const st = statusOf(t)
    if (statusMenu.length > 0 && !statusMenu.includes(st)) return false
    const integrations = testIntegrations(t)
    if (integrationMenu.length > 0 && !integrations.some((i) => integrationMenu.includes(i))) return false
    if (!needle) return true
    return (
      t.title.toLowerCase().includes(needle) ||
      integrations.some((u) => u.toLowerCase().includes(needle))
    )
  }

  const byGroup = groups
    .map((g) => ({ ...g, items: types.filter((t) => t.group === g.id && matchesFilters(t)) }))
    .filter((g) => g.items.length > 0)
  const shownKinds = kinds.filter(matchesFilters)
  const hasFilters = statusMenu.length > 0 || integrationMenu.length > 0 || needle !== ''

  const link = (t: FindingTypeView) => (
    <a
      href={buildPath('baseline', 'finding-types', null, null, t.id)}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
        event.preventDefault()
        onOpen(t.id)
      }}
    >
      {t.title}
    </a>
  )

  const row = (t: FindingTypeView, withSwitch: boolean) => {
    const on = t.enabled !== false
    const st = statusOf(t)
    const openCount = failingCounts[t.id] ?? 0
    return (
      <li key={t.id} className={`check-row ${on ? '' : 'is-off'}`}>
        {withSwitch ? (
          <Switch
            className="switch"
            checked={on}
            disabled={!canWrite || busy !== null}
            onCheckedChange={(next) => void toggle(t, next === true)}
            aria-label={`${t.title} active`}
          >
            <SwitchThumb className="switch-thumb" />
          </Switch>
        ) : (
          <span className="check-switch-space" aria-hidden="true" />
        )}
        <span className="check-title">
          {link(t)}
          {st === 'deactivated' && <span className="chip neutral">Deactivated</span>}
          {st === 'failing' && <span className="chip bad">Failing · {openCount}</span>}
          {st === 'passing' && <span className="chip ok">Passing</span>}
        </span>
        <span className="check-who">{testIntegrations(t).join(', ')}</span>
      </li>
    )
  }

  return (
    <section className="card checks" style={{ marginTop: 16 }} aria-labelledby="all-tests-heading">
      <div className="card-head">
        <div>
          <h2 className="card-title" id="all-tests-heading">All tests</h2>
          <p className="card-sub">
            {activePassingCount} passing · {activeFailingCount} failing
            {deactivatedCount > 0 ? ` · ${deactivatedCount} deactivated` : ''}
          </p>
        </div>
        <span className="count">{allTests.filter(matchesFilters).length}</span>
      </div>

      <div className="toolbar" style={{ marginBottom: 12 }}>
        <FilterMenu
          label="Test status"
          options={[
            { value: 'passing', label: 'Passing', count: activePassingCount },
            { value: 'failing', label: 'Failing', count: activeFailingCount },
            { value: 'deactivated', label: 'Deactivated', count: deactivatedCount },
          ]}
          selected={statusMenu}
          onChange={setStatusMenu}
        />

        <FilterMenu
          label="Integration"
          options={integrationOptions}
          selected={integrationMenu}
          onChange={setIntegrationMenu}
        />

        <label className="field search-field">
          <span>Search</span>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search tests..."
            aria-label="Search all tests"
          />
        </label>

        {hasFilters && (
          <button
            type="button"
            className="link-btn"
            onClick={() => {
              setStatusMenu([])
              setIntegrationMenu([])
              setQ('')
            }}
          >
            Clear filters
          </button>
        )}
      </div>

      {byGroup.length === 0 && shownKinds.length === 0 ? (
        <div className="empty-inline muted">No tests match these filters.</div>
      ) : (
        <div className="exceptions" style={{ gap: 12 }}>
          {byGroup.map((g) => (
            <details key={g.id} className="card" open>
              <summary className="card-head" style={{ cursor: 'pointer' }}>
                <h3 className="card-title">{g.title}</h3>
                <span className="count">{g.items.length}</span>
              </summary>
              <ul className="check-list">{g.items.map((t) => row(t, true))}</ul>
            </details>
          ))}

          {shownKinds.length > 0 && (
            <details className="card" open>
              <summary className="card-head" style={{ cursor: 'pointer' }}>
                <h3 className="card-title">Access</h3>
                <span className="card-sub">
                  Access tests run on every sync and cannot be disabled.
                </span>
                <span className="count">{shownKinds.length}</span>
              </summary>
              <ul className="check-list">{shownKinds.map((t) => row(t, false))}</ul>
            </details>
          )}
        </div>
      )}
    </section>
  )
}
