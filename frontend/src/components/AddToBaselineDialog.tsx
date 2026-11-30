import { idpName, theIdp } from '../idp'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import {
  Dialog,
  DialogBackdrop,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@ui-sdk/react/dialog'
import { api, errorMessage } from '../api'
import type { AddToBaselinePreview, BaselineOptions } from '../types'
import { SelectFilter } from './SelectFilter'
import { appLabel } from '../labels'

const RISK_CLASS: Record<string, string> = { high: 'bad', medium: 'warn', low: 'neutral' }

interface AddToBaselineDialogProps {
  /** A stale-access finding: the old access that a mover kept. */
  findingId: string
  /** For a root cause: how many people keep the same old access. */
  scopeNote?: string
  onClose: () => void
  onDone: (text: string) => void
  onError: (text: string) => void
  /** The other choice when only this person needs the access. */
  onMuteInstead?: () => void
}

function People({ people, mover }: { people: { id: string; name: string; email: string }[]; mover: string }) {
  return (
    <ul className="disclose-people">
      {people.map((p) => (
        <li key={p.id}>
          <span>{p.name}</span>
          <span className="list-sub">{p.email}</span>
          {p.id === mover && <span className="tag">this finding</span>}
        </li>
      ))}
    </ul>
  )
}

/**
 * Fix a misconfigured baseline: add the access a mover kept to one of their
 * current baselines. The customer decides; the dialog discloses everything the
 * change does first: the exact spec change, the rule, everyone it matches now,
 * who gains the access, what happens later, and the risks.
 */
export function AddToBaselineDialog({
  findingId,
  scopeNote,
  onClose,
  onDone,
  onError,
  onMuteInstead,
}: AddToBaselineDialogProps) {
  const [options, setOptions] = useState<BaselineOptions | null>(null)
  const [baseline, setBaseline] = useState('')
  const [preview, setPreview] = useState<AddToBaselinePreview | null>(null)
  const [reason, setReason] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .baselineOptions(findingId)
      .then((body) => {
        if (cancelled) return
        setOptions(body)
        const first = body.options.find((o) => !o.has_access) ?? body.options[0]
        if (first) setBaseline(first.baseline_id)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [findingId])

  useEffect(() => {
    if (!baseline || !options) return
    let cancelled = false
    api
      .addToBaseline(findingId, { baseline_id: baseline, dry_run: true })
      .then((body) => {
        if (!cancelled) setPreview(body as AddToBaselinePreview)
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err))
      })
    return () => {
      cancelled = true
    }
  }, [findingId, baseline, options])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setPending(true)
    try {
      const result = await api.addToBaseline(findingId, { baseline_id: baseline, reason: reason.trim() })
      const version = 'version' in result && result.version ? result.version.version : null
      onDone(
        version
          ? `Added ${options?.access.group} to ${baseline} (version ${version}). Closes on the next run.`
          : `${baseline} already includes this access. Closes on the next run.`,
      )
    } catch (err) {
      onError(errorMessage(err))
      setPending(false)
    }
  }

  const access = options ? `${appLabel(options.access.app)} · ${options.access.group}` : ''
  const others = preview ? preview.people_gaining.filter((p) => p.id !== preview.mover.id) : []
  const missing = preview?.not_in_idp_group ?? null
  const disabled = pending || !options || !baseline || !preview

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogBackdrop className="dialog-backdrop" onClick={onClose} />
      <DialogContent className="dialog dialog-wide">
        <form onSubmit={submit}>
          <div className="dialog-head">
            <div>
              <DialogTitle className="dialog-title">Add this access to a baseline</DialogTitle>
              <DialogDescription className="list-sub">
                {options
                  ? `${options.person.name} still holds ${access} from previous baseline ${options.access.from_baseline}.`
                  : 'Loading baseline options…'}
              </DialogDescription>
            </div>
            <DialogClose className="icon-btn" aria-label="Close">
              ×
            </DialogClose>
          </div>

          <div className="dialog-body">
            <p className="dialog-note">
              Read what this change does before you decide. If the people of the baseline need this access, add it.
              If only {options?.person.name ?? 'this person'} needs it, mute the finding instead.
            </p>
            {scopeNote && <p className="dialog-note">{scopeNote}</p>}
            {error && <p className="dialog-note bad-text">{error}</p>}
            {options && options.options.length === 0 && (
              <p className="dialog-note">This user does not match any baseline. Remove the access instead.</p>
            )}
            {options && options.options.length > 0 && (
              <SelectFilter
                label="Baseline"
                value={baseline}
                options={options.options.map((o) => ({
                  value: o.baseline_id,
                  label: o.has_access ? `${o.baseline_id} (already has it)` : o.baseline_id,
                }))}
                onChange={(next) => {
                  setPreview(null)
                  setBaseline(next)
                }}
              />
            )}
            {!preview && options && options.options.length > 0 && !error && (
              <p className="dialog-note">Calculating baseline diff…</p>
            )}

            {preview && (
              <div className="disclose">
                <section>
                  <h4>The change</h4>
                  {preview.already_in_baseline ? (
                    <p>{baseline} already grants this access. The spec does not change.</p>
                  ) : (
                    <>
                      <p>
                        Version {preview.spec_version.next ?? '—'} replaces version{' '}
                        {preview.spec_version.current ?? '—'}. It adds this access to the baseline{' '}
                        <strong>{baseline}</strong> ({preview.chain}):
                      </p>
                      <pre className="disclose-yaml">{preview.change_yaml}</pre>
                      {preview.other_changes > 0 && (
                        <p className="bad-text">
                          The new version also changes {preview.other_changes} other grants. Open Baselines to see
                          them.
                        </p>
                      )}
                    </>
                  )}
                </section>

                <section>
                  <h4>
                    Who the rule matches now · {preview.matched.length}{' '}
                    {preview.matched.length === 1 ? 'person' : 'people'}
                  </h4>
                  <p>
                    Rule of {baseline}: <code>{preview.when}</code>
                  </p>
                  <People people={preview.matched} mover={preview.mover.id} />
                </section>

                <section>
                  <h4>
                    Who gets {access} · {preview.people_gaining.length}{' '}
                    {preview.people_gaining.length === 1 ? 'person' : 'people'}
                  </h4>
                  {preview.people_gaining.length === 0 ? (
                    <p>Nobody gets new access.</p>
                  ) : (
                    <People people={preview.people_gaining} mover={preview.mover.id} />
                  )}
                  {others.length > 0 && (
                    <p className="warn-text">
                      {others.length} {others.length === 1 ? 'person' : 'people'} other than{' '}
                      {preview.mover.name} {others.length === 1 ? 'gets' : 'get'} this access.
                    </p>
                  )}
                  {preview.already_have.length > 0 && (
                    <p>
                      {preview.already_have.length} matched{' '}
                      {preview.already_have.length === 1 ? 'person has' : 'people have'} this access from another
                      baseline: {preview.already_have.map((p) => p.name).join(', ')}.
                    </p>
                  )}
                </section>

                <section>
                  <h4>Later</h4>
                  <p>
                    Each person who matches <code>{preview.when}</code> in the future also gets {access}. A person who
                    stops matching the rule loses it, and the system checks that removal.
                  </p>
                </section>

                {missing && missing.length > 0 && (
                  <section className="disclose-consequence">
                    <h4>
                      After you add this · {missing.length} new{' '}
                      {missing.length === 1 ? 'finding' : 'findings'}
                    </h4>
                    <p>
                      {missing.map((p) => p.name).join(', ')} {missing.length === 1 ? 'is' : 'are'} not in the {idpName() || 'identity provider'}
                      group {preview.idp_group}. The baseline makes the system expect this access, but only {theIdp()}
                      gives it. Each of {missing.length === 1 ? 'this person' : 'these people'} shows as a new finding
                      until {theIdp()} adds them to the group (a group rule or an
                      assignment).
                    </p>
                  </section>
                )}
                {preview.not_in_idp_group === null && (
                  <p className="disclose-quiet">
                    The system cannot read the {idpName() || 'identity provider'} group {preview.idp_group}. It cannot tell who shows as a new
                    finding after the change.
                  </p>
                )}

                {preview.risks.length === 0 ? (
                  <p className="disclose-quiet">The preview found no other risks.</p>
                ) : (
                  <section>
                    <h4>Risks · {preview.risks.length}</h4>
                    <ul className="disclose-risks">
                      {preview.risks.map((r) => (
                        <li key={`${r.code}-${r.message}`}>
                          <span className={`pill ${RISK_CLASS[r.level]}`}>
                            <span className="pill-dot" aria-hidden="true" />
                            {r.level}
                          </span>
                          {r.message}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </div>
            )}

            <label className="form-row">
              <span>
                Reason <em>(optional)</em>
              </span>
              <textarea
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                rows={3}
                maxLength={500}
                placeholder="Write why the people of this baseline need this access"
              />
            </label>
          </div>

          <div className="dialog-actions">
            <DialogClose className="btn ghost">Cancel</DialogClose>
            {onMuteInstead && (
              <button type="button" className="btn" onClick={onMuteInstead}>
                Mute instead
              </button>
            )}
            <button type="submit" className="btn primary" disabled={disabled}>
              {pending ? 'Saving…' : `Add to ${baseline || 'baseline'}`}
            </button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
