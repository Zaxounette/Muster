import { idpTitle, theIdp } from '../idp'
import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { Input } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { appLabel, plural } from '../labels'
import { toolForApp } from '../tools'
import type { AttributeList, BaselineCondition, BaselineGrant, BaselineMatch, BaselineRow, BaselinesResponse, ConditionOp } from '../types'
import { formatRelative } from '../format'
import { AttributePicker } from './AttributePicker'
import { FormSelect } from './FormSelect'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'

// The structured baselines editor (design critique, Later 12, board 8). It
// drafts the whole spec on the server and hands the YAML to the same preview
// and publish flow as "Edit as YAML": both views change the same spec.

const OP_LABEL: Record<ConditionOp, string> = {
  is: 'is',
  is_not: 'is not',
  is_one_of: 'is one of',
  is_not_one_of: 'is not one of',
}
const ATTRIBUTE = /^[A-Za-z_][A-Za-z0-9_]*$/

interface CondRow {
  attribute: string
  op: ConditionOp
  /** Text; for "one of", values separated by commas. */
  value: string
}

interface GrantRow extends BaselineGrant {
  more: boolean
}

function toRows(conditions: BaselineCondition[]): CondRow[] {
  return conditions.map((c) => ({
    attribute: c.attribute,
    op: c.op,
    value: Array.isArray(c.value) ? c.value.join(', ') : c.value,
  }))
}

/** The `when` expression for the rows; null when a row is not complete. */
function buildWhen(rows: CondRow[]): string | null {
  if (rows.length === 0) return null
  const parts: string[] = []
  for (const row of rows) {
    if (!ATTRIBUTE.test(row.attribute) || !row.value.trim()) return null
    if (row.op === 'is' || row.op === 'is_not') {
      parts.push(`${row.attribute} ${row.op === 'is' ? '==' : '!='} ${JSON.stringify(row.value.trim())}`)
    } else {
      const values = row.value.split(',').map((v) => v.trim()).filter(Boolean)
      if (values.length === 0) return null
      parts.push(`${row.attribute} ${row.op === 'is_one_of' ? 'in' : 'not in'} [${values.map((v) => JSON.stringify(v)).join(', ')}]`)
    }
  }
  return parts.join(' and ')
}

function conditionText(c: BaselineCondition): string {
  const value = Array.isArray(c.value) ? c.value.join(', ') : c.value
  return `${c.attribute} ${OP_LABEL[c.op]} ${value}`
}

function grantText(g: BaselineGrant): string {
  const extra = g.role ?? (g.path && g.path !== 'auto' ? g.path : null)
  return extra ? `${g.group} · ${extra}` : g.group
}

