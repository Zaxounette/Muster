import { useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import {
  Drawer,
  DrawerBackdrop,
  DrawerClose,
  DrawerContent,
  DrawerDescription,
  DrawerTitle,
} from '@ui-sdk/react/drawer'
import { api, errorMessage } from '../api'
import { formatAge, formatDateTime } from '../format'
import { useGrantDetail } from '../hooks'
import { buildPath } from '../router'
import type { ActionKind, GrantDetail } from '../types'
import { ActionDialog } from './ActionDialog'
import { ChainStrip, FlowTrace } from './FlowTrace'
import { ChangeList } from './ChangeList'
import { GrantHistory } from './GrantHistory'
import { StatusChip, TestStatusPill } from './StatusChip'
import { StatusPill } from './StatusPill'
import { appLabel, label, baselineName } from '../labels'

type DialogKind = Exclude<ActionKind, 'reopen'>

const DONE: Record<DialogKind, string> = {
  acknowledge: 'The finding is acknowledged.',
  mute: 'The finding is muted.',
  assign: 'The finding is assigned.',
}

function appDisplayName(app: string): string {
  // One naming rule for apps everywhere; never the raw id ("idp").
  return appLabel(app)
}

/** "38 min of 60 · 22 min left", or "2h 14m · 2.2× the SLA". */
function SlaWindow({ detail }: { detail: GrantDetail }) {
  const age = detail.finding?.age_minutes
  const sla = detail.sla_minutes
  if (age == null || !sla || detail.result === 'conformant') return null
  const over = age > sla
  const ratio = age / sla
  return (
    <div className="gd-sla">
      <div className="gd-sla-text">
        <span className="muted">Time since the change</span>
        <span>
          <strong>{formatAge(age)}</strong>
          {over ? (
            <span className="muted"> · {ratio.toFixed(1)}× the grace window</span>
          ) : (
            <span className="muted">
              {' '}
              of {formatAge(sla)} · {formatAge(sla - age)} left
            </span>
          )}
        </span>
      </div>
      <div className={`gd-sla-bar ${over ? 'over' : 'inside'}`} aria-hidden="true">
        <span style={{ width: `${Math.min(100, Math.round(ratio * 100))}%` }} />
      </div>
    </div>
  )
}

interface GrantDrawerProps {
  grantId: string | null
  onClose: () => void
  canWrite?: boolean
  onNotify?: (kind: 'ok' | 'error', text: string) => void
  onMutated?: () => void
  /** Open the root cause this grant's finding belongs to. */
  onOpenRootCause?: (groupId: string, leaver: boolean) => void
}

export function GrantDrawer({ grantId, onClose, canWrite = false, onNotify, onMutated, onOpenRootCause }: GrantDrawerProps) {
  const { data, error, loading, reload } = useGrantDetail(grantId)
  const [dialog, setDialog] = useState<DialogKind | null>(null)
  // The Escape that closes a dialog must not also close the drawer: both
  // layers see the same key press, so the drawer waits one tick.
  const dialogOpen = useRef(false)
  useEffect(() => {
    if (dialog) {
      dialogOpen.current = true
      return
    }
    const timer = window.setTimeout(() => {
      dialogOpen.current = false
    }, 0)
    return () => window.clearTimeout(timer)
  }, [dialog])

  // ui-sdk is in beta: Escape/outside-press dismissal does not fire for a
  // controlled, triggerless drawer, so we wire those two paths explicitly.
  useEffect(() => {
    if (!grantId || dialog) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !dialogOpen.current) onClose()
    }
    // Capture phase: ui-sdk's content-level handlers must not swallow Escape.
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [grantId, onClose, dialog])

  const finding = data?.finding ?? null
  const leaver = data?.lifecycle === 'leaver'
  // One pill when the result and the proof say the same thing.
  // A risk has no proof level (M1).
  const showProof =
    data && data.kind !== 'risk' && !(data.result === 'unverifiable' && data.verification === 'unverifiable')
  const rcHref = finding
    ? buildPath(leaver ? 'leavers' : 'baseline', leaver ? 'leaver-findings' : 'findings', finding.group_id)
    : '#'

  const openRootCause = (event: MouseEvent) => {
    if (!finding || !onOpenRootCause) return
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    onOpenRootCause(finding.group_id, leaver)
  }

  const submit = async (values: { assignee?: string; note?: string; minutes?: number }) => {
    if (!finding || !dialog) return
    try {
      if (dialog === 'acknowledge') await api.acknowledge(finding.id, { assignee: values.assignee, note: values.note })
      else if (dialog === 'mute') await api.mute(finding.id, { minutes: values.minutes ?? 240, note: values.note })
      else await api.assign(finding.id, { assignee: values.assignee ?? '' })
      onNotify?.('ok', DONE[dialog])
      setDialog(null)
      reload()
      onMutated?.()
    } catch (err) {
      onNotify?.('error', errorMessage(err))
    }
  }

  return (
    <Drawer
      open={grantId !== null}
      onOpenChange={(next) => {
        if (!next && !dialogOpen.current) onClose()
      }}
      side="right"
    >
      <DrawerBackdrop className="drawer-backdrop" onClick={onClose} />
      <DrawerContent className="drawer">
        <div className="drawer-head">
          <div>
            <DrawerTitle className="drawer-title">{data ? data.person.name : 'Access trace'}</DrawerTitle>
            <DrawerDescription className="list-sub">
              {data && data.kind === 'risk' ? (
                <>
                  Risk · {appDisplayName(data.app)}
                </>
              ) : data ? (
                <>
                  {appDisplayName(data.app)} · <span className="mono">{data.group === 'account' ? `${appDisplayName(data.app)} account` : data.group}</span>
                  {data.baseline_id && baselineName(data.baseline_id).toLowerCase() !== data.group.toLowerCase()
                    ? ` · ${baselineName(data.baseline_id)}`
                    : ''}
                </>
              ) : null}
            </DrawerDescription>
          </div>
          <DrawerClose className="icon-btn" aria-label="Close" onClick={onClose}>
            ×
          </DrawerClose>
        </div>

        <div className="drawer-body">
          {error && (
            <div className="error-box">
              <span>{error}</span>
              <button type="button" className="btn small" onClick={reload}>
                Try again
              </button>
            </div>
          )}

          {!data && loading && <div className="panel-state">Loading verification trace…</div>}

          {data && (
            <>
              <section className={`gd-summary result-${data.result}`} aria-label="Summary">
                <div className="meta-row">
                  {data.kind === 'risk' ? (
                    <StatusPill tone="neutral" label="Risk" dot={false} />
                  ) : data.result === 'unverifiable' ? (
                    <span className="pill neutral">
                      <span className="pill-dot" aria-hidden="true" />
                      Not provable
                    </span>
                  ) : (
                    <TestStatusPill result={data.result} phase={data.triage ?? data.phase} />
                  )}
                  {showProof && <StatusChip kind="verification" value={data.verification} />}
                  {data.region && <StatusPill tone="neutral" label={label('region', data.region)} dot={false} />}
                </div>
                {data.summary && <p className="gd-sentence">{data.summary}</p>}
                <SlaWindow detail={data} />
              </section>

              <ChainStrip detail={data} />

              <FlowTrace detail={data} />

              {/* A risk has no change list and no history (M1). */}
              {data.kind !== 'risk' && (
                <>
                  <ChangeList changes={data.changes ?? []} broken={data.result !== 'conformant'} />

                  <GrantHistory
                    history={data.history ?? []}
                    total={data.history_total ?? 0}
                    since={data.history_since ?? null}
                  />
                </>
              )}

              <div className="aside-box">
                <h3>Details</h3>
                <p>
                  <span className="muted">Expected</span> {data.expected ?? '—'}
                </p>
                <p>
                  <span className="muted">Actual</span> {data.actual ?? '—'}
                </p>
                {data.baseline_id && (
                  <p>
                    <span className="muted">Baseline</span> {baselineName(data.baseline_id)}
                  </p>
                )}
                <p>
                  <span className="muted">Updated</span> {formatDateTime(data.updated_at)}
                </p>
              </div>
            </>
          )}
        </div>

        {data && finding && (
          <div className="drawer-foot">
            <a className="btn primary gd-primary" href={rcHref} onClick={openRootCause}>
              Open test
            </a>
            {canWrite && (
              <div className="gd-actions">
                {finding.status === 'open' && (
                  <button type="button" className="btn" onClick={() => setDialog('acknowledge')}>
                    Acknowledge
                  </button>
                )}
                <button type="button" className="btn" onClick={() => setDialog('assign')}>
                  Assign
                </button>
                {(finding.status === 'open' || finding.status === 'acknowledged') && (
                  <button type="button" className="btn" onClick={() => setDialog('mute')}>
                    Mute
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </DrawerContent>

      {dialog && data && finding && (
        <ActionDialog
          kind={dialog}
          target="finding"
          subject={`${data.person.name} · ${appDisplayName(data.app)} · ${data.group}`}
          initialAssignee={finding.assignee}
          initialNote={finding.note}
          onClose={() => setDialog(null)}
          onSubmit={submit}
        />
      )}
    </Drawer>
  )
}
