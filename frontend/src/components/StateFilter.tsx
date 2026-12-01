import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'

export interface StateOption {
  value: string
  label: string
  count: number
}

/**
 * M10 (P8): the counts that were KPI cards, as a filter above the list
 * ("Old access remains · 1"). Selecting one shows only those rows.
 */
export function StateFilter({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string
  options: StateOption[]
  onChange: (value: string) => void
}) {
  return (
    <SegmentedControl
      aria-label={label}
      className="seg state-filter"
      value={value}
      onValueChange={(next) => {
        if (next) onChange(String(next))
      }}
    >
      <SegmentedControlIndicator className="seg-indicator" />
      {options.map((o) => (
        <SegmentedControlItem key={o.value} value={o.value} className="seg-item">
          {o.label} · {o.count}
        </SegmentedControlItem>
      ))}
    </SegmentedControl>
  )
}
