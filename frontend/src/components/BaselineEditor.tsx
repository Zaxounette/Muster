import { useEffect, useMemo, useState } from 'react'
import { Input } from '@ui-sdk/react/input'
import { api, errorMessage } from '../api'
import { formatRelative } from '../format'
import { idpTitle, theIdp } from '../idp'
import { appLabel, plural } from '../labels'
import type {
  AttributeList,
  BaselineCondition,
  BaselineGrant,
  BaselineMatch,
  BaselineRow,
  ConditionOp,
  SpecDiff,
} from '../types'
import { AttributePicker } from './AttributePicker'
import { FormSelect } from './FormSelect'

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
      const values = row.value
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
      if (values.length === 0) return null
      parts.push(
        `${row.attribute} ${row.op === 'is_one_of' ? 'in' : 'not in'} [${values.map((v) => JSON.stringify(v)).join(', ')}]`,
      )
    }
  }
  return parts.join(' and ')
}

export interface BaselineEditorProps {
  row: BaselineRow | null
  apps: string[]
  names: string[]
  writable: boolean
  nextVersion: number
  diff: SpecDiff | null
  diffDirty: boolean
  reason: string
  publishing: boolean
  error: string | null
  onReasonChange: (value: string) => void
  onEdited: () => void
  onDraft: (yaml: string, what: string) => Promise<void> | void
  onPublish: () => Promise<void> | void
  onClose: () => void
  onOpenYaml: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

/**
 * Dedicated full-width Baseline Editor (Blueprint C).
 * Left column (~65%): explicitly labeled Name, Who matches, and Gets builders.
 * Right column (~35%, sticky): live user match count, clickable attribute
 * suggestions, diff preview, reason input, and Publish in one unified flow.
 */
export function BaselineEditor({
  row,
  apps,
  names,
  writable,
  nextVersion,
  diff,
  diffDirty,
  reason,
  publishing,
  error,
  onReasonChange,
  onEdited,
  onDraft,
  onPublish,
  onClose,
  onOpenYaml,
  onNotify,
}: BaselineEditorProps) {
  const [name, setName] = useState(row?.id ?? '')
  const [conds, setConds] = useState<CondRow[]>(() =>
    row?.conditions?.length ? toRows(row.conditions) : [{ attribute: '', op: 'is', value: '' }],
  )
  const [grants, setGrants] = useState<GrantRow[]>(() =>
    row?.grant.length
      ? row.grant.map((g) => ({
          ...g,
          more: Boolean(g.binding || g.scope || g.pool || (g.path && g.path !== 'auto')),
        }))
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
      onNotify(
        body.error ? 'error' : 'ok',
        body.error ? 'The system cannot read the attribute list.' : 'The attribute list is up to date.',
      )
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

  const updateName = (value: string) => {
    setName(value.toLowerCase())
    onEdited()
  }

  const setCond = (i: number, patch: Partial<CondRow>) => {
    setConds((all) => all.map((c, j) => (j === i ? { ...c, ...patch } : c)))
    onEdited()
  }

  const removeCond = (i: number) => {
    setConds((all) => all.filter((_, j) => j !== i))
    onEdited()
  }

  const setGrant = (i: number, patch: Partial<GrantRow>) => {
    setGrants((all) => all.map((g, j) => (j === i ? { ...g, ...patch } : g)))
    onEdited()
  }

  const removeGrant = (i: number) => {
    setGrants((all) => all.filter((_, j) => j !== i))
    onEdited()
  }

  const pick = (value: string) => {
    if (!focused) return
    if (focused.op === 'is_one_of' || focused.op === 'is_not_one_of') {
      const values = focused.value
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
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
      await onDraft(body.yaml, row ? `the change to ${row.id}` : `the new baseline ${name.trim()}`)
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
      await onDraft(body.yaml, `the removal of ${row.id}`)
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const gate = diff?.publish
  const reasonOk = !gate?.needs_reason || reason.trim().length >= 5
  const canPublish =
    writable &&
    !diffDirty &&
    diff !== null &&
    diff.summary.changed &&
    gate !== undefined &&
    gate.blocked.length === 0 &&
    reasonOk &&
    !publishing

  return (
    <div className="rcp">
      <nav className="rcp-crumb" aria-label="Breadcrumb">
        <button type="button" className="link-btn" onClick={onClose}>
          ← Baselines
        </button>
        <span aria-hidden="true">/</span>
        <span>{row ? row.id : 'New baseline'}</span>
      </nav>

      <header className="rcp-head">
        <div className="rcp-title-row">
          <h1 className="rcp-title">{row ? `Edit ${row.id}` : 'New baseline'}</h1>
          <div className="rcp-actions">
            <button type="button" className="btn small" onClick={onOpenYaml}>
              Edit as YAML
            </button>
            {row && writable && (
              <button type="button" className="btn small ghost" disabled={busy || publishing} onClick={() => void remove()}>
                Remove baseline
              </button>
            )}
          </div>
        </div>
      </header>

      <div className="baseline-editor-grid">
        <div className="baseline-editor-main">
          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Baseline details</h2>
              <span className="card-sub">Lowercase identifier used in specs, tests, and audit history.</span>
            </div>
            <div className="baseline-section-body">
              <div className="bl-field bl-name-row">
                <label className="bl-field-label" htmlFor="bl-name">
                  Name
                </label>
                <Input
                  id="bl-name"
                  value={name}
                  onValueChange={updateName}
                  maxLength={80}
                  placeholder="support-l1"
                />
                {nameTaken && <p className="field-error">A baseline named {name} exists.</p>}
              </div>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Who matches</h2>
              <span className="card-sub">
                {schema === null
                  ? 'Loading attributes…'
                  : schema.read_at
                    ? `Attributes from the ${idpTitle()} profile schema, read ${formatRelative(schema.read_at)}.`
                    : `Select Refresh attributes to read the ${idpTitle()} profile schema.`}
              </span>
              <button
                type="button"
                className="btn small push-right"
                disabled={refreshing}
                onClick={() => void refreshAttributes()}
              >
                {refreshing ? 'Refreshing…' : 'Refresh attributes'}
              </button>
            </div>
            <div className="baseline-section-body">
              {schema?.error && (
                <p className="field-error bl-attr-error">
                  The system cannot read the attribute list: {schema.error}
                </p>
              )}

              <div className="bl-rows">
                {conds.map((c, i) => {
                  const attrId = `bl-cond-attr-${i}`
                  const opId = `bl-cond-op-${i}`
                  const valId = `bl-cond-val-${i}`
                  return (
                    <div className="bl-cond-card" key={i} onFocusCapture={() => setFocus(i)}>
                      <div className="bl-cond-grid">
                        <span className="bl-where">{i === 0 ? 'Where' : 'AND'}</span>
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={attrId}>
                            Attribute
                          </label>
                          <AttributePicker
                            id={attrId}
                            label={`Attribute ${i + 1}`}
                            names={schemaNames}
                            value={c.attribute}
                            onChange={(v) => setCond(i, { attribute: v })}
                          />
                        </div>
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={opId}>
                            Operator
                          </label>
                          <FormSelect
                            id={opId}
                            label={`Operator ${i + 1}`}
                            value={c.op}
                            onChange={(v) => setCond(i, { op: v as ConditionOp })}
                          >
                            {(Object.keys(OP_LABEL) as ConditionOp[]).map((op) => (
                              <option key={op} value={op}>
                                {OP_LABEL[op]}
                              </option>
                            ))}
                          </FormSelect>
                        </div>
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={valId}>
                            {c.op.endsWith('one_of') ? 'Values (comma-separated)' : 'Value'}
                          </label>
                          <Input
                            id={valId}
                            value={c.value}
                            onValueChange={(v) => setCond(i, { value: v })}
                            placeholder={c.op.endsWith('one_of') ? 'EMEA, APAC' : 'Engineering'}
                          />
                        </div>
                        <button
                          type="button"
                          className="btn ghost small bl-row-remove"
                          aria-label={`Remove condition ${i + 1}`}
                          disabled={conds.length === 1}
                          onClick={() => removeCond(i)}
                        >
                          ×
                        </button>
                      </div>
                      {notInSchema(c.attribute) && (
                        <p className="field-error bl-cond-error">
                          {idpTitle()} has no attribute named {c.attribute}. Choose an attribute from the list.
                        </p>
                      )}
                    </div>
                  )
                })}
              </div>

              <button
                type="button"
                className="btn small"
                onClick={() => {
                  setConds((all) => [...all, { attribute: '', op: 'is', value: '' }])
                  onEdited()
                }}
              >
                Add a condition
              </button>
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Gets</h2>
              <span className="card-sub">Expected access granted to every user who matches.</span>
            </div>
            <div className="baseline-section-body">
              <div className="bl-rows">
                {grants.map((g, i) => {
                  const appId = `bl-grant-app-${i}`
                  const groupId = `bl-grant-group-${i}`
                  const roleId = `bl-grant-role-${i}`
                  const pathId = `bl-grant-path-${i}`
                  const bindingId = `bl-grant-binding-${i}`
                  const scopeId = `bl-grant-scope-${i}`
                  const poolId = `bl-grant-pool-${i}`
                  return (
                    <div className="bl-grant-card" key={i}>
                      <div className="bl-grant-grid">
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={appId}>
                            App
                          </label>
                          <FormSelect
                            id={appId}
                            label={`App ${i + 1}`}
                            value={g.app}
                            onChange={(v) => setGrant(i, { app: v })}
                          >
                            {!g.app && <option value="">Choose an app</option>}
                            {[...new Set([...apps, g.app].filter(Boolean))].map((a) => (
                              <option key={a} value={a}>
                                {appLabel(a)}
                              </option>
                            ))}
                          </FormSelect>
                        </div>
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={groupId}>
                            Group or resource
                          </label>
                          <Input
                            id={groupId}
                            value={g.group}
                            onValueChange={(v) => setGrant(i, { group: v })}
                            placeholder="eng-platform"
                          />
                        </div>
                        <div className="bl-field">
                          <label className="bl-field-label" htmlFor={roleId}>
                            Role
                          </label>
                          <Input
                            id={roleId}
                            value={g.role ?? ''}
                            onValueChange={(v) => setGrant(i, { role: v })}
                            placeholder="member"
                          />
                        </div>
                        <button
                          type="button"
                          className="btn ghost small bl-row-remove"
                          aria-label={`Remove access ${i + 1}`}
                          disabled={grants.length === 1}
                          onClick={() => removeGrant(i)}
                        >
                          ×
                        </button>
                      </div>

                      {g.more ? (
                        <div className="bl-grant-more-grid">
                          <div className="bl-field">
                            <label className="bl-field-label" htmlFor={pathId}>
                              Path
                            </label>
                            <Input
                              id={pathId}
                              value={g.path ?? ''}
                              onValueChange={(v) => setGrant(i, { path: v })}
                              placeholder="auto"
                            />
                          </div>
                          <div className="bl-field">
                            <label className="bl-field-label" htmlFor={bindingId}>
                              Binding
                            </label>
                            <Input
                              id={bindingId}
                              value={g.binding ?? ''}
                              onValueChange={(v) => setGrant(i, { binding: v })}
                              placeholder="roles/viewer"
                            />
                          </div>
                          <div className="bl-field">
                            <label className="bl-field-label" htmlFor={scopeId}>
                              Scope
                            </label>
                            <Input
                              id={scopeId}
                              value={g.scope ?? ''}
                              onValueChange={(v) => setGrant(i, { scope: v })}
                              placeholder="projects/prod"
                            />
                          </div>
                          <div className="bl-field">
                            <label className="bl-field-label" htmlFor={poolId}>
                              Federation pool
                            </label>
                            <Input
                              id={poolId}
                              value={g.pool ?? ''}
                              onValueChange={(v) => setGrant(i, { pool: v })}
                              placeholder="okta-workforce"
                            />
                          </div>
                        </div>
                      ) : (
                        <button type="button" className="link-btn" onClick={() => setGrant(i, { more: true })}>
                          More fields: path, binding, scope, federation pool
                        </button>
                      )}
                    </div>
                  )
                })}
              </div>

              <button
                type="button"
                className="btn small"
                onClick={() => {
                  setGrants((all) => [...all, { app: apps[0] ?? '', group: '', role: 'member', more: false }])
                  onEdited()
                }}
              >
                Add access
              </button>
            </div>
          </section>
        </div>

        <aside className="baseline-editor-aside" aria-live="polite">
          <div className="card bl-sticky-panel">
            <div className="bl-sticky-block">
              <h2 className="bl-sticky-title">Live match</h2>
              {when === null ? (
                <p className="muted">Complete each condition to see who matches.</p>
              ) : match === null ? (
                <p className="muted">Counting matching users…</p>
              ) : !match.valid ? (
                <p className="field-error">{match.error}</p>
              ) : (
                <>
                  <p className="bl-count">
                    <strong>{plural(match.count ?? 0, 'user')}</strong>{' '}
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
            </div>

            {focused?.attribute && suggestions.length > 0 && (
              <div className="bl-sticky-block bl-suggest">
                <p className="muted">
                  Values that {theIdp()} sends for <strong>{focused.attribute}</strong>:
                </p>
                <div className="bl-chips">
                  {suggestions.map((v) => (
                    <button key={v} type="button" className="bl-chip bl-suggestion" onClick={() => pick(v)}>
                      {v}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="bl-sticky-block">
              <h2 className="bl-sticky-title">Preview &amp; publish</h2>
              {error && (
                <div className="error-box">
                  <span>{error}</span>
                </div>
              )}

              <button
                type="button"
                className={diff && !diffDirty ? 'btn' : 'btn primary'}
                disabled={!ready || busy || publishing}
                onClick={() => void preview()}
              >
                {busy ? 'Previewing…' : diff && !diffDirty ? 'Refresh preview' : 'Preview changes'}
              </button>

              {diff && diffDirty && (
                <p className="hint">You edited the form. Refresh the preview before publishing.</p>
              )}

              {diff && !diffDirty && !diff.summary.changed && (
                <p className="hint">No expected access changes compared to the live spec.</p>
              )}

              {diff && !diffDirty && diff.summary.changed && gate && (
                <div className="bl-publish-box">
                  <dl className="bl-diff-summary">
                    <div>
                      <dt>Access gained</dt>
                      <dd className="ok-text">
                        +{diff.summary.gains} ({plural(diff.summary.people_gaining, 'user')})
                      </dd>
                    </div>
                    <div>
                      <dt>Access lost</dt>
                      <dd className={diff.summary.losses > 0 ? 'bad-text' : ''}>
                        −{diff.summary.losses} ({plural(diff.summary.people_losing, 'user')})
                      </dd>
                    </div>
                    <div>
                      <dt>Risks</dt>
                      <dd>
                        {diff.summary.risks.high + diff.summary.risks.medium + diff.summary.risks.low}
                      </dd>
                    </div>
                  </dl>

                  {gate.blocked.length > 0 ? (
                    <div className="error-box">
                      <span>Cannot publish: {gate.blocked.join(' ')}</span>
                    </div>
                  ) : writable ? (
                    <>
                      <div className="bl-field">
                        <label className="bl-field-label" htmlFor="bl-publish-reason">
                          {gate.needs_reason ? 'Reason (required — removes access)' : 'Reason'}
                        </label>
                        <Input
                          id="bl-publish-reason"
                          value={reason}
                          onValueChange={onReasonChange}
                          placeholder="Describe why you are making this change"
                          maxLength={500}
                        />
                      </div>
                      <button
                        type="button"
                        className="btn primary"
                        disabled={!canPublish}
                        onClick={() => void onPublish()}
                      >
                        {publishing ? 'Publishing…' : `Publish version ${nextVersion}`}
                      </button>
                    </>
                  ) : (
                    <p className="hint">Your role can preview changes, but cannot publish.</p>
                  )}
                </div>
              )}
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}
