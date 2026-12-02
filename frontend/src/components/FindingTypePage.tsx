import { Switch, SwitchThumb } from '@ui-sdk/react/switch'
import { theIdp } from '../idp'
import { useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { formatRelative } from '../format'
import { appLabel } from '../labels'
import { buildPath, inApp } from '../router'
import type { FindingTypeDetail } from '../types'

// One finding type (v0.59.0): everything about the type that is not about one
// finding. /ui/settings/finding-types/<type id>.

const STEP_LABEL: Record<string, string> = {
  get rule() {
    return `Rule in ${theIdp()}`
  },
  get idp_profile() {
    return `Profile in ${theIdp()}`
  },
  get idp_group() {
    return `Group in ${theIdp()}`
  },
  push: 'Push to the app',
  app_state: 'App',
}

interface FindingTypePageProps {
  typeId: string
  canWrite: boolean
  onBack: () => void
  onOpenRootCause: (product: 'baseline' | 'leavers', id: string) => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onChanged: () => void
}

export function FindingTypePage({ typeId, canWrite, onBack, onOpenRootCause, onNotify, onChanged }: FindingTypePageProps) {
  const [data, setData] = useState<FindingTypeDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .findingType(typeId)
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
  }, [typeId, reload])

  const crumb = (
    <nav className="rcp-crumb" aria-label="Breadcrumb">
      <a href={buildPath('baseline', 'findings')} onClick={inApp(onBack)}>
        Tests
      </a>
      <span aria-hidden="true"> / </span>
      <span>{data?.title ?? typeId}</span>
    </nav>
  )

  if (error && !data) {
    return (
      <div className="rcp">
        {crumb}
        <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
      </div>
    )
  }
  if (!data) return <div className="panel-state">Loading test…</div>

  const access = data.kind === 'access_kind'
  const enabled = data.enabled !== false

  const toggleEnabled = async (next: boolean) => {
    setBusy(true)
    try {
      await api.setCheckEnabled(data.id, next)
      onNotify(
        'ok',
        next
          ? `Activated ${data.title}. Runs on the next sync.`
          : `Deactivated ${data.title}. Open issues close on the next sync.`,
      )
      setReload((n) => n + 1)
      onChanged()
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="rcp">
      {crumb}
      <header className="rcp-head">
        <h2 className="rcp-title">
          <span>{data.title}</span>
        </h2>
        <div className="rcp-meta">
          <span className="tag">{access ? 'Access check' : 'Risk check'}</span>
          {!enabled && <span className="chip neutral">Deactivated · the test does not run</span>}
          {!access && (
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, marginLeft: 'auto' }}>
              <Switch
                className="switch"
                checked={enabled}
                disabled={!canWrite || busy}
                onCheckedChange={(next) => void toggleEnabled(next === true)}
                aria-label={`${data.title} active`}
              >
                <SwitchThumb className="switch-thumb" />
              </Switch>
              <span className="list-sub">{enabled ? 'Active' : 'Deactivated'}</span>
            </label>
          )}
        </div>
      </header>

      <div className="rcp-grid">
        <div className="rcp-main">
          <section className="card rcp-card" aria-labelledby="ft-what">
            <h3 className="rcp-label" id="ft-what">
              What it means
            </h3>
            <p className="rcp-summary">{data.description}</p>
            <div className="rcp-fix">
              <h4>Recommended fix</h4>
              <ol>
                {data.fix.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </div>
          </section>

          <section className="card rcp-card" aria-labelledby="ft-now">
            <h3 className="rcp-label" id="ft-now">
              Now
            </h3>
            {data.now.open_findings === 0 ? (
              <p className="muted">No open finding of this type.</p>
            ) : (
              <>
                <p>
                  {data.now.open_findings} open {data.now.open_findings === 1 ? 'finding' : 'findings'} in{' '}
                  {data.now.root_cause_count} {data.now.root_cause_count === 1 ? 'root cause' : 'root causes'}. First
                  seen {data.now.first_seen ? formatRelative(data.now.first_seen) : '—'}, last seen{' '}
                  {data.now.last_seen ? formatRelative(data.now.last_seen) : '—'}.
                </p>
                <ul className="exc-list">
                  {data.now.root_causes.map((rc) => (
                    <li key={rc.id} className="exc-row">
                      <div className="exc-main">
                        <div className="exc-title">
                          <strong>{access ? `${rc.group} · ${appLabel(rc.app)}` : data.title}</strong>
                        </div>
                        <p className="exc-meta">{rc.affected} affected</p>
                      </div>
                      <div className="exc-actions">
                        <a
                          className="btn small"
                          href={buildPath(rc.product, rc.product === 'leavers' ? 'leaver-findings' : 'findings', rc.id)}
                          onClick={inApp(() => onOpenRootCause(rc.product, rc.id))}
                        >
                          Open the issue
                        </a>
                      </div>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>

        <div className="rcp-side">
          <section className="card rcp-card" aria-labelledby="ft-details">
            <h3 className="rcp-label" id="ft-details">
              Details
            </h3>
            <dl className="rcp-dl">
              {data.step && (
                <>
                  <dt>Where in the chain</dt>
                  <dd>{STEP_LABEL[data.step] ?? data.step}</dd>
                </>
              )}
              <dt>Defined in</dt>
              <dd>{data.defined_in === 'core' ? 'Muster (core catalog)' : `${data.defined_in} connector`}</dd>
              <dt>Reported by</dt>
              <dd>{data.used_by.join(', ') || 'Nothing installed reports it'}</dd>
              <dt>Definition last updated</dt>
              <dd>{data.updated}</dd>
              <dt>Type id</dt>
              <dd>
                <code>{data.id}</code>
              </dd>
            </dl>
          </section>
        </div>
      </div>
    </div>
  )
}
