export function StatePill({ tone = 'neutral', label }: { tone?: string; label: string }) {
  return (
    <span className={`pill ${tone}`}>
      <span className="pill-dot" aria-hidden="true" />
      {label}
    </span>
  )
}
