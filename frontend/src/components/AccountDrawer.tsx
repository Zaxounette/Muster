import { useCallback, useEffect, useState } from 'react'
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from '@ui-sdk/react/drawer'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { api, errorMessage } from '../api'
import { getSlot } from '../extensions'
import { formatDateTime, formatRelative, initials } from '../format'
import type { AccountSession, AuditEvent, Me } from '../types'
import { label } from '../labels'
import { useTheme, type ThemePreference } from '../theme'
import { StatusPill } from './StatusPill'
import { FormDialog } from './FormDialog'

type Section = 'profile' | 'sessions' | 'audit'

interface AccountDrawerProps {
  me: Me
  open: boolean
  hasFeature?: (feature: string) => boolean
  onClose: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
  onSignedOut: () => void
  onMutated: () => void
}

function can(me: Me, permission: string): boolean {
  return me.permissions.includes('*') || me.permissions.includes(permission)
}

export function AccountDrawer({
  me,
  open,
  hasFeature = () => false,
  onClose,
  onNotify,
  onSignedOut,
  onMutated,
}: AccountDrawerProps) {
  const [section, setSection] = useState<Section>('profile')
  const [sessions, setSessions] = useState<AccountSession[] | null>(null)
  const [events, setEvents] = useState<AuditEvent[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirmSignOutAll, setConfirmSignOutAll] = useState(false)
  const [theme, setTheme] = useTheme()

  const canManage = me.user.id !== null

  const load = useCallback(async () => {
    if (!canManage) return
    try {
      const sessionResult = await api.sessions()
      setSessions(sessionResult.sessions)
      if (can(me, 'audit:read')) {
        const audit = await api.audit({ limit: 50 })
        setEvents(audit.events)
      } else {
        setEvents([])
      }
    } catch (cause) {
      setError(errorMessage(cause))
    }
  }, [canManage, me])

  useEffect(() => {
    if (!open) return
    // eslint-disable-next-line react/set-state-in-effect
    void load()
  }, [open, load])

  // The controlled, triggerless drawer does not dismiss itself in this beta.
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open, onClose])

  const run = async (action: () => Promise<unknown>, message: string) => {
    setBusy(true)
    try {
      await action()
      onNotify('ok', message)
      await load()
      onMutated()
    } catch (cause) {
      onNotify('error', errorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  const signOut = () => {
    onSignedOut()
  }

  const sections: Array<{ value: Section; label: string }> = [
    { value: 'profile', label: 'Profile' },
    { value: 'sessions', label: 'Sessions' },
  ]
  if (can(me, 'audit:read')) sections.push({ value: 'audit', label: 'Audit' })

  return (
    <Drawer open={open} onOpenChange={(next) => !next && onClose()} side="right">
      <DrawerBackdrop className="drawer-backdrop" onClick={onClose} />
      <DrawerContent className="drawer">
        <div className="drawer-head">
          <div>
            <DrawerTitle className="drawer-title">Account</DrawerTitle>
            <DrawerDescription className="list-sub">
              {me.user.email} · {label('role', me.role)}
            </DrawerDescription>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close">
            ×
          </DrawerClose>
        </div>

        <div className="drawer-body">
          {!canManage && (
            <div className="notice">
              This session uses a static API token. It has no personal account. To use a different credential, sign out.
            </div>
          )}

          {canManage && (
            <SegmentedControl
              aria-label="Account section"
              className="seg account-seg"
              value={section}
              onValueChange={(next) => {
                if (next) setSection(next as Section)
              }}
            >
              <SegmentedControlIndicator className="seg-indicator" />
              {sections.map((item) => (
                <SegmentedControlItem
                  key={item.value}
                  value={item.value}
                  className="seg-item"
                >
                  {item.label}
                </SegmentedControlItem>
              ))}
            </SegmentedControl>
          )}

          {error && <div className="error-box">{error}</div>}

          {section === 'profile' && (
            <section className="account-section">
              <div className="account-hero">
                <span className="account-avatar" aria-hidden="true">
                  {initials(me.user.name || me.user.email)}
                </span>
                <div>
                  <h3>{me.user.name || me.user.email}</h3>
                  <p className="list-sub">{me.user.email}</p>
                </div>
              </div>
              <dl className="account-facts">
                <div>
                  <dt>Role</dt>
                  <dd>{label('role', me.role)}</dd>
                </div>
                <div>
                  <dt>Tenant</dt>
                  <dd>{me.tenant}</dd>
                </div>
                <div>
                  <dt>Signed in with</dt>
                  <dd>{label('principal', me.kind)}</dd>
                </div>
                <div>
                  <dt>Source</dt>
                  <dd>{label('source', me.user.source)}</dd>
                </div>
                <div>
                  <dt>Last login</dt>
                  <dd>{formatDateTime(me.user.last_login_at)}</dd>
                </div>
              </dl>
              <div className="section-head">
                <div>
                  <h3>Theme</h3>
                  <p className="list-sub">Choose Light, Dark, or follow your system preference.</p>
                </div>
                <SegmentedControl
                  aria-label="Theme"
                  className="seg"
                  value={theme}
                  onValueChange={(next) => {
                    if (next) setTheme(next as ThemePreference)
                  }}
                >
                  <SegmentedControlIndicator className="seg-indicator" />
                  <SegmentedControlItem value="light" className="seg-item">Light</SegmentedControlItem>
                  <SegmentedControlItem value="dark" className="seg-item">Dark</SegmentedControlItem>
                  <SegmentedControlItem value="system" className="seg-item">System</SegmentedControlItem>
                </SegmentedControl>
              </div>
              <div className="account-actions">
                <button type="button" className="btn ghost" onClick={signOut}>
                  Sign out
                </button>
              </div>
              {hasFeature('team_mode') &&
                getSlot('account_owner_panel')?.({
                  open,
                  onNotify,
                  onChanged: onMutated,
                })}
            </section>
          )}

          {section === 'sessions' && canManage && (
            <section className="account-section">
              <div className="section-head">
                <div>
                  <h3>Active sessions</h3>
                  <p className="list-sub">
                    When you revoke a session, that browser signs out immediately.
                  </p>
                </div>
                <button
                  type="button"
                  className="btn danger small"
                  disabled={busy}
                  onClick={() =>
                    void run(
                      () => api.revokeAllSessions(true),
                      'The other sessions are signed out',
                    )
                  }
                >
                  Sign out other sessions
                </button>
              </div>

              {sessions === null && <div className="panel-state">Loading sessions…</div>}
              {sessions?.length === 0 && (
                <div className="empty">No active sessions.</div>
              )}
              <ul className="account-list">
                {sessions?.map((session) => (
                  <li key={session.id} className="account-row">
                    <div>
                      <div className="cell-title">
                        {session.current ? 'This browser' : 'Another session'}
                        {session.current && <StatusPill tone="neutral" label="current" dot={false} />}
                      </div>
                      <div className="list-sub">
                        {session.user_agent || 'Unknown device'} · {session.ip || 'No IP address'}
                      </div>
                      <div className="list-sub">
                        last seen {formatRelative(session.last_seen_at)} · expires{' '}
                        {formatDateTime(session.expires_at)}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn ghost small"
                      disabled={busy}
                      onClick={() =>
                        void run(
                          () => api.revokeSession(session.id),
                          session.current
                            ? 'Signed out'
                            : 'Session revoked.',
                        )
                      }
                    >
                      {session.current ? 'Sign out' : 'Revoke'}
                    </button>
                  </li>
                ))}
              </ul>

              <div className="account-actions danger-zone">
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => setConfirmSignOutAll(true)}
                >
                  Sign out everywhere
                </button>
              </div>
              {confirmSignOutAll && (
                <FormDialog
                  title="Sign out all sessions?"
                  description="This signs out every active session, including this browser."
                  submitLabel="Sign out everywhere"
                  pending={busy}
                  onClose={() => setConfirmSignOutAll(false)}
                  onSubmit={(event) => {
                    event.preventDefault()
                    setBusy(true)
                    void api
                      .revokeAllSessions(false)
                      .then(() => {
                        setConfirmSignOutAll(false)
                        onNotify('ok', 'All sessions are signed out')
                        onSignedOut()
                      })
                      .catch((cause: unknown) => onNotify('error', errorMessage(cause)))
                      .finally(() => setBusy(false))
                  }}
                >
                  <p className="muted">You will need to sign in again to continue.</p>
                </FormDialog>
              )}
            </section>
          )}

          {section === 'audit' && can(me, 'audit:read') && (
            <section className="account-section">
              <div className="section-head">
                <div>
                  <h3>Audit log</h3>
                  <p className="list-sub">
                    This log shows recent sign-ins, finding actions, token changes and reconciles.
                  </p>
                </div>
              </div>
              {events === null && <div className="panel-state">Loading audit log…</div>}
              {events?.length === 0 && (
                <div className="empty">There are no audit events yet.</div>
              )}
              <ul className="audit-list">
                {events?.map((event) => (
                  <li key={event.id} className="audit-row">
                    <div className="cell-title mono">{event.action}</div>
                    <div className="list-sub">
                      {event.actor_email} · {formatRelative(event.created_at)}
                    </div>
                    {event.target_id && (
                      <div className="list-sub mono">
                        {event.target_type}: {event.target_id}
                      </div>
                    )}
                    {Object.keys(event.detail).length > 0 && (
                      <code className="audit-detail">
                        {JSON.stringify(event.detail)}
                      </code>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {canManage && section !== 'profile' && (
            <div className="account-actions drawer-signout">
              <button type="button" className="btn ghost" onClick={signOut}>
                Sign out
              </button>
            </div>
          )}
        </div>
      </DrawerContent>
    </Drawer>
  )
}
