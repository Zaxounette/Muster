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
import type { ActionKind } from '../types'
import { FormSelect } from './FormSelect'
import { PersonPicker } from './PersonPicker'

const MUTE_OPTIONS = [
  { value: 60, label: '1 hour' },
  { value: 240, label: '4 hours' },
  { value: 1440, label: '24 hours' },
  { value: 10080, label: '7 days' },
  { value: 43200, label: '30 days' },
]

type DialogKind = Exclude<ActionKind, 'reopen'>

const VERB: Record<DialogKind, string> = {
  acknowledge: 'Acknowledge',
  mute: 'Mute',
  assign: 'Assign',
}

interface ActionDialogProps {
  kind: DialogKind
  /** "finding" for one grant, "root cause" for a group of findings. */
  target: 'finding' | 'issue'
  /** Short line under the title that names what the action changes. */
  subject: string
  /** Shown for a group: how many findings the action changes. */
  scopeNote?: string
  initialAssignee?: string | null
  initialNote?: string | null
  onClose: () => void
  onSubmit: (values: {
    assignee?: string
    note?: string
    minutes?: number
  }) => Promise<void>
}

export function ActionDialog({
  kind,
  target,
  subject,
  scopeNote,
  initialAssignee,
  initialNote,
  onClose,
  onSubmit,
}: ActionDialogProps) {
  const [assignee, setAssignee] = useState(initialAssignee ?? '')
  const [note, setNote] = useState(initialNote ?? '')
  const [minutes, setMinutes] = useState(240)
  const [pending, setPending] = useState(false)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setPending(true)
    try {
      if (kind === 'mute') {
        await onSubmit({ minutes, note: note.trim() || undefined })
      } else if (kind === 'assign') {
        await onSubmit({ assignee: assignee.trim() })
      } else {
        await onSubmit({
          assignee: assignee.trim() || undefined,
          note: note.trim() || undefined,
        })
      }
    } catch {
      // The caller shows the API error in a toast.
    } finally {
      setPending(false)
    }
  }

  const disabled = pending || (kind === 'assign' && !assignee.trim())

  // Same beta gap as the drawer: we connect dismissal explicitly.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <DialogBackdrop className="dialog-backdrop" onClick={onClose} />
      <DialogContent className="dialog">
        <form onSubmit={submit}>
          <div className="dialog-head">
            <div>
              <DialogTitle className="dialog-title">
                {VERB[kind]} {target}
              </DialogTitle>
              <DialogDescription className="list-sub">{subject}</DialogDescription>
            </div>
            <DialogClose className="icon-btn" aria-label="Close">
              ×
            </DialogClose>
          </div>

          <div className="dialog-body">
            {scopeNote && <p className="dialog-note">{scopeNote}</p>}

            {kind !== 'mute' && (
              <label className="form-row">
                <span>
                  Assignee {kind === 'acknowledge' && <em>(optional)</em>}
                </span>
                <PersonPicker
                  label="Assignee"
                  value={assignee}
                  onChange={setAssignee}
                  placeholder="A person or a team"
                  maxLength={120}
                  autoFocus
                />
              </label>
            )}

            {kind === 'mute' && (
              <label className="form-row">
                <span>Mute for</span>
                <FormSelect label="Mute for"
                  value={minutes}
                  onChange={(v) => setMinutes(Number(v))}
                  autoFocus
                >
                  {MUTE_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </FormSelect>
              </label>
            )}

            {kind !== 'assign' && (
              <label className="form-row">
                <span>
                  Note <em>(optional)</em>
                </span>
                <textarea
                  value={note}
                  onChange={(event) => setNote(event.target.value)}
                  rows={3}
                  placeholder="Write the reason for this decision"
                />
              </label>
            )}
          </div>

          <div className="dialog-actions">
            <DialogClose className="btn ghost">Cancel</DialogClose>
            <button type="submit" className="btn primary" disabled={disabled}>
              {pending ? 'Saving…' : VERB[kind]}
            </button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
