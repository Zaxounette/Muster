import { useEffect, useRef, useState } from 'react'
import { Input } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { getSlot } from '../extensions'
import { ErrorBox } from './ErrorBox'
import { formatDateTime } from '../format'
import { BaselineEditor } from './BaselineEditor'
import { BaselinesTable } from './BaselinesTable'
import { useUrlParam } from '../router'
import { toolForApp } from '../tools'
import type {
  BaselinesResponse,
  DiscoverBaselinesResponse,
  DiscoveredBaseline,
  LiveSpec,
  SpecAccessRow,
  SpecDiff,
  SpecVersionInfo,
} from '../types'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'
import { appLabel as appName, label } from '../labels'

const RISK_CLASS: Record<string, string> = { high: 'bad', medium: 'warn', low: 'neutral' }
const CHANGE_CLASS: Record<string, string> = { added: 'ok', removed: 'bad', modified: 'warn' }

const SOURCE_LABEL: Record<SpecVersionInfo['source'], string> = {
  file: 'Imported from the file',
  ui: 'Published in the product',
  api: 'Published with the API',
  restore: 'Restored',
}

interface BaselinesPanelProps {
  canWrite: boolean
  hasFeature?: (feature: string) => boolean
  onNotify: (kind: 'ok' | 'error', text: string) => void
  /** A new version is live: refresh the data that depends on the spec. */
  onPublished: () => void
  /** Optional URL-driven editor target ('new' or baseline id). */
  editingId?: string | 'new' | null
  /** Optional callback to sync editor target with the URL. */
  onEditChange?: (id: string | 'new' | null) => void
}

/**
 * Edit the baselines, see who gains and loses access, then publish a new
 * version.
 */
