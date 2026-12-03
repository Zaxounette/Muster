import { useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { ErrorBox } from './ErrorBox'
import { formatDate, formatRelative, parseUtc } from '../format'
import { label } from '../labels'
import type { ApiToken } from '../types'
import { FormDialog } from './FormDialog'
import { FormSelect } from './FormSelect'
import { StatusPill } from './StatusPill'

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

interface ApiTokensPanelProps {
  tenant: string
  tenantName?: string
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

type Pending =
  | { kind: 'create' }
  | { kind: 'rotate'; token: ApiToken }
  | { kind: 'revoke'; token: ApiToken }

function expiryNote(expiresAt: string | null, revoked: boolean): { text: string; warn: boolean } | null {
  if (revoked || !expiresAt) return null
  const parsed = parseUtc(expiresAt)
  if (!parsed) return null
  const days = Math.ceil((parsed.getTime() - Date.now()) / 86_400_000)
  if (days <= 0) return { text: 'Expired', warn: true }
  if (days <= 30) return { text: `In ${days} ${days === 1 ? 'day' : 'days'}`, warn: true }
  return null
}

function creatorStatusLabel(status: ApiToken['created_by']['status']): string | null {
  if (status === 'disabled') return 'Disabled'
  if (status === 'removed') return 'Removed from Muster'
  return null
}

export function ApiTokensPanel({ tenant, tenantName, onNotify }: ApiTokensPanelProps) {
  const [tokens, setTokens] = useState<ApiToken[] | null>(null)
  const [roles, setRoles] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState<Pending | null>(null)
  const [busy, setBusy] = useState(false)

  const [name, setName] = useState('')
  const [role, setRole] = useState('viewer')
  const [days, setDays] = useState(90)
  const [newSecret, setNewSecret] = useState<string | null>(null)

  const [reload, setReload] = useState(0)

  useEffect(() => {
    let cancelled = false
    api
      .apiTokens()
      .then((data) => {
        if (cancelled) return
        setTokens(data.tokens)
        setRoles(data.roles)
        if (data.roles.length > 0 && !data.roles.includes(role)) {
          setRole(data.roles[0])
        }
        setError(null)
      })
      .catch((cause) => {
        if (!cancelled) setError(errorMessage(cause))
      })
    return () => {
      cancelled = true
    }
  }, [reload, role])

  const load = () => setReload((n) => n + 1)

  const copySecret = async () => {
    if (!newSecret) return
    try {
      await navigator.clipboard.writeText(newSecret)
      onNotify('ok', 'You copied the token')
    } catch {
      onNotify('error', 'The clipboard is not available. Select the token and copy it.')
    }
  }

  const handleCreate = async () => {
    if (!name.trim()) return
    setBusy(true)
    try {
      const result = await api.createApiToken({
        name: name.trim(),
        role,
        expires_in_days: days,
      })
      setNewSecret(result.secret)
      setName('')
      setPending(null)
      onNotify('ok', `You created the token ${result.token.name}`)
      await load()
    } catch (cause) {
      onNotify('error', errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  const handleRotate = async (token: ApiToken) => {
    setBusy(true)
    try {
      const result = await api.rotateApiToken(token.id)
      setNewSecret(result.secret)
      setPending(null)
      onNotify('ok', `You rotated the token ${token.name}`)
      await load()
    } catch (cause) {
      onNotify('error', errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  const handleRevoke = async (token: ApiToken) => {
    setBusy(true)
    try {
      await api.revokeApiToken(token.id)
      setPending(null)
      onNotify('ok', `Revoked token ${token.name}`)
      await load()
    } catch (cause) {
      onNotify('error', errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  if (error && !tokens) {
    return <ErrorBox error={error} onRetry={load} />
  }
  if (!tokens) {
    return <div className="panel-state">Loading API tokens…</div>
  }

  const activeCount = tokens.filter((t) => !t.revoked).length
  const workspaceLabel =
    tenantName?.trim() || (tenant && !UUID_RE.test(tenant.trim()) ? tenant.trim() : 'this workspace')

  return (
    <div className="tokens-page">
      <p className="tokens-intro">
        API tokens give other tools access to the Muster API for {workspaceLabel}. Tokens belong to {workspaceLabel}, not to a user.
      </p>

      {newSecret && (
        <div className="one-time tokens-secret-banner" role="status">
          <div>
            <strong>Copy this token now. You cannot see it again.</strong>
            <code className="token-secret">{newSecret}</code>
          </div>
          <div className="account-actions">
            <button type="button" className="btn small" onClick={() => void copySecret()}>
              Copy
            </button>
            <button type="button" className="btn ghost small" onClick={() => setNewSecret(null)}>
              Done
            </button>
          </div>
        </div>
      )}

      <div className="tokens-layout">
        <section className="card" aria-labelledby="api-tokens-heading">
          <div className="card-head">
            <div>
              <h2 className="card-title" id="api-tokens-heading">
                API tokens · {activeCount}
              </h2>
              <p className="card-sub">
                Token secrets are shown once when created or rotated.
              </p>
            </div>
            <button
              type="button"
              className="btn primary small card-head-action"
              onClick={() => {
                setName('')
                setDays(90)
                if (roles.length > 0 && !roles.includes(role)) setRole(roles[0])
                setPending({ kind: 'create' })
              }}
            >
              Create a token
            </button>
          </div>

          {tokens.length === 0 ? (
            <div className="empty">
              No API tokens yet. Create one to authenticate external tools with the Muster API.
            </div>
          ) : (
            <div className="table-wrap">
              <table className="users-table tokens-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Access</th>
                    <th>Created by</th>
                    <th>Created</th>
                    <th>Last used</th>
                    <th>Expires</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {tokens.map((t) => {
                    const creatorNote = creatorStatusLabel(t.created_by.status)
                    const expNote = expiryNote(t.expires_at, t.revoked)
                    return (
                      <tr key={t.id} className={t.revoked ? 'muted-row' : undefined}>
                        <td>
                          <div className="cell-title">
                            {t.name}
                            {t.revoked && <StatusPill tone="neutral" label="Revoked" />}
                          </div>
                          <div className="list-sub">
                            <code>{t.prefix}••••</code>
                          </div>
                        </td>
                        <td>
                          <StatusPill tone="neutral" label={label('role', t.role)} dot={false} />
                        </td>
                        <td>
                          <div>{t.created_by.name || t.created_by.email || 'System'}</div>
                          {creatorNote && <div className="list-sub">{creatorNote}</div>}
                        </td>
                        <td className="muted">{formatDate(t.created_at)}</td>
                        <td className="muted">{t.last_used_at ? formatRelative(t.last_used_at) : 'Never'}</td>
                        <td className="muted">
                          <div>{t.expires_at ? formatDate(t.expires_at) : 'Never'}</div>
                          {expNote && (
                            <div className={expNote.warn ? 'list-sub warn-text' : 'list-sub'}>
                              {expNote.text}
                            </div>
                          )}
                        </td>
                        <td className="align-right nowrap">
                          {!t.revoked && (
                            <div className="tokens-row-actions">
                              <button
                                type="button"
                                className="btn ghost small"
                                disabled={busy}
                                onClick={() => setPending({ kind: 'rotate', token: t })}
                              >
                                Rotate
                              </button>
                              <button
                                type="button"
                                className="btn ghost small"
                                disabled={busy}
                                onClick={() => setPending({ kind: 'revoke', token: t })}
                              >
                                Revoke
                              </button>
                            </div>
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

        <aside className="tokens-aside">
          <div className="card tokens-about">
            <h3>About API tokens</h3>
            <p className="list-sub">
              A token keeps working when the user who created it leaves, moves or is removed from Muster.
            </p>
            <p className="list-sub">
              Each token has an expiry date of 1 year or less.
            </p>
            <p className="list-sub">
              Muster records each create, use, rotate and revoke in the audit log.
            </p>
          </div>
          <div className="notice tokens-note">
            Only users with the API tokens permission can see this page and manage tokens. Muster has no personal access tokens.
          </div>
        </aside>
      </div>

      {pending?.kind === 'create' && (
        <FormDialog
          title="Create an API token"
          description="Token secrets are shown once after creation."
          onClose={() => setPending(null)}
          onSubmit={() => void handleCreate()}
          submitLabel="Create token"
          pending={busy}
          disabled={!name.trim()}
        >
          <label className="form-row">
            <span>Name</span>
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="SIEM export"
              maxLength={80}
              autoFocus
            />
          </label>
          <label className="form-row">
            <span>Access</span>
            <FormSelect label="Access" value={role} onChange={(v) => setRole(v)}>
              {roles.map((r) => (
                <option key={r} value={r}>
                  {label('role', r)}
                </option>
              ))}
            </FormSelect>
          </label>
          <label className="form-row">
            <span>Expires in</span>
            <FormSelect label="Expires in" value={days} onChange={(v) => setDays(Number(v))}>
              <option value={30}>30 days</option>
              <option value={90}>90 days</option>
              <option value={180}>180 days</option>
              <option value={365}>365 days</option>
            </FormSelect>
          </label>
        </FormDialog>
      )}

      {pending?.kind === 'rotate' && (
        <FormDialog
          title={`Rotate ${pending.token.name}`}
          description="This creates a new secret and stops the old secret immediately."
          onClose={() => setPending(null)}
          onSubmit={() => void handleRotate(pending.token)}
          submitLabel="Rotate token"
          pending={busy}
        >
          <p className="dialog-note">
            Update every tool that uses this token with the new secret.
          </p>
        </FormDialog>
      )}

      {pending?.kind === 'revoke' && (
        <FormDialog
          title={`Revoke ${pending.token.name}`}
          description="Tools that use this token lose access immediately."
          onClose={() => setPending(null)}
          onSubmit={() => void handleRevoke(pending.token)}
          submitLabel="Revoke token"
          pending={busy}
        >
          <p className="dialog-note">
            You cannot undo this action. Create a new token if you need access again.
          </p>
        </FormDialog>
      )}
    </div>
  )
}
