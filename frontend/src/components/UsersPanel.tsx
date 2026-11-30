import { useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { formatRelative, searchKey } from '../format'
import { label } from '../labels'
import type { ManagedUser, UsersResponse } from '../types'
import { FormDialog } from './FormDialog'
import { RowMenu } from './RowMenu'

type Pending =
  | { kind: 'disable'; user: ManagedUser }
  | { kind: 'sessions'; user: ManagedUser }

interface UsersPanelProps {
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

export function UsersPanel({ onNotify }: UsersPanelProps) {
  const [data, setData] = useState<UsersResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [q, setQ] = useState('')
  const [pending, setPending] = useState<Pending | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .users()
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
  }, [reload])

  if (error && !data) return <div className="error-box"><span>{error}</span></div>
  if (!data) return <div className="panel-state">Loading users…</div>

  const needle = searchKey(q.trim())
  const shown = data.users.filter((u) => !needle || searchKey(u.email).includes(needle) || searchKey(u.name).includes(needle))
  const name = (u: ManagedUser) => u.name || u.email

  const run = async (action: () => Promise<unknown>, done: string) => {
    setBusy(true)
    try {
      await action()
      onNotify('ok', done)
      setPending(null)
      setReload((n) => n + 1)
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="exceptions">
      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Local accounts</h2>
          <span className="count">{data.users.length}</span>
          <label className="field search-field users-search">
            <span>Search</span>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or email" aria-label="Search users" />
          </label>
        </div>
        <p className="hint users-hint">
          Local accounts are managed with the server command line (<code>python -m muster.admin</code>).
        </p>
        {shown.length === 0 ? (
          <div className="empty">{needle ? 'No users match this search.' : 'No user accounts yet.'}</div>
        ) : (
          <div className="table-wrap">
            <table className="users-table">
              <thead>
                <tr>
                  <th>User</th>
                  <th>Role</th>
                  <th>Last sign-in</th>
                  <th>Status</th>
                  <th>Sessions</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((u) => {
                  const items = data.can_write
                    ? [
                        ...(!u.is_me
                          ? [u.disabled
                              ? { key: 'enable', text: 'Enable', run: () => void run(() => api.changeUser(u.id, { disabled: false }), `You enabled ${name(u)}`) }
                              : { key: 'disable', text: 'Disable', run: () => setPending({ kind: 'disable', user: u }) }]
                          : []),
                        ...(!u.is_me && u.sessions > 0
                          ? [{ key: 'sessions', text: 'End all sessions', run: () => setPending({ kind: 'sessions', user: u }) }]
                          : []),
                      ]
                    : []
                  return (
                    <tr key={u.id} className={u.disabled ? 'muted-row' : undefined}>
                      <td>
                        <div className="cell-title">
                          {name(u)}
                          {u.is_me && <span className="pill neutral users-you">You</span>}
                        </div>
                        {u.name && <div className="list-sub">{u.email}</div>}
                      </td>
                      <td>
                        <strong>{label('role', u.role)}</strong>
                      </td>
                      <td className="muted">{u.last_login_at ? formatRelative(u.last_login_at) : '—'}</td>
                      <td>
                        <span className={`pill ${u.disabled ? 'neutral' : 'ok'}`}>
                          <span className="pill-dot" aria-hidden="true" />
                          {u.disabled ? 'Disabled' : 'Active'}
                        </span>
                      </td>
                      <td className="muted">{u.sessions}</td>
                      <td className="align-right">
                        <RowMenu label={`Actions for ${name(u)}`} items={items} />
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {pending?.kind === 'disable' && (
        <FormDialog
          title={`Disable ${name(pending.user)}`}
          description="This user will no longer be able to sign in. Active sessions end immediately."
          onClose={() => setPending(null)}
          onSubmit={() => void run(() => api.changeUser(pending.user.id, { disabled: true }), `Disabled ${name(pending.user)}`)}
          submitLabel="Disable"
          pending={busy}
        >
          <p className="dialog-note">You can re-enable this user later. Tenant API tokens continue to work.</p>
        </FormDialog>
      )}
      {pending?.kind === 'sessions' && (
        <FormDialog
          title={`End all sessions for ${name(pending.user)}`}
          description={`${pending.user.sessions} active. The user will need to sign in again.`}
          onClose={() => setPending(null)}
          onSubmit={() => void run(() => api.endUserSessions(pending.user.id), `Ended sessions for ${name(pending.user)}`)}
          submitLabel="End all sessions"
          pending={busy}
        >
          <p className="dialog-note">Recorded in the audit log.</p>
        </FormDialog>
      )}
    </div>
  )
}
