import { useState } from 'react'
import { errorMessage } from '../api'
import { FormDialog } from './FormDialog'

// S3 (v0.61.0): a ticket or a message where the team handles a root cause.

interface LinkDialogProps {
  onClose: () => void
  onSave: (url: string, label: string) => Promise<void>
  onError: (text: string) => void
}

export function LinkDialog({ onClose, onSave, onError }: LinkDialogProps) {
  const [url, setUrl] = useState('')
  const [linkLabel, setLinkLabel] = useState('')
  const [busy, setBusy] = useState(false)
  const valid = /^https:\/\/[^\s/]+\.[^\s]+$/.test(url.trim())

  return (
    <FormDialog
      title="Link ticket or thread"
      description="Link this issue to an external tracker. The evidence pack records the ticket link alongside detection and resolution timestamps."
      onClose={onClose}
      onSubmit={() => {
        setBusy(true)
        onSave(url.trim(), linkLabel.trim())
          .catch((err) => onError(errorMessage(err)))
          .finally(() => setBusy(false))
      }}
      submitLabel="Add the link"
      pending={busy}
      disabled={!valid}
    >
      <label className="form-row wide">
        <span>Address</span>
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://jira.example.com/browse/IT-42" autoFocus />
      </label>
      <label className="form-row">
        <span>
          Label <em>(optional)</em>
        </span>
        <input value={linkLabel} onChange={(e) => setLinkLabel(e.target.value)} maxLength={80} placeholder="IT-42" />
      </label>
      <p className="dialog-note">Requires an HTTPS URL. Muster stores the link only and does not read or modify the external ticket.</p>
    </FormDialog>
  )
}
