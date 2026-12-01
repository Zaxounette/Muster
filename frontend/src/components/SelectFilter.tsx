import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@ui-sdk/react/select'

interface SelectFilterProps {
  label: string
  value: string
  options: Array<{ value: string; label: string }>
  onChange: (value: string) => void
}

/** One toolbar filter: label + ui-sdk Select, controlled. */
export function SelectFilter({
  label,
  value,
  options,
  onChange,
}: SelectFilterProps) {
  return (
    <div className="field select-field">
      <span>{label}</span>
      <Select
        aria-label={label}
        value={value}
        onValueChange={(next) => {
          if (next) onChange(String(next))
        }}
      >
        {/* The visible prefix is not linked to the trigger: name it here, with the value. */}
        <SelectTrigger
          className="select-trigger"
          aria-label={`${label}: ${options.find((o) => o.value === value)?.label ?? value}`}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent className="select-content">
          {options.map((option) => (
            <SelectItem
              key={option.value}
              value={option.value}
              className="select-item"
            >
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}
