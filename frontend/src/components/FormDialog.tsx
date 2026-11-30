import { useEffect } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  Dialog,
  DialogBackdrop,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@ui-sdk/react/dialog'

interface FormDialogProps {
  title: string
  description?: ReactNode
  onClose: () => void
  /** Omit for a dialog with no form action (for example a result step). */
  onSubmit?: (event: FormEvent) => void
  submitLabel?: string
  pending?: boolean
  disabled?: boolean
  /** Replaces Cancel and the action, for a later step. */
  footer?: ReactNode
  children: ReactNode
}

/**
 * One dialog for the settings forms (design critique, Later 14): a title, a
 * short description, the fields, then Cancel and the action.
 */
export function FormDialog({
  title,
  description,
  onClose,
  onSubmit,
  submitLabel,
  pending = false,
  disabled = false,
  footer,
  children,
}: FormDialogProps) {
  // Same beta gap as the other dialogs: connect Escape explicitly.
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
      <DialogContent className="dialog form-dialog">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            onSubmit?.(event)
          }}
        >
          <div className="dialog-head">
            <div>
              <DialogTitle className="dialog-title">{title}</DialogTitle>
              {description && <DialogDescription className="list-sub">{description}</DialogDescription>}
            </div>
            <DialogClose className="icon-btn" aria-label="Close">
              ×
            </DialogClose>
          </div>
          <div className="dialog-body form-dialog-body">{children}</div>
          <div className="dialog-actions">
            {footer ?? (
              <>
                <DialogClose className="btn ghost">Cancel</DialogClose>
                {onSubmit && (
                  <button type="submit" className="btn primary" disabled={pending || disabled}>
                    {pending ? 'Save in progress…' : submitLabel}
                  </button>
                )}
              </>
            )}
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
