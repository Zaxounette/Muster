import { Children, isValidElement, useState } from 'react'
import type { ReactElement, ReactNode } from 'react'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@ui-sdk/react/select'

interface OptionProps {
  value: string | number
  children?: ReactNode
}

interface FormSelectProps {
  /** Optional DOM id so an explicit <label htmlFor> can target the trigger. */
  id?: string
  /** The visible label text: the trigger's accessible name, with the value. */
  label: string
  value: string | number
  onChange: (value: string) => void
  /** `<option value>` children, as with a native select. */
  children: ReactNode
  autoFocus?: boolean
}

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === 'boolean') return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (isValidElement<{ children?: ReactNode }>(node)) return textOf(node.props.children)
  return ''
}

/**
 * The one Select (design critique, Next 9): the UI SDK Select, used like a
 * native `<select>` inside a form row. The `<label>` around it names it.
 */
export function FormSelect({ id, label, value, onChange, children, autoFocus }: FormSelectProps) {
  const options = Children.toArray(children)
    .filter((child): child is ReactElement<OptionProps> => isValidElement(child))
    .map((child) => ({ value: String(child.props.value), label: child.props.children }))
  // Controlled open state: inside a dialog the SDK list can stay open after a
  // pick, and the next click then only closes it. Close it on each pick.
  const [open, setOpen] = useState(false)
  return (
    <Select
      value={String(value)}
      open={open}
      onOpenChange={(next) => setOpen(next)}
      // An outside press closes the list and still reaches what it hit: a
      // click on a dialog's action is never swallowed by an open list.
      modal={false}
      onValueChange={(next) => {
        setOpen(false)
        if (next !== null && next !== undefined) onChange(String(next))
      }}
    >
      {/* The UI SDK trigger is not named by the wrapping <label>: name it here, with the value. */}
      <SelectTrigger
        id={id}
        className="select-trigger form-select"
        autoFocus={autoFocus}
        aria-label={`${label}: ${textOf(options.find((o) => o.value === String(value))?.label) || String(value)}`}
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent className="select-content">
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value} className="select-item">
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