export function BaselinesPanel({
  canWrite,
  hasFeature = () => false,
  onNotify,
  onPublished,
  editingId,
  onEditChange,
}: BaselinesPanelProps) {
  const [live, setLive] = useState<LiveSpec | null>(null)
  const [versions, setVersions] = useState<SpecVersionInfo[]>([])
  const [baselinesData, setBaselinesData] = useState<BaselinesResponse | null>(null)
  const [baselinesError, setBaselinesError] = useState<string | null>(null)
  const [connectorApps, setConnectorApps] = useState<string[]>([])
  const [internalEditing, setInternalEditing] = useState<string | 'new' | null>(null)
  const [draft, setDraft] = useState('')
  const [diff, setDiff] = useState<SpecDiff | null>(null)
  const [diffDirty, setDiffDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const [reason, setReason] = useState('')
  // Set when the draft is an old version loaded from the history.
  const [restoreFrom, setRestoreFrom] = useState<{ version: number; yaml: string } | null>(null)
  const [reload, setReload] = useState(0)
  // The structured view is the default (design critique, Later 12); YAML is
  // the second view. Both change the same spec.
  const [mode, setMode] = useUrlParam('mode', 'list')
  // What the structured editor drafted, for the preview's heading.
  const [drafted, setDrafted] = useState<string | null>(null)
  const [discovered, setDiscovered] = useState<DiscoverBaselinesResponse | null>(null)
  const [discoverOpen, setDiscoverOpen] = useState(false)
  const [discovering, setDiscovering] = useState(false)
  const [addingId, setAddingId] = useState<string | null>(null)
  const previewTop = useRef<HTMLDivElement>(null)

  const activeEditing = editingId !== undefined ? editingId : internalEditing
  const setEditing = (next: string | 'new' | null) => {
    if (editingId === undefined) setInternalEditing(next)
    onEditChange?.(next)
  }

  useEffect(() => {
    let cancelled = false
    Promise.all([api.specLive(), api.specVersions()])
      .then(([body, history]) => {
        if (cancelled) return
        setLive(body)
        setDraft(body.yaml)
        setVersions(history.versions)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    api
      .baselines()
      .then((body) => {
        if (cancelled) return
        setBaselinesData(body)
        setBaselinesError(null)
      })
      .catch((err) => {
        if (!cancelled) setBaselinesError(errorMessage(err))
      })
    api
      .connectors()
      .then((body) => {
        if (!cancelled) setConnectorApps(body.connectors.filter((c) => c.enabled).flatMap((c) => c.apps))
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [reload])

  const changeDraft = (next: string) => {
    setDraft(next)
    setDiff(null)
  }

  const preview = async (text: string = draft) => {
    setPending(true)
    setError(null)
    try {
      setDiff(await api.specPreview(text))
      setDiffDirty(false)
    } catch (err) {
      setDiff(null)
      setError(errorMessage(err))
    } finally {
      setPending(false)
    }
  }

  const publish = async () => {
    if (!live) return
    setPending(true)
    setError(null)
    const base = live.version?.version ?? null
    try {
      const result =
        restoreFrom && restoreFrom.yaml === draft
          ? await api.specRestore(restoreFrom.version, reason, base)
          : await api.specPublish(draft, reason, base)
      onNotify(
        'ok',
        result.created
          ? `Published version ${result.version.version}. Active on the next run.`
          : 'No spec changes — skipped creating a new version.',
      )
      setDiff(null)
      setDiffDirty(false)
      setReason('')
      setRestoreFrom(null)
      setDrafted(null)
      setEditing(null)
      setReload((n) => n + 1)
      onPublished()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setPending(false)
    }
  }

  const loadVersion = async (version: number) => {
    try {
      const body = await api.specVersion(version)
      if (body.yaml === undefined) return
      setRestoreFrom({ version, yaml: body.yaml })
      setMode('yaml')
      changeDraft(body.yaml)
      setReason(`Restore version ${version}`)
      onNotify('ok', `Loaded version ${version} into the editor. Preview and publish to restore it.`)
    } catch (err) {
      onNotify('error', errorMessage(err))
    }
  }

  const loadFile = async () => {
    try {
      const body = await api.specSource()
      setRestoreFrom(null)
      setMode('yaml')
      changeDraft(body.yaml)
    } catch (err) {
      onNotify('error', errorMessage(err))
    }
  }

  const copyMarkdown = async () => {
    try {
      const body = await api.specPreviewMarkdown(draft)
      await navigator.clipboard.writeText(body.markdown)
      onNotify('ok', 'Preview copied as Markdown.')
    } catch (err) {
      onNotify('error', errorMessage(err))
    }
  }

  const runDiscovery = async () => {
    setDiscoverOpen(true)
    setDiscovering(true)
    setError(null)
    try {
      setDiscovered(await api.discoverBaselines())
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setDiscovering(false)
    }
  }

  const addDiscoveredToDraft = async (candidate: DiscoveredBaseline) => {
    setAddingId(candidate.id)
    setError(null)
    try {
      const res = await api.baselineDraft(candidate.id, {
        when: candidate.when,
        grant: candidate.grants.map((g) => ({ app: g.app, group: g.group, role: g.role })),
      })
      setRestoreFrom(null)
      setDrafted(`Added discovered baseline ${candidate.id}`)
      setDraft(res.yaml)
      setDiff(null)
      await preview(res.yaml)
      previewTop.current?.scrollIntoView({ block: 'start' })
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setAddingId(null)
    }
  }

  if (!live) {
    return error ? (
      <ErrorBox error={error} onRetry={() => setReload((n) => n + 1)} />
    ) : (
      <div className="panel-state">Loading baselines…</div>
    )
  }

  const edited = draft !== live.yaml
  const isLocked = Boolean((live as LiveSpec & { locked?: boolean }).locked)
  const specLockSlot = hasFeature('team_mode') ? getSlot('baselines_spec_lock') : null
  const writable = canWrite && !isLocked
  const current = live.version
  const gate = diff?.publish
  const reasonOk = !gate?.needs_reason || reason.trim().length >= 5
  const canPublish =
    writable && edited && diff !== null && diff.summary.changed && gate !== undefined && gate.blocked.length === 0
  const allApps = [
    ...new Set([...connectorApps, ...(baselinesData?.baselines.flatMap((b) => b.grant.map((g) => g.app)) ?? [])]),
  ].sort()
  const editingRow =
    activeEditing && activeEditing !== 'new'
      ? baselinesData?.baselines.find((b) => b.id === activeEditing) ?? null
      : null

  if (activeEditing !== null && mode !== 'yaml') {
    if (activeEditing !== 'new' && !baselinesData) {
      return baselinesError ? (
        <ErrorBox error={baselinesError} onRetry={() => setReload((n) => n + 1)} />
      ) : (
        <div className="panel-state">Loading baseline…</div>
      )
    }
    if (activeEditing !== 'new' && baselinesData && !editingRow) {
      return (
        <div className="rcp">
          <nav className="rcp-crumb" aria-label="Breadcrumb">
            <button type="button" className="link-btn" onClick={() => setEditing(null)}>
              ← Baselines
            </button>
          </nav>
          <div className="error-box">
            <span>Baseline "{activeEditing}" was not found.</span>
          </div>
        </div>
      )
    }
    return (
      <div className="baselines">
        <BaselineEditor
          key={activeEditing}
          row={editingRow}
          apps={allApps}
          names={baselinesData?.baselines.map((b) => b.id) ?? []}
          writable={writable}
          nextVersion={(current?.version ?? 0) + 1}
          diff={diff}
          diffDirty={diffDirty}
          reason={reason}
          publishing={pending}
          error={error}
          onReasonChange={setReason}
          onEdited={() => setDiffDirty(true)}
          onDraft={async (yaml, what) => {
            setRestoreFrom(null)
            setDrafted(what)
            setDraft(yaml)
            setDiff(null)
            await preview(yaml)
          }}
          onPublish={() => publish()}
          onClose={() => {
            setEditing(null)
            setDrafted(null)
            setDiffDirty(false)
            setError(null)
            setReason('')
            changeDraft(live.yaml)
          }}
          onOpenYaml={() => {
            setEditing(null)
            setMode('yaml')
          }}
          onNotify={onNotify}
        />
        {diff && !diffDirty && <DiffView diff={diff} onCopy={() => void copyMarkdown()} />}
      </div>
    )
  }

  return (
    <div className="baselines">
      <p className="rc-summary">
        Edit baselines below, preview the impact, and publish a new version. Changes take effect on the next test run.
        {!canWrite && ' Your role can preview changes, but cannot publish.'}
      </p>

      {specLockSlot &&
        specLockSlot({
          live,
          canWrite,
          canAdmin: canWrite,
          onChanged: () => setReload((n) => n + 1),
          onNotify,
        })}

      {live.file_differs && (
        <div className="notice-box">
          <span>
            {live.path} differs from the live version. The live version is currently active.
          </span>
          <button type="button" className="btn small" onClick={() => void loadFile()}>
            Load file into editor
          </button>
        </div>
      )}

      {mode !== 'yaml' && (
        <>
          <BaselinesTable
            data={baselinesData}
            error={baselinesError}
            writable={writable}
            onEdit={(id) => {
              setDiff(null)
              setDiffDirty(false)
              setError(null)
              setReason('')
              setEditing(id)
            }}
            onOpenYaml={() => setMode('yaml')}
            onDiscover={() => void runDiscovery()}
            discoverLoading={discovering}
          />
          {discoverOpen && (
            <section className="card" aria-label="Discovered baselines">
              <div className="card-head">
                <h2 className="card-title">Discovered baselines</h2>
                <span className="card-sub">
                  {discovered
                    ? `${discovered.summary.total_candidates} candidate(s) from ${discovered.summary.active_people} active users · ${discovered.summary.uncovered_candidates} uncovered`
                    : 'Analyzing active directory cohorts and app memberships…'}
                </span>
                <span className="bl-head-actions">
                  <button type="button" className="btn small ghost" onClick={() => setDiscoverOpen(false)}>
                    Close
                  </button>
                </span>
              </div>
              {discovering && !discovered && <div className="panel-state">Discovering baselines…</div>}
              {discovered && discovered.candidates.length === 0 && (
                <p className="hint">No cohorts met the minimum size and confidence threshold.</p>
              )}
              {discovered && discovered.candidates.length > 0 && (
                <ul className="pane-list">
                  {discovered.candidates.map((candidate) => (
                    <li key={candidate.id} className="pane-row">
                      <div className="pane-row-head">
                        <strong>{candidate.id}</strong>
                        <span className="pill ok">
                          {Math.round(candidate.confidence * 100)}% · {candidate.cohort_size} users
                        </span>
                        {candidate.already_covered && <span className="tag">Already covered</span>}
                        {writable && (
                          <button
                            type="button"
                            className="btn small primary"
                            disabled={addingId === candidate.id}
                            onClick={() => void addDiscoveredToDraft(candidate)}
                          >
                            {addingId === candidate.id ? 'Adding…' : 'Add to draft'}
                          </button>
                        )}
                      </div>
                      <p className="mono">{candidate.when}</p>
                      <div className="person-tags">
                        {candidate.grants.map((g) => (
                          <span key={`${g.app}/${g.group}`} className="tag">
                            {appName(g.app)}/{g.group} ({Math.round(g.confidence * 100)}% · {g.matched_count}/{g.cohort_size})
                          </span>
                        ))}
                      </div>
                      {candidate.grants.map((g) => (
                        <div key={`details-${g.app}-${g.group}`}>
                          {g.missing_users.length > 0 && (
                            <details>
                              <summary className="warn-text">
                                {g.missing_users.length} missing from {appName(g.app)}/{g.group} — likely broken onboarding
                              </summary>
                              <ul className="hint">
                                {g.missing_users.map((u) => (
                                  <li key={u.email}>
                                    {u.name} ({u.email})
                                  </li>
                                ))}
                              </ul>
                            </details>
                          )}
                          {g.outlier_users.length > 0 && (
                            <details>
                              <summary className="hint">
                                {g.outlier_users.length} outside rule in {appName(g.app)}/{g.group} — likely stale access after a role change
                              </summary>
                              <ul className="hint">
                                {g.outlier_users.map((u) => (
                                  <li key={u.email}>
                                    {u.name} ({u.email})
                                  </li>
                                ))}
                              </ul>
                            </details>
                          )}
                        </div>
                      ))}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
          {error && (
            <div className="error-box">
              <span>{error}</span>
            </div>
          )}
        </>
      )}

      {mode === 'yaml' && (
      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Baselines as YAML</h2>
          <span className="card-sub">
            {current
              ? `Live version ${current.version} · ${current.created_by} · ${formatDateTime(current.created_at)}`
              : live.path}
          </span>
          <span className="bl-head-actions">
            <button type="button" className="btn" onClick={() => setMode('list')}>
              Structured view
            </button>
          </span>
        </div>
        <div className="spec-editor">
          <textarea
            className="spec-text"
            value={draft}
            onChange={(event) => {
              changeDraft(event.target.value)
            }}
            spellCheck={false}
            aria-label="Spec YAML"
            rows={18}
          />
          <div className="inline-form-actions">
            <span className="hint">
              {restoreFrom && restoreFrom.yaml === draft
                ? `Version ${restoreFrom.version}`
                : edited
                  ? 'Unsaved changes'
                  : 'Matches live spec'}
            </span>
            <button
              type="button"
              className="btn ghost"
              disabled={!edited || pending}
              onClick={() => {
                setRestoreFrom(null)
                changeDraft(live.yaml)
              }}
            >
              Reset
            </button>
            <button type="button" className="btn primary" disabled={pending} onClick={() => void preview(draft)}>
              {pending && !diff ? 'Previewing…' : 'Preview changes'}
            </button>
          </div>
        </div>
        {error && (
          <div className="error-box">
            <span>{error}</span>
          </div>
        )}
      </section>
      )}

      <div ref={previewTop} />
      {diff && drafted && mode !== 'yaml' && (
        <p className="rc-summary">Preview of {drafted}. Read the risks, then publish it with a reason.</p>
      )}

      {diff && writable && edited && diff.summary.changed && gate && (
        <section className="card publish-card">
          <div className="card-head">
            <h2 className="card-title">Publish</h2>
            <span className="card-sub">
              Version {(current?.version ?? 0) + 1} replaces version {current?.version ?? 0}.
            </span>
          </div>
          {gate.blocked.length > 0 ? (
            <div className="error-box">
              <span>Cannot publish this spec: {gate.blocked.join(' ')}</span>
            </div>
          ) : (
            <div className="publish-form">
              <label className="field grow">
                <span>{gate.needs_reason ? 'Reason (required — removes access)' : 'Reason'}</span>
                <Input
                  value={reason}
                  onValueChange={(value) => setReason(value)}
                  placeholder="Describe why you are making this change"
                  maxLength={500}
                  aria-label="Reason for the change"
                />
              </label>
              <button
                type="button"
                className="btn primary"
                disabled={!canPublish || !reasonOk || pending}
                onClick={() => void publish()}
              >
                {pending ? 'Publishing…' : `Publish version ${(current?.version ?? 0) + 1}`}
              </button>
            </div>
          )}
        </section>
      )}

      {diff && <DiffView diff={diff} onCopy={() => void copyMarkdown()} />}

      {versions.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Versions</h2>
            <span className="card-sub">
              Each publish makes a new version. To restore a version, load it.
            </span>
            <span className="count">{versions.length}</span>
          </div>
          <ol className="version-list">
            {versions.map((v) => (
              <li key={v.version} className="version-row">
                <div className="version-main">
                  <div className="version-title">
                    <strong>Version {v.version}</strong>
                    {v.version === current?.version && <StatusPill tone="ok" label="Live" />}
                    <span className="tag">{SOURCE_LABEL[v.source]}</span>
                    {v.restored_from !== null && <span className="tag">From version {v.restored_from}</span>}
                  </div>
                  <p className="version-meta">
                    {v.created_by} · {formatDateTime(v.created_at)}
                    {v.summary.gains !== undefined &&
                      ` · ${v.summary.gains} gained, ${v.summary.losses ?? 0} lost`}
                  </p>
                  {v.reason && <p className="version-reason">{v.reason}</p>}
                </div>
                {v.version !== current?.version && (
                  <button type="button" className="btn small" onClick={() => void loadVersion(v.version)}>
                    Load
                  </button>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  )
}

function DiffView({ diff, onCopy }: { diff: SpecDiff; onCopy: () => void }) {
  const s = diff.summary
  if (!s.changed) {
    return (
      <section className="card">
        <div className="empty">The proposed spec does not change any expected access.</div>
      </section>
    )
  }
  const changed = diff.baselines.filter((b) => b.change !== 'unchanged')
  return (
    <>
      <div className="stat-row diff-stats">
        <div className="stat-card">
          <span className="stat-label">People who lose access</span>
          <span className={`stat-value ${s.people_losing ? 'bad-text' : ''}`}>{s.people_losing}</span>
          <span className="stat-meta muted">{s.losses} {s.losses === 1 ? 'access item' : 'access items'}</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">People who get access</span>
          <span className="stat-value ok">{s.people_gaining}</span>
          <span className="stat-meta muted">{s.gains} {s.gains === 1 ? 'access item' : 'access items'}</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Moves between baselines</span>
          <span className="stat-value">{s.moved}</span>
          <span className="stat-meta muted">Same access, other baseline</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Risks</span>
          <span className={`stat-value ${s.risks.high ? 'bad-text' : s.risks.medium ? 'warn' : ''}`}>
            {s.risks.high + s.risks.medium + s.risks.low}
          </span>
          <span className="stat-meta muted">
            {s.risks.high} high · {s.risks.medium} medium · {s.risks.low} low
          </span>
        </div>
      </div>

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Risks</h2>
          <span className="card-sub">Read these before you publish or merge the change.</span>
          <button type="button" className="btn small push-right" onClick={onCopy}>
            Copy as Markdown
          </button>
        </div>
        {diff.risks.length === 0 ? (
          <div className="empty">The preview found no risks.</div>
        ) : (
          <ul className="exc-list">
            {diff.risks.map((risk) => (
              <li key={`${risk.code}-${risk.message}`} className="exc-row">
                <span className={`pill ${RISK_CLASS[risk.level]}`}>
                  <span className="pill-dot" aria-hidden="true" />
                  {label('risk', risk.level)}
                </span>
                <div className="exc-main">
                  <p className="exc-reason">{risk.message}</p>
                  <p className="exc-meta mono-sm">
                    {risk.code}
                    {risk.baseline_id ? ` · ${risk.baseline_id}` : ''}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {changed.length > 0 && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Changed baselines</h2>
            <span className="count">{changed.length}</span>
          </div>
          <ul className="exc-list">
            {changed.map((b) => (
              <li key={b.id} className="exc-row">
                <div className="exc-main">
                  <div className="exc-title">
                    <strong className="mono-sm">{b.id}</strong>
                    <span className={`pill ${CHANGE_CLASS[b.change] ?? 'neutral'}`}>
                      <span className="pill-dot" aria-hidden="true" />
                      {b.change}
                    </span>
                    <span className="exc-meta">
                      Matched people {b.matched.from ?? '—'} → {b.matched.to ?? '—'}
                    </span>
                  </div>
                  {b.when.from !== b.when.to && (
                    <p className="exc-meta mono-sm">
                      {b.when.from ? <span className="diff-del">- when: {b.when.from}</span> : null}
                      {b.when.to ? <span className="diff-add">+ when: {b.when.to}</span> : null}
                    </p>
                  )}
                  {(b.targets_added.length > 0 || b.targets_removed.length > 0) && (
                    <p className="exc-meta mono-sm">
                      {b.targets_removed.map((t) => <span key={`-${t}`} className="diff-del">- {t}</span>)}
                      {b.targets_added.map((t) => <span key={`+${t}`} className="diff-add">+ {t}</span>)}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <AccessTable title="Access lost" rows={diff.losses} tone="bad" />
      <AccessTable title="Access gained" rows={diff.gains} tone="ok" />
      <AccessTable title="Moves between baselines" rows={diff.moved} tone="neutral" />

      <section className="card">
        <div className="card-head">
          <h2 className="card-title">Expected access for each chain</h2>
        </div>
        <div className="table-wrap">
          <table className="mini-table chain-table">
            <thead>
              <tr>
                <th>Chain</th>
                <th>Now</th>
                <th>After</th>
              </tr>
            </thead>
            <tbody>
              {diff.chains.map((c) => (
                <tr key={c.chain}>
                  <td>{c.chain}</td>
                  <td>{c.from}</td>
                  <td className={c.to > c.from ? 'ok-text' : c.to < c.from ? 'bad-text' : ''}>{c.to}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}

function AccessTable({ title, rows, tone }: { title: string; rows: SpecAccessRow[]; tone: string }) {
  if (rows.length === 0) return null
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">{title}</h2>
        <span className={`count ${tone}`}>{rows.length}</span>
      </div>
      <div className="table-wrap">
        <table className="mini-table">
          <thead>
            <tr>
              <th>Person</th>
              <th>App and group</th>
              <th>Chain</th>
              <th>Baseline</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={`${row.person.id}-${row.app}-${row.path}-${row.group}`}>
                <td>
                  <div className="cell-title">{row.person.name}</div>
                  <div className="list-sub">{row.person.email}</div>
                </td>
                <td>
                  <span className="app-line">
                    <ToolIcon tool={toolForApp(row.app)} size={14} />
                    {appName(row.app)} · {row.group}
                  </span>
                </td>
                <td className="muted">{row.chain}</td>
                <td className="mono-sm">
                  {row.from_baselines ? `${row.from_baselines.join(', ')} → ` : ''}
                  {row.baselines.join(', ')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
