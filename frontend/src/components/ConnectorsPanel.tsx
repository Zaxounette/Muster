import { useCallback, useEffect, useMemo, useState } from 'react'
import { Input, InputClear, InputGroup } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { useCapabilities } from '../capabilitiesContext'
import { connectorTests, isAttentionConnector, proven } from '../connectors'
import { formatRelative, searchKey } from '../format'
import { appLabel } from '../labels'
import { toolForApp } from '../tools'
import type { Connector, ConnectorsResponse } from '../types'
import { ConnectorLogo, ConnectorStatusPill } from './ConnectorBits'
import { ConnectorDrawer } from './ConnectorDrawer'
import { CoverageGaps } from './CoverageGaps'
import { EmptyState } from './EmptyState'
import { ToolIcon } from './ToolIcon'

function isDirectoryConnector(c: Connector): boolean {
  return Boolean(c.provides_directory ?? c.provides.includes('directory'))
}

type ConnectedFilter = 'all' | 'healthy' | 'attention'

interface ConnectorsPanelProps {
  version: number
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onMutated?: () => void
}

export function ConnectorsPanel({ version, onNotify, onMutated }: ConnectorsPanelProps) {
  const { hasFeature } = useCapabilities()
  const [data, setData] = useState<ConnectorsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [testing, setTesting] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [drawerTestsOpen, setDrawerTestsOpen] = useState(false)
  const [filter, setFilter] = useState<ConnectedFilter>('all')
  const [q, setQ] = useState('')
  const [reload, setReload] = useState(0)

  const openDrawer = useCallback((id: string, testsOpen = false) => {
    setSelected(id)
    setDrawerTestsOpen(testsOpen)
  }, [])

  useEffect(() => {
    let cancelled = false
    api
      .connectors()
      .then((body) => {
        if (cancelled) return
        setData(body)
        setError(null)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [version, reload])

  const runTest = useCallback(
    async (id: string) => {
      setTesting(id)
      try {
        const updated = await api.testConnector(id)
        setData((current) =>
          current
            ? {
                ...current,
                connectors: current.connectors.map((c) => (c.id === id ? updated : c)),
              }
            : current,
        )
        const label = updated.last_test?.status ?? 'unknown'
        onNotify(
          updated.last_test?.status === 'ok' ? 'ok' : 'error',
          `${updated.label}: test read ${label === 'ok' ? 'passed' : label}`,
        )
        setReload((n) => n + 1)
        onMutated?.()
      } catch (err) {
        onNotify('error', errorMessage(err))
      } finally {
        setTesting(null)
      }
    },
    [onNotify, onMutated],
  )

  const enabled = useMemo(() => (data?.connectors ?? []).filter((c) => c.enabled), [data])
  const available = useMemo(() => (data?.connectors ?? []).filter((c) => !c.enabled), [data])
  const attentionList = useMemo(() => enabled.filter(isAttentionConnector), [enabled])
  const healthyCount = useMemo(() => enabled.filter((c) => c.status === 'healthy').length, [enabled])

  const shownConnected = useMemo(() => {
    const needle = searchKey(q.trim())
    return enabled.filter((c) => {
      if (filter === 'healthy' && c.status !== 'healthy') return false
      if (filter === 'attention' && !isAttentionConnector(c)) return false
      if (!needle) return true
      return (
        searchKey(c.label).includes(needle) ||
        c.apps.some((a) => searchKey(appLabel(a)).includes(needle))
      )
    })
  }, [enabled, filter, q])

  if (error && !data) {
    return (
      <div className="error-box">
        <span>{error}</span>
        <button type="button" className="btn small" onClick={() => setReload((n) => n + 1)}>
          Try again
        </button>
      </div>
    )
  }
  if (!data) return loading ? <div className="panel-state">Loading integrations…</div> : null

  const multiIdp = hasFeature('multi_idp')
  const activeIdp = !multiIdp ? (enabled.find(isDirectoryConnector) ?? null) : null
  const blockedIdpFor = (c: Connector) =>
    activeIdp && isDirectoryConnector(c) && activeIdp.id !== c.id
      ? { id: activeIdp.id, label: activeIdp.label }
      : null
  const attention = attentionList.length
  const firstAttention = attentionList[0] ?? null
  const selectedConnector = data.connectors.find((c) => c.id === selected) ?? null

  return (
    <div className="connectors">
      {attention > 0 && firstAttention && (
        <div className="attn-callout" role="status">
          <div className="attn-callout-body">
            <div className="attn-callout-title">
              {attention === 1
                ? '1 integration needs attention'
                : `${attention} integrations need attention`}
            </div>
            <div className="attn-callout-sub">
              {firstAttention.label}: {firstAttention.status_reason}
            </div>
          </div>
          <div className="attn-callout-actions">
            <button
              type="button"
              className="btn small"
              onClick={() => setFilter((cur) => (cur === 'attention' ? 'all' : 'attention'))}
            >
              {filter === 'attention' ? 'Show all connected' : 'Filter to errors'}
            </button>
            <button
              type="button"
              className="btn small primary"
              onClick={() => openDrawer(firstAttention.id, false)}
            >
              Reconnect {firstAttention.label}
            </button>
          </div>
        </div>
      )}

      <section className="card conn-connected-card" aria-label="Connected integrations">
        <div className="card-head">
          <h2 className="card-title">Connected</h2>
          <span className="card-sub">Operational health across active integrations.</span>
          <span className="count">{shownConnected.length}</span>
        </div>

        <div className="toolbar">
          <div role="group" aria-label="Filter connected integrations" className="filter-group">
            <button
              type="button"
              className={`conn-filter-pill${filter === 'all' ? ' active' : ''}`}
              onClick={() => setFilter('all')}
            >
              All ({enabled.length})
            </button>
            <button
              type="button"
              className={`conn-filter-pill${filter === 'healthy' ? ' active' : ''}`}
              onClick={() => setFilter('healthy')}
            >
              Healthy ({healthyCount})
            </button>
            <button
              type="button"
              className={`conn-filter-pill${filter === 'attention' ? ' active' : ''}`}
              onClick={() => setFilter('attention')}
            >
              Needs attention ({attention})
            </button>
          </div>

          <InputGroup className="field grow search-field">
            <span aria-hidden="true">⌕</span>
            <Input
              type="search"
              aria-label="Search connected integrations"
              placeholder="Search connected integrations…"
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

        {shownConnected.length === 0 ? (
          <EmptyState
            filtered={
              enabled.length === 0
                ? 'No integrations are connected yet. Select Connect on an available integration below.'
                : 'No connected integrations match these filters.'
            }
          />
        ) : (
          <div className="table-wrap">
            <table className="table conn-table">
              <thead>
                <tr>
                  <th>Integration</th>
                  <th>Capabilities proven</th>
                  <th>Tests</th>
                  <th>Last sync</th>
                  <th>Status</th>
                  <th className="align-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {shownConnected.map((connector) => {
                  const { ok, total } = proven(connector)
                  const pct = total > 0 ? Math.round((100 * ok) / total) : 0
                  const isErr = isAttentionConnector(connector)
                  const tests = connectorTests(connector)
                  const lastSync = connector.health?.last_success_at
                    ? formatRelative(connector.health.last_success_at)
                    : '—'
                  const nextPoll = connector.schedule?.next_poll_at
                    ? ` · next ${formatRelative(connector.schedule.next_poll_at)}`
                    : ''

                  return (
                    <tr key={connector.id}>
                      <td>
                        <button
                          type="button"
                          className="conn-name-btn"
                          onClick={() => openDrawer(connector.id, false)}
                        >
                          <span className="tool-cell">
                            <ConnectorLogo connector={connector} size={18} />
                            <span className="row-title">{connector.label}</span>
                          </span>
                        </button>
                      </td>
                      <td>
                        {total > 0 ? (
                          <div className="mini-meter-wrap">
                            <div className="mini-meter" aria-hidden="true">
                              <div
                                className={`mini-meter-fill${isErr ? ' bad' : ''}`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className={`mini-meter-text${isErr ? ' bad' : ''}`}>
                              {ok} of {total}
                            </span>
                          </div>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td>
                        {tests.length > 0 ? (
                          <button
                            type="button"
                            className="link-btn"
                            onClick={() => openDrawer(connector.id, true)}
                          >
                            {tests.length} {tests.length === 1 ? 'test' : 'tests'}
                          </button>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td className="conn-sync-cell">
                        {lastSync}
                        {nextPoll}
                      </td>
                      <td>
                        <ConnectorStatusPill status={connector.status} />
                      </td>
                      <td className="align-right">
                        <span className="conn-row-actions">
                          {data.can_test && (
                            <button
                              type="button"
                              className="btn small ghost"
                              onClick={() => void runTest(connector.id)}
                              disabled={testing === connector.id}
                            >
                              {testing === connector.id ? 'Testing…' : 'Test read'}
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn small"
                            onClick={() => openDrawer(connector.id, false)}
                          >
                            {isErr ? 'Reconnect' : 'Manage'}
                          </button>
                        </span>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {available.length > 0 && (
        <section className="section">
          <div className="section-head">
            <h2>Available</h2>
            <p>
              Installed integrations that are not yet connected. Select Connect to configure one.
            </p>
            <details className="muted conn-env-details">
              <summary>Use environment variables instead</summary>
              <p>You can also set <code>MUSTER_PLUGINS</code> and its credentials in the deployment.</p>
            </details>
          </div>
          <div className="connector-grid">
            {available.map((connector) => (
              <AvailableConnectorCard
                key={connector.id}
                connector={connector}
                blockedByIdp={blockedIdpFor(connector)}
                onOpen={() => openDrawer(connector.id, false)}
                onOpenTests={() => openDrawer(connector.id, true)}
              />
            ))}
          </div>
        </section>
      )}

      <section className="section">
        <CoverageGaps version={version} />
      </section>

      <ConnectorDrawer
        connector={selectedConnector}
        canTest={data.can_test}
        testing={testing !== null && testing === selected}
        onTest={(id) => void runTest(id)}
        onClose={() => {
          setSelected(null)
          setDrawerTestsOpen(false)
        }}
        canWrite={data.can_write}
        keyConfigured={data.secret_key_configured}
        fileRefsEnabled={data.file_refs_enabled}
        blockedByIdp={selectedConnector ? blockedIdpFor(selectedConnector) : null}
        initialTestsOpen={drawerTestsOpen}
        onSaved={(updated, text) => {
          setData((current) =>
            current
              ? { ...current, connectors: current.connectors.map((c) => (c.id === updated.id ? updated : c)) }
              : current,
          )
          onNotify('ok', text)
          setReload((n) => n + 1)
          onMutated?.()
        }}
        onError={(text) => onNotify('error', text)}
      />
    </div>
  )
}

interface AvailableConnectorCardProps {
  connector: Connector
  blockedByIdp?: { id: string; label: string } | null
  onOpen: () => void
  onOpenTests: () => void
}

function AvailableConnectorCard({
  connector,
  blockedByIdp,
  onOpen,
  onOpenTests,
}: AvailableConnectorCardProps) {
  const missing = connector.settings.filter((s) => s.required && !s.configured)
  const tests = connectorTests(connector)
  return (
    <article className="connector-card muted-card">
      <header className="connector-card-head">
        <span className="connector-logo">
          <ConnectorLogo connector={connector} />
        </span>
        <div className="connector-title">
          <h3>{connector.label}</h3>
          <span className="list-sub connector-apps">
            {connector.apps.length > 0 ? (
              connector.apps.map((app) => (
                <span key={app} className="tool-cell">
                  <ToolIcon tool={toolForApp(app)} size={13} />
                  <span>{appLabel(app)}</span>
                </span>
              ))
            ) : (
              <span className="tool-cell">
                <ToolIcon tool={toolForApp(connector.id)} size={13} />
                <span>{connector.id === 'demo_data' ? 'Sample data' : appLabel(connector.id)}</span>
              </span>
            )}
            {connector.source === 'entry_point' && <span>· third-party</span>}
          </span>
        </div>
        {tests.length > 0 && (
          <button
            type="button"
            className="pill brand conn-unlocks-pill"
            onClick={onOpenTests}
          >
            Unlocks {tests.length} {tests.length === 1 ? 'test' : 'tests'}
          </button>
        )}
      </header>

      <p className="connector-desc">{connector.description}</p>

      <p className="hint">
        {missing.length > 0
          ? `Requires ${missing.map((s) => s.label ?? s.name).join(', ')}. Select Connect to configure.`
          : 'Configured, not yet active. Select Connect to enable.'}
      </p>
      {blockedByIdp && (
        <p className="hint">
          Muster Team required for multiple IdPs — disable {blockedByIdp.label} to switch.
        </p>
      )}

      <footer className="connector-actions">
        <button
          type="button"
          className="btn small primary"
          onClick={onOpen}
          aria-label={`Connect ${connector.label}`}
        >
          Connect
        </button>
      </footer>
    </article>
  )
}