interface BaselinesTableProps {
  /** Changes after each publish: the table loads again. */
  version: number
  writable: boolean
  /** The editor drafted a spec: preview it with the same flow as YAML. */
  onDraft: (yaml: string, what: string) => void
  /** The editor closed without a draft: drop any draft. */
  onCancel: () => void
  onOpenYaml: () => void
  onDiscover?: () => void
  discoverLoading?: boolean
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

export function BaselinesTable({ version, writable, onDraft, onCancel, onOpenYaml, onDiscover, discoverLoading = false, onNotify }: BaselinesTableProps) {
  const [data, setData] = useState<BaselinesResponse | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [apps, setApps] = useState<string[]>([])
  const [editing, setEditing] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .baselines()
      .then((body) => {
        if (cancelled) return
        setData(body)
        setError(null)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    // The apps the selected connectors read, when this role can see them.
    api
      .connectors()
      .then((body) => {
        if (!cancelled) setApps(body.connectors.filter((c) => c.enabled).flatMap((c) => c.apps))
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [version])

  if (error && !data) return <div className="error-box"><span>{error}</span></div>
  if (!data) return <div className="panel-state">Loading baselines…</div>

  const allApps = [...new Set([...apps, ...data.baselines.flatMap((b) => b.grant.map((g) => g.app))])].sort()
  const close = () => {
    setEditing(null)
    onCancel()
  }
  const editingRow = editing === 'new' ? null : data.baselines.find((b) => b.id === editing) ?? null

  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">Baselines</h2>
        <span className="card-sub">Rules mapping user attributes to expected access.</span>
        <span className="bl-head-actions">
          {onDiscover && (
            <button type="button" className="btn" disabled={discoverLoading} onClick={onDiscover}>
              {discoverLoading ? 'Discovering…' : 'Discover baselines'}
            </button>
          )}
          <button type="button" className="btn" onClick={onOpenYaml}>
            Edit as YAML
          </button>
          {writable && (
            <button type="button" className="btn primary" disabled={editing === 'new'} onClick={() => setEditing('new')}>
              New baseline
            </button>
          )}
        </span>
      </div>

      <div className="table-wrap">
        <table aria-label="Baselines">
          <thead>
            <tr>
              <th>Baseline</th>
              <th>Who matches</th>
              <th>Gets</th>
              <th>Users</th>
              <th>Failing</th>
              <th>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {editing === 'new' && (
              <tr className="editor-row">
                <td colSpan={6}>
                  <BaselineEditor
                    key="new"
                    row={null}
                    apps={allApps}
                    names={data.baselines.map((b) => b.id)}
                    onDraft={onDraft}
                    onClose={close}
                    onNotify={onNotify}
                  />
                </td>
              </tr>
            )}
            {data.baselines.map((row) => (
              <Fragment key={row.id}>
                <tr className={editing === row.id ? 'editing' : undefined}>
                  <td className="bl-name">
                    {writable && row.conditions !== null && editing === null ? (
                      <button type="button" className="link-btn" onClick={() => setEditing(row.id)}>
                        {row.id}
                      </button>
                    ) : (
                      row.id
                    )}
                  </td>
                  <td>
                    <div className="bl-chips">
                      {row.conditions ? (
                        row.conditions.map((c, i) => (
                          <span key={`${c.attribute}-${i}`} className="bl-chip-wrap">
                            {i > 0 && <span className="bl-and">AND</span>}
                            <span className="bl-chip">{conditionText(c)}</span>
                          </span>
                        ))
                      ) : (
                        <code className="bl-when">{row.when}</code>
                      )}
                    </div>
                  </td>
                  <td>
                    <div className="bl-chips bl-gets">
                      {row.grant.map((g, i) => (
                        <span key={`${g.app}-${g.group}-${i}`} className="bl-chip bl-access">
                          <ToolIcon tool={toolForApp(g.app)} size={14} />
                          <span className="sr-only">{appLabel(g.app)}:</span>
                          {grantText(g)}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="bl-num">{row.people}</td>
                  <td>
                    <StatusPill tone={row.open_findings > 0 ? 'bad' : 'ok'} label={String(row.open_findings)} />
                  </td>
                  <td className="bl-actions">
                    {editing === row.id ? (
                      <span className="muted">Editing</span>
                    ) : row.conditions === null ? (
                      <button type="button" className="btn small" onClick={onOpenYaml} title="This rule needs YAML">
                        Edit in YAML
                      </button>
                    ) : (
                      writable && (
                        <button
                          type="button"
                          className="btn small"
                          aria-label={`Edit ${row.id}`}
                          disabled={editing !== null}
                          onClick={() => setEditing(row.id)}
                        >
                          Edit
                        </button>
                      )
                    )}
                  </td>
                </tr>
                {editing === row.id && (
                  <tr className="editor-row">
                    <td colSpan={6}>
                      <BaselineEditor
                        key={row.id}
                        row={editingRow}
                        apps={allApps}
                        names={data.baselines.map((b) => b.id)}
                        onDraft={onDraft}
                        onClose={close}
                        onNotify={onNotify}
                      />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      <p className="hint bl-foot">
        This view and Edit as YAML change the same spec. Each publish makes a new version. A rule that this view cannot
        show opens in YAML. A publish from this view writes the YAML again, so comments in the YAML go.
      </p>
    </section>
  )
}

interface EditorProps {
  row: BaselineRow | null
  apps: string[]
  names: string[]
  onDraft: (yaml: string, what: string) => void
  onClose: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

function BaselineEditor({ row, apps, names, onDraft, onClose, onNotify }: EditorProps) {
  const [name, setName] = useState(row?.id ?? '')
  const [conds, setConds] = useState<CondRow[]>(() =>
    row?.conditions?.length ? toRows(row.conditions) : [{ attribute: '', op: 'is', value: '' }],
  )
  const [grants, setGrants] = useState<GrantRow[]>(() =>
    row?.grant.length
      ? row.grant.map((g) => ({ ...g, more: Boolean(g.binding || g.scope || g.pool || (g.path && g.path !== 'auto')) }))
      : [{ app: apps[0] ?? '', group: '', role: 'member', more: false }],
  )
  const [match, setMatch] = useState<BaselineMatch | null>(null)
  const [focus, setFocus] = useState(0)
  const [busy, setBusy] = useState(false)
  // #61: the attribute names come from the identity provider's profile schema only.
  const [schema, setSchema] = useState<AttributeList | null>(null)
  const [refreshing, setRefreshing] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .baselineAttributes()
      .then((body) => {
        if (!cancelled) setSchema(body)
      })
      .catch((err) => {
        if (!cancelled) setSchema({ names: [], read_at: null, source: null, error: errorMessage(err), known: false })
      })
    return () => {
      cancelled = true
    }
  }, [])

  const refreshAttributes = async () => {
    setRefreshing(true)
    try {
      const body = await api.baselineAttributesRefresh()
      setSchema(body)
      onNotify(body.error ? 'error' : 'ok', body.error ? 'The system cannot read the attribute list.' : 'The attribute list is up to date.')
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setRefreshing(false)
    }
  }

  const when = useMemo(() => buildWhen(conds), [conds])

  // Live effect: who matches now. Debounced, read-only.
  useEffect(() => {
    let cancelled = false
    const timer = window.setTimeout(() => {
      api
        .baselineMatch(when ?? '')
        .then((body) => {
          if (!cancelled) setMatch(body)
        })
        .catch((err) => {
          if (!cancelled) setMatch({ valid: false, error: errorMessage(err), count: null, people: [], attributes: {} })
        })
    }, 300)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [when])

  const attributes = match?.attributes ?? {}
  const schemaNames = schema?.names ?? []
  // A condition that names an attribute the schema does not have (an older baseline): show it and stop the preview.
  const notInSchema = (attribute: string) => Boolean(schema?.known && attribute && !schemaNames.includes(attribute))
  const focused = conds[focus]
  const suggestions = focused ? (attributes[focused.attribute] ?? []) : []
  const nameTaken = name !== row?.id && names.includes(name)
  const grantsOk = grants.length > 0 && grants.every((g) => g.app && g.group.trim())
  const attrsOk = conds.every((c) => !notInSchema(c.attribute))
  const ready = Boolean(name.trim()) && !nameTaken && when !== null && grantsOk && attrsOk && match?.valid !== false

  const setCond = (i: number, patch: Partial<CondRow>) =>
    setConds((all) => all.map((c, j) => (j === i ? { ...c, ...patch } : c)))
  const setGrant = (i: number, patch: Partial<GrantRow>) =>
    setGrants((all) => all.map((g, j) => (j === i ? { ...g, ...patch } : g)))

  const pick = (value: string) => {
    if (!focused) return
    if (focused.op === 'is_one_of' || focused.op === 'is_not_one_of') {
      const values = focused.value.split(',').map((v) => v.trim()).filter(Boolean)
      if (!values.includes(value)) setCond(focus, { value: [...values, value].join(', ') })
    } else {
      setCond(focus, { value })
    }
  }

  const preview = async () => {
    if (!ready || when === null) return
    setBusy(true)
    try {
      const body = await api.baselineDraft(name.trim(), {
        when,
        grant: grants.map(({ more: _more, ...g }) => g),
        previous_id: row?.id ?? null,
      })
      onDraft(body.yaml, row ? `the change to ${row.id}` : `the new baseline ${name.trim()}`)
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (!row) return
    setBusy(true)
    try {
      const body = await api.baselineDraft(row.id, { remove: true, previous_id: row.id })
      onDraft(body.yaml, `the removal of ${row.id}`)
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const editorRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    editorRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [])

  return (
    <div className="bl-editor" ref={editorRef}>
      <div className="bl-form">
        <label className="form-row bl-name-row">
          <span>Name</span>
          <Input value={name} onValueChange={(v) => setName(v.toLowerCase())} maxLength={80} placeholder="support-l1" />
        </label>
        {nameTaken && <p className="field-error">A baseline named {name} exists.</p>}

        <div className="bl-attr-head">
          <h3 className="bl-label">Who matches</h3>
          <button type="button" className="btn small" disabled={refreshing} onClick={() => void refreshAttributes()}>
            {refreshing ? 'Refresh in progress…' : 'Refresh attributes'}
          </button>
        </div>
        <p className="muted bl-attr-status" aria-live="polite">
          {schema === null
            ? 'Loading attributes…'
            : schema.read_at
              ? `Attributes from the ${idpTitle()} profile schema, read ${formatRelative(schema.read_at)}.`
              : `No attribute list yet. Select Refresh attributes to read the ${idpTitle()} profile schema.`}
        </p>
        {schema?.error && (
          <p className="field-error bl-attr-error">
            The system cannot read the attribute list: {schema.error}
          </p>
        )}
        {conds.map((c, i) => (
          <div className="bl-cond" key={i} onFocusCapture={() => setFocus(i)}>
            <span className="bl-where">{i === 0 ? 'Where' : 'AND'}</span>
            <AttributePicker
              label={`Attribute ${i + 1}`}
              names={schemaNames}
              value={c.attribute}
              onChange={(v) => setCond(i, { attribute: v })}
            />
            <FormSelect label={`Operator ${i + 1}`} value={c.op} onChange={(v) => setCond(i, { op: v as ConditionOp })}>
              {(Object.keys(OP_LABEL) as ConditionOp[]).map((op) => (
                <option key={op} value={op}>
                  {OP_LABEL[op]}
                </option>
              ))}
            </FormSelect>
            <Input
              value={c.value}
              onValueChange={(v) => setCond(i, { value: v })}
              placeholder={c.op.endsWith('one_of') ? 'Value, value' : 'Value'}
              aria-label={`Value ${i + 1}`}
            />
            <button
              type="button"
              className="btn ghost small"
              aria-label={`Remove condition ${i + 1}`}
              disabled={conds.length === 1}
              onClick={() => setConds((all) => all.filter((_, j) => j !== i))}
            >
              ×
            </button>
            {notInSchema(c.attribute) && (
              <p className="field-error bl-cond-error">
                {idpTitle()} has no attribute named {c.attribute}. Choose an attribute from the list.
              </p>
            )}
          </div>
        ))}
        <button
          type="button"
          className="btn small"
          onClick={() => setConds((all) => [...all, { attribute: '', op: 'is', value: '' }])}
        >
          Add a condition
        </button>

        <h3 className="bl-label">Gets</h3>
        {grants.map((g, i) => (
          <div className="bl-grant" key={i}>
            <div className="bl-grant-main">
              <FormSelect label={`App ${i + 1}`} value={g.app} onChange={(v) => setGrant(i, { app: v })}>
                {!g.app && <option value="">Choose an app</option>}
                {[...new Set([...apps, g.app].filter(Boolean))].map((a) => (
                  <option key={a} value={a}>
                    {appLabel(a)}
                  </option>
                ))}
              </FormSelect>
              <Input value={g.group} onValueChange={(v) => setGrant(i, { group: v })} placeholder="Group" aria-label={`Group ${i + 1}`} />
              <Input value={g.role ?? ''} onValueChange={(v) => setGrant(i, { role: v })} placeholder="Role" aria-label={`Role ${i + 1}`} />
              <button
                type="button"
                className="btn ghost small"
                aria-label={`Remove access ${i + 1}`}
                disabled={grants.length === 1}
                onClick={() => setGrants((all) => all.filter((_, j) => j !== i))}
              >
                ×
              </button>
            </div>
            {g.more ? (
              <div className="bl-grant-more">
                <Input value={g.path ?? ''} onValueChange={(v) => setGrant(i, { path: v })} placeholder="Path (auto)" aria-label={`Path ${i + 1}`} />
                <Input value={g.binding ?? ''} onValueChange={(v) => setGrant(i, { binding: v })} placeholder="Binding" aria-label={`Binding ${i + 1}`} />
                <Input value={g.scope ?? ''} onValueChange={(v) => setGrant(i, { scope: v })} placeholder="Scope" aria-label={`Scope ${i + 1}`} />
                <Input value={g.pool ?? ''} onValueChange={(v) => setGrant(i, { pool: v })} placeholder="Federation pool" aria-label={`Federation pool ${i + 1}`} />
              </div>
            ) : (
              <button type="button" className="link-btn" onClick={() => setGrant(i, { more: true })}>
                More fields: path, binding, scope, federation pool
              </button>
            )}
          </div>
        ))}
        <button
          type="button"
          className="btn small"
          onClick={() => setGrants((all) => [...all, { app: apps[0] ?? '', group: '', role: 'member', more: false }])}
        >
          Add access
        </button>
        {row && (
          <p>
            <button type="button" className="link-btn danger" disabled={busy} onClick={() => void remove()}>
              Remove the baseline
            </button>
          </p>
        )}
      </div>

      <aside className="bl-effect" aria-live="polite">
        <h3 className="bl-label">Effect of this change</h3>
        {when === null ? (
          <p className="muted">Complete each condition to see who matches.</p>
        ) : match === null ? (
          <p className="muted">Counting affected users…</p>
        ) : !match.valid ? (
          <p className="field-error">{match.error}</p>
        ) : (
          <>
            <p className="bl-count">
              <strong>{plural(match.count ?? 0, 'person')}</strong>{' '}
              <span className="muted">
                {(match.count ?? 0) === 1 ? 'matches' : 'match'} now
                {row && match.count === row.people ? ' · no change' : ''}
              </span>
            </p>
            {match.people.length > 0 && (
              <p className="muted bl-people">
                {match.people.join(', ')}
                {(match.count ?? 0) > match.people.length ? ', …' : ''}
              </p>
            )}
          </>
        )}
        {focused?.attribute && suggestions.length > 0 && (
          <div className="bl-suggest">
            <p className="muted">Values that {theIdp()} sends for {focused.attribute} (suggestions):</p>
            <div className="bl-chips">
              {suggestions.map((v) => (
                <button key={v} type="button" className="bl-chip bl-suggestion" onClick={() => pick(v)}>
                  {v}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="bl-effect-actions">
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="btn primary" disabled={!ready || busy} onClick={() => void preview()}>
            {busy ? 'Preview in progress…' : 'Preview the change'}
          </button>
        </div>
      </aside>
    </div>
  )
}
