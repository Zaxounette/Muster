import { StatusPill, type StatusTone } from './StatusPill'

export function StatePill({ tone = 'neutral', label }: { tone?: StatusTone | string; label: string }) {
  return <StatusPill tone={(tone as StatusTone) || 'neutral'} label={label} />
}
