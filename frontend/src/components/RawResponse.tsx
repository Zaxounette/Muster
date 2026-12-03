import { useState } from 'react'

interface RawResponseProps {
  /** The exact text the vendor returned (JSON, or an HTTP status line and body). */
  raw: string
  /** Button text, e.g. "Show the response from Slack". */
  label: string
}

/** The exact downstream response behind a step or an event, shown on request. */
export function RawResponse({ raw, label }: RawResponseProps) {
  const [open, setOpen] = useState(false)
  const [copied, setCopied] = useState(false)

  if (!raw || !raw.trim()) return null

  const httpCode = raw.match(/^HTTP\/\S+\s+(\d{3})/)?.[1] ?? null

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(raw)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      // The text stays selectable when the clipboard is not available.
    }
  }

  return (
    <div className="raw" data-open={open ? '' : undefined}>
      <button
        type="button"
        className="raw-trigger"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <svg className="raw-chevron" viewBox="0 0 20 20" aria-hidden="true">
          <path d="M7 5l5 5-5 5" />
        </svg>
        {label}
        {httpCode && (
          <span className={`pill no-dot ${httpCode.startsWith('2') ? 'info' : 'bad'}`}>{httpCode}</span>
        )}
      </button>
      {open && (
        <div className="raw-panel">
          <div className="raw-bar">
            <span className="muted">Raw API response (credentials redacted before storage).</span>
            <button type="button" className="btn small" onClick={() => void copy()}>
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
          <pre className="raw-code" tabIndex={0}>
            {raw}
          </pre>
        </div>
      )}
    </div>
  )
}
