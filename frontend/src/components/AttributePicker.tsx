import {
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
  ComboboxTrigger,
} from '@ui-sdk/react/combobox'

interface AttributePickerProps {
  /** Optional DOM id so an explicit <label htmlFor> can target the input. */
  id?: string
  /** The accessible name, for example "Attribute 1". */
  label: string
  /** The attribute names from the identity provider's profile schema. */
  names: string[]
  value: string
  onChange: (value: string) => void
}

/**
 * #61: choose an attribute by typing part of its name. Only names from the
 * profile schema can be chosen: the combobox accepts no other text.
 */
export function AttributePicker({ id, label, names, value, onChange }: AttributePickerProps) {
  return (
    <Combobox
      value={value || null}
      onValueChange={(next) => onChange(next ? String(next) : '')}
      autoHighlight
      modal={false}
    >
      <div className="attr-picker">
        <ComboboxInput id={id} className="attr-picker-input" placeholder="Search attributes" aria-label={label} />
        <ComboboxTrigger className="attr-picker-trigger" aria-label={`Show the attributes for ${label.toLowerCase()}`}>
          <span aria-hidden="true">▾</span>
        </ComboboxTrigger>
      </div>
      <ComboboxContent className="select-content attr-picker-content">
        <ComboboxEmpty className="attr-picker-empty">No matching attributes.</ComboboxEmpty>
        <ComboboxList>
          {names.map((name) => (
            <ComboboxItem key={name} value={name} label={name} className="select-item">
              {name}
            </ComboboxItem>
          ))}
        </ComboboxList>
      </ComboboxContent>
    </Combobox>
  )
}
