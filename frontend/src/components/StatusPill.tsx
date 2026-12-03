export type StatusTone = 'ok' | 'warn' | 'bad' | 'info' | 'unk' | 'neutral'

interface StatusPillProps {
  tone?: StatusTone
  label: string
  dot?: boolean
}

export function StatusPill({ tone = 'neutral', label, dot = true }: StatusPillProps) {
  return (
    <span className={`pill ${tone}`}>
      {dot && <span className="pill-dot" aria-hidden="true" />}
      {label}
    </span>
  )
}
