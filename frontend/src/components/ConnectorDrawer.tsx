import { PushMapping } from './PushMapping'
import { ConnectorConfigForm } from './ConnectorConfigForm'
import { useEffect, useState } from 'react'
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from '@ui-sdk/react/drawer'
import { api } from '../api'
import { connectorTests } from '../connectors'
import { formatDateTime, formatRelative } from '../format'
import type { Connector, ConnectorBootstrap, ConnectorCapability, ConnectorCheck } from '../types'
import { ConnectorLogo, ConnectorStatusPill } from './ConnectorBits'
import { ToolIcon } from './ToolIcon'
import { appLabel, label } from '../labels'
import { toolForApp } from '../tools'

const STATE_CLASS: Record<string, string> = {
  ok: 'ok',
  unavailable: 'warn',
  error: 'bad',
  skipped: 'neutral',
  untested: 'neutral',
  not_enabled: 'neutral',
}

const STATE_LABEL: Record<string, string> = {
  ok: 'Proven',
  unavailable: 'Not available',
  error: 'Failing',
  skipped: 'Skipped',
  untested: 'Not tested',
  not_enabled: 'Not connected',
}

import { StatePill } from './StatePill'

/**
 * One capability with the test-read evidence behind it. A capability backed by
 * several checks (e.g. one IAM policy read per scope) lists each one.
 */
function CapabilityRow({ cap, checks, plain = false }: { cap: ConnectorCapability; checks: ConnectorCheck[]; plain?: boolean }) {
  const evidence = checks.filter((check) => check.detail)
  return (
    <li className="cap-row">
      <div className="cap-main">
        <div className="cap-title">
          <strong>{cap.label}</strong>
          {cap.optional && <span className="tag">optional</span>}
        </div>
        <p className="cap-proves">Proves {cap.proves}</p>
        {cap.requirement && <p className="cap-req">Needs {cap.requirement}</p>}
        {evidence.length > 1
          ? evidence.map((check, index) => (
              <p key={`${check.name}-${index}`} className="cap-detail">
                <span className={`dot ${STATE_CLASS[check.state] ?? 'neutral'}`} aria-hidden="true" />
                {check.detail}
              </p>
            ))
          : cap.detail && <p className="cap-detail">{cap.detail}</p>}
      </div>
      {/* Not enabled: the status at the top says it once (design critique, Later 15). */}
      {!plain && <StatePill tone={STATE_CLASS[cap.state]} label={STATE_LABEL[cap.state] ?? label('check', cap.state)} />}
    </li>
  )
}

interface ConnectorDrawerProps {
  connector: Connector | null
  canTest: boolean
  testing: boolean
  onTest: (id: string) => void
  onClose: () => void
  /** connectors:write: change the config in the dashboard. */
  canWrite?: boolean
  keyConfigured?: boolean
  fileRefsEnabled?: boolean
  blockedByIdp?: { id: string; label: string } | null
  initialTestsOpen?: boolean
  onSaved?: (connector: Connector, text: string) => void
  onError?: (text: string) => void
}

