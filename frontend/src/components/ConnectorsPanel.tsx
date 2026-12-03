import { useCallback, useEffect, useState } from 'react'
import {
  Meter,
  MeterIndicator,
  MeterLabel,
  MeterTrack,
  MeterValue,
} from '@ui-sdk/react/meter'
import { api, errorMessage } from '../api'
import { useCapabilities } from '../capabilitiesContext'
import { formatRelative } from '../format'
import { appLabel } from '../labels'
import { toolForApp } from '../tools'

function isDirectoryConnector(c: Connector): boolean {
  return Boolean(c.provides_directory ?? c.provides.includes('directory'))
}
import type { Connector, ConnectorsResponse } from '../types'
import { proven } from '../connectors'
import { ConnectorLogo, ConnectorStatusPill } from './ConnectorBits'
import { ConnectorDrawer } from './ConnectorDrawer'
import { CoverageGaps } from './CoverageGaps'
import { ToolIcon } from './ToolIcon'

interface ConnectorsPanelProps {
  version: number
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

export function ConnectorsPanel({ version, onNotify }: ConnectorsPanelProps) {
  const { hasFeature } = useCapabilities()
  const [data, setData] = useState<ConnectorsResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [testing, setTesting] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [reload, setReload] = useState(0)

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
      } catch (err) {
        onNotify('error', errorMessage(err))
      } finally {
        setTesting(null)
      }
    },
    [onNotify],
  )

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

  const enabled = data.connectors.filter((c) => c.enabled)
  const available = data.connectors.filter((c) => !c.enabled)
  const multiIdp = hasFeature('multi_idp')
  const activeIdp = !multiIdp ? (enabled.find(isDirectoryConnector) ?? null) : null
  const blockedIdpFor = (c: Connector) =>
    activeIdp && isDirectoryConnector(c) && activeIdp.id !== c.id
      ? { id: activeIdp.id, label: activeIdp.label }
      : null
  const attention =
    (data.summary.degraded ?? 0) + (data.summary.error ?? 0) + (data.summary.misconfigured ?? 0)
  const selectedConnector = data.connectors.find((c) => c.id === selected) ?? null

  const enabledConnectors = data.connectors.filter((c) => c.enabled)
  const untested = enabledConnectors.filter((c) => c.last_test === null).length

  return (
    <div className="connectors">
      {(attention > 0 || untested > 0) && (
        <p className="summary-line" role="status">
          {attention > 0 && <strong>{attention === 1 ? '1 integration needs attention' : `${attention} integrations need attention`}</strong>}
          {attention > 0 && untested > 0 && ' · '}
          {untested > 0 && `${untested} not tested yet`}
        </p>
      )}

      <section className="section">
        <div className="section-head">
          <h2>Connected</h2>
          <p>What each integration can prove now, and when it last read data.</p>
        </div>
        <div className="connector-grid">
          {enabled.map((connector) => (
            <ConnectorCard
              key={connector.id}
              connector={connector}
              canTest={data.can_test}
              testing={testing === connector.id}
              onTest={() => void runTest(connector.id)}
              onOpen={() => setSelected(connector.id)}
            />
          ))}
        </div>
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
              <ConnectorCard
                key={connector.id}
                connector={connector}
                canTest={false}
                testing={false}
                blockedByIdp={blockedIdpFor(connector)}
                onTest={() => undefined}
                onOpen={() => setSelected(connector.id)}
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
        onClose={() => setSelected(null)}
        canWrite={data.can_write}
        keyConfigured={data.secret_key_configured}
        fileRefsEnabled={data.file_refs_enabled}
        blockedByIdp={selectedConnector ? blockedIdpFor(selectedConnector) : null}
        onSaved={(updated, text) => {
          setData((current) =>
            current
              ? { ...current, connectors: current.connectors.map((c) => (c.id === updated.id ? updated : c)) }
              : current,
          )
          onNotify('ok', text)
          setReload((n) => n + 1)
        }}
        onError={(text) => onNotify('error', text)}
      />
    </div>
  )
}

interface ConnectorCardProps {
  connector: Connector
  canTest: boolean
  testing: boolean
  blockedByIdp?: { id: string; label: string } | null
  onTest: () => void
  onOpen: () => void
}

function ConnectorCard({ connector, canTest, testing, blockedByIdp, onTest, onOpen }: ConnectorCardProps) {
  const { ok, total } = proven(connector)
  const missing = connector.settings.filter((s) => s.required && !s.configured)
  const health = connector.health
  return (
    <article className={`connector-card ${connector.enabled ? '' : 'muted-card'}`}>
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
        <ConnectorStatusPill status={connector.status} />
      </header>

      <p className="connector-desc">{connector.description}</p>

      {connector.enabled ? (
        <>
          <dl className="connector-facts">
            <div>
              <dt>Last good read</dt>
              <dd>{health?.last_success_at ? formatRelative(health.last_success_at) : '—'}</dd>
            </div>
            <div>
              <dt>Last pass</dt>
              <dd>
                {health?.last_pass_at
                  ? `${health.last_pass_ok} ok${health.last_pass_errors ? ` · ${health.last_pass_errors} failed` : ''}`
                  : '—'}
              </dd>
            </div>
            <div>
              <dt>Next poll</dt>
              <dd>
                {connector.schedule?.next_poll_at
                  ? formatRelative(connector.schedule.next_poll_at)
                  : connector.schedule?.scheduler_enabled === false
                    ? 'Scheduler off'
                    : '—'}
              </dd>
            </div>
          </dl>

          {total > 0 && (
            <Meter
              className="meter"
              value={ok}
              max={total}
              format={(value: number) => `${value} of ${total}`}
            >
              <div className="meter-head">
                <MeterLabel className="meter-label">
                  Capabilities proven{connector.last_test === null ? ' · not tested yet' : ''}
                </MeterLabel>
                <MeterValue className="meter-value" />
              </div>
              <MeterTrack className="meter-track">
                <MeterIndicator className="meter-indicator" />
              </MeterTrack>
            </Meter>
          )}
          {connector.last_test === null && (
            <p className="hint">Run a test read to verify each capability.</p>
          )}
        </>
      ) : (
        <>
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
        </>
      )}

      <footer className="connector-actions">
        <button
          type="button"
          className={connector.enabled ? 'btn small ghost' : 'btn small primary'}
          onClick={onOpen}
          aria-label={connector.enabled ? undefined : `Connect ${connector.label}`}
        >
          {connector.enabled ? 'Details' : 'Connect'}
        </button>
        {connector.enabled && canTest && (
          <button type="button" className="btn small" onClick={onTest} disabled={testing}>
            {testing ? 'Test in progress…' : 'Test read'}
          </button>
        )}
      </footer>
    </article>
  )
}