export function ConnectorDrawer({
  connector,
  canTest,
  testing,
  onTest,
  onClose,
  canWrite = false,
  keyConfigured = false,
  fileRefsEnabled = false,
  blockedByIdp = null,
  initialTestsOpen = false,
  onSaved,
  onError,
}: ConnectorDrawerProps) {
  // Same beta workaround as the grant drawer: wire Escape explicitly.
  useEffect(() => {
    if (!connector) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [connector, onClose])

  const [bootstrap, setBootstrap] = useState<ConnectorBootstrap | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    setCopied(false)
    if (!connector) {
      setBootstrap(null)
      return
    }
    let cancelled = false
    api
      .connectorBootstrap(connector.id)
      .then((res) => {
        if (!cancelled) setBootstrap(res.bootstrap ?? null)
      })
      .catch(() => {
        if (!cancelled) setBootstrap(null)
      })
    return () => {
      cancelled = true
    }
  }, [connector])

  const test = connector?.last_test ?? null
  const declared = new Set(connector?.capabilities.map((cap) => cap.key) ?? [])
  const checksFor = (key: string) => test?.checks.filter((check) => check.capability === key) ?? []
  // Checks a plugin ran that do not map to a declared capability still count.
  const extraChecks = test?.checks.filter((check) => !check.capability || !declared.has(check.capability)) ?? []

  return (
    <Drawer
      open={connector !== null}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      side="right"
    >
      <DrawerBackdrop className="drawer-backdrop" onClick={onClose} />
      <DrawerContent className="drawer">
        <div className="drawer-head">
          <div className="drawer-head-main">
            {connector && (
              <span className="connector-logo">
                <ConnectorLogo connector={connector} />
              </span>
            )}
            <div>
              <DrawerTitle className="drawer-title">{connector?.label ?? 'Integration'}</DrawerTitle>
              <DrawerDescription className="list-sub">
                {connector ? connector.status_reason : ''}
              </DrawerDescription>
            </div>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close" onClick={onClose}>
            ×
          </DrawerClose>
        </div>

        {connector && (() => {
          const capabilitiesSection = (
            <div className="aside-box">
              <h3>
                Capabilities{' '}
                <span className="muted">
                  {test
                    ? `· tested ${formatRelative(test.at)}${test.by ? ` by ${test.by}` : ''}`
                    : connector.enabled
                      ? '· not tested'
                      : ''}
                </span>
              </h3>
              <ul className="cap-list">
                {connector.capabilities.map((cap) => (
                  <CapabilityRow key={cap.key} cap={cap} checks={checksFor(cap.key)} plain={!connector.enabled} />
                ))}
                {extraChecks.map((check, index) => (
                  <li key={`extra-${check.name}-${index}`} className="cap-row">
                    <div className="cap-main">
                      <div className="cap-title">
                        <strong>{check.name}</strong>
                      </div>
                      {check.detail && <p className="cap-detail">{check.detail}</p>}
                    </div>
                    <StatePill tone={STATE_CLASS[check.state]} label={STATE_LABEL[check.state] ?? label('check', check.state)} />
                  </li>
                ))}
              </ul>
            </div>
          )

          const quickSetupSection = bootstrap ? (
            <details key={`bootstrap-${connector.id}`} className="aside-box" open={!connector.enabled}>
              <summary>
                <strong>Quick setup (zero-trust)</strong>{' '}
                <span className="tag">{bootstrap.estimated_time}</span>
              </summary>
              <div className="bootstrap-body">
                <strong>{bootstrap.title}</strong>
                <p className="hint">{bootstrap.summary}</p>
                {bootstrap.action_url && (
                  <div>
                    <a
                      className="btn small primary"
                      href={bootstrap.action_url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {bootstrap.action_label || 'Open setup'}
                    </a>
                  </div>
                )}
                {bootstrap.steps.length > 0 && (
                  <ol className="bootstrap-steps">
                    {bootstrap.steps.map((step, idx) => (
                      <li key={idx}>{step}</li>
                    ))}
                  </ol>
                )}
                {bootstrap.snippet && (
                  <div>
                    <div className="bootstrap-snippet-head">
                      <span className="hint">{bootstrap.snippet_language || 'snippet'}</span>
                      <button
                        type="button"
                        className="btn small"
                        onClick={() => {
                          void navigator.clipboard.writeText(bootstrap.snippet ?? '').then(() => {
                            setCopied(true)
                            setTimeout(() => setCopied(false), 2000)
                          })
                        }}
                      >
                        {copied ? 'Copied' : 'Copy'}
                      </button>
                    </div>
                    <pre className="bootstrap-snippet-code">
                      <code>{bootstrap.snippet}</code>
                    </pre>
                  </div>
                )}
                {bootstrap.notes && bootstrap.notes.length > 0 && (
                  <ul className="hint bootstrap-notes">
                    {bootstrap.notes.map((note, idx) => (
                      <li key={idx}>{note}</li>
                    ))}
                  </ul>
                )}
              </div>
            </details>
          ) : null

          const configSection = (
            <div className="aside-box">
              <h3>Configuration</h3>
              {canWrite && onSaved && onError ? (
                <ConnectorConfigForm
                  key={`${connector.id}-${connector.config.updated_at ?? 'env'}`}
                  connector={connector}
                  keyConfigured={keyConfigured}
                  fileRefsEnabled={fileRefsEnabled}
                  blockedByIdp={blockedByIdp}
                  onSaved={onSaved}
                  onError={onError}
                />
              ) : (
                <>
                  <p className="hint">Secret values are write-only and hidden after saving.</p>
                  <ul className="setting-list">
                    {connector.settings.length === 0 && <li className="muted">No settings required.</li>}
                    {connector.settings.map((setting) => (
                      <li key={setting.name}>
                        <code>{setting.name}</code>
                        <span className="muted">{setting.required ? 'required' : 'optional'}</span>
                        <span className={`pill ${setting.configured ? 'ok' : setting.required ? 'bad' : 'neutral'}`}>
                          {setting.configured ? 'Set' : 'Not set'}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
              {connector.status_pages.length > 0 && (
                <p className="hint">
                  Status pages:{' '}
                  {connector.status_pages
                    .map((page) => `${appLabel(page.app)}: ${label('status', page.state).toLowerCase()}${page.checked_at ? ` (${formatRelative(page.checked_at)})` : ''}`)
                    .join(', ')}
                </p>
              )}
            </div>
          )

          return (
            <div className="drawer-body">
              <div className="meta-row">
                <ConnectorStatusPill status={connector.status} />
                {connector.apps.map((app) => (
                  <span key={app} className="pill neutral tool-cell">
                    <ToolIcon tool={toolForApp(app)} size={14} />
                    <span>{appLabel(app)}</span>
                  </span>
                ))}
                {connector.enabled && canTest && (
                  <button
                    type="button"
                    className="btn small push-right"
                    onClick={() => onTest(connector.id)}
                    disabled={testing}
                  >
                    {testing ? 'Test in progress…' : 'Test read'}
                  </button>
                )}
              </div>

              {(() => {
                const tests = connectorTests(connector)
                if (tests.length === 0) return null
                const verb = connector.enabled ? 'Powers' : 'Unlocks'
                return (
                  <details
                    key={`tests-${connector.id}-${initialTestsOpen ? 'open' : 'closed'}`}
                    className="tests-tray"
                    open={initialTestsOpen}
                  >
                    <summary>
                      <span className="tests-tray-left">
                        <span className="tests-tray-chev" aria-hidden="true">
                          ▸
                        </span>
                        <span>
                          {verb} {tests.length} verification {tests.length === 1 ? 'test' : 'tests'}
                        </span>
                      </span>
                      <span className="pill brand">
                        {tests.length} {tests.length === 1 ? 'test' : 'tests'}
                      </span>
                    </summary>
                    <ul className="tests-tray-list">
                      {tests.map((item, idx) => (
                        <li key={item.id ?? `${item.title}-${idx}`} className="tests-tray-item">
                          <span>{item.title}</span>
                          <span className="tag">{item.kind}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )
              })()}

              {!connector.enabled && (
                <>
                  {quickSetupSection}
                  {configSection}
                </>
              )}

              {capabilitiesSection}

              {(connector.health || test) && (
                <div className="aside-box">
                  <h3>Health and access</h3>
                  <dl className="kv">
                    {connector.health && (
                      <>
                        <dt>Last good read</dt>
                        <dd>{formatDateTime(connector.health.last_success_at)}</dd>
                        <dt>Last pass</dt>
                        <dd>
                          {connector.health.last_pass_at
                            ? `${formatRelative(connector.health.last_pass_at)} · ${connector.health.last_pass_ok} ok, ${connector.health.last_pass_errors} failed`
                            : '—'}
                        </dd>
                        {connector.health.last_error && (
                          <>
                            <dt>Last error</dt>
                            <dd className="bad-text">
                              {connector.health.last_error}
                              <span className="muted"> · {formatRelative(connector.health.last_error_at)}</span>
                            </dd>
                          </>
                        )}
                      </>
                    )}
                    {test && (
                      <>
                        {test.rate_limit && (
                          <>
                            <dt>Rate limit</dt>
                            <dd>{test.rate_limit}</dd>
                          </>
                        )}
                        <dt>Scopes</dt>
                        <dd>
                          {test.granted_scopes === null
                            ? 'The vendor does not report scopes'
                            : test.granted_scopes.join(', ') || 'none'}
                        </dd>
                        {test.missing_scopes.length > 0 && (
                          <>
                            <dt>Missing scopes</dt>
                            <dd className="bad-text">{test.missing_scopes.join(', ')}</dd>
                          </>
                        )}
                        <dt>Credential expiry</dt>
                        <dd>
                          {test.credential_expires_at
                            ? formatDateTime(test.credential_expires_at)
                            : 'Not reported'}
                        </dd>
                      </>
                    )}
                  </dl>
                </div>
              )}

              {connector.schedule && (
                <div className="aside-box">
                  <h3>Polling</h3>
                  {!connector.schedule.scheduler_enabled && (
                    <p className="hint">Automatic polling is off. Runs only start manually.</p>
                  )}
                  <table className="mini-table">
                    <thead>
                      <tr>
                        <th>Tier</th>
                        <th>Every</th>
                        <th>Last run</th>
                        <th>Next</th>
                      </tr>
                    </thead>
                    <tbody>
                      {connector.schedule.tiers.map((tier) => (
                        <tr key={tier.scope}>
                          <td>{label('tier', tier.scope)}</td>
                          <td>{tier.interval_seconds > 0 ? `${Math.round(tier.interval_seconds / 60)} min` : 'off'}</td>
                          <td>{tier.last_run_at ? formatRelative(tier.last_run_at) : '—'}</td>
                          <td>{tier.next_run_at ? formatRelative(tier.next_run_at) : '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {connector.mapping && (
                <div className="aside-box">
                  <PushMapping
                    connector={connector}
                    canWrite={Boolean(canWrite && onSaved && onError)}
                    onSaved={onSaved ?? (() => undefined)}
                    onError={onError ?? (() => undefined)}
                  />
                </div>
              )}

              {connector.enabled && (
                <>
                  {quickSetupSection}
                  {configSection}
                </>
              )}
            </div>
          )
        })()}
      </DrawerContent>
    </Drawer>
  )
}
