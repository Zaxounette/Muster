import { useEffect, useId, useRef, useState } from 'react'
import { api } from '../api'
import type { AssigneeOption } from '../types'

const KIND_LABEL: Record<AssigneeOption['kind'], string> = { person: 'Person', team: 'Team', recent: 'In use' }

interface PersonPickerProps {
  value: string
  onChange: (value: string) => void
  /** The field name, for screen readers. */
  label: string
  placeholder?: string
  autoFocus?: boolean
  maxLength?: number
}

/**
 * Person and team picker (design critique, Later 14): type to filter product
 * users, teams (owner names) and assignees in use. Free text stays allowed.
 */
export function PersonPicker({ value, onChange, label, placeholder, autoFocus, maxLength = 320 }: PersonPickerProps) {
  const [open, setOpen] = useState(false)
  const [options, setOptions] = useState<AssigneeOption[]>([])
  const [active, setActive] = useState(-1)
  const listId = useId()
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      api
        .assignees(value)
        .then((body) => {
          if (!cancelled) setOptions(body.options.filter((o) => o.value !== value))
        })
        .catch(() => undefined)
    }, 150)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [value, open])

  const shown = open ? options : []
  const pick = (option: AssigneeOption) => {
    onChange(option.value)
    setOpen(false)
    setActive(-1)
  }

  return (
    <div className="picker">
      <input
        ref={input}
        role="combobox"
        aria-label={label}
        aria-expanded={shown.length > 0}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 && shown[active] ? `${listId}-${active}` : undefined}
        value={value}
        placeholder={placeholder}
        maxLength={maxLength}
        autoFocus={autoFocus}
        onChange={(event) => {
          onChange(event.target.value)
          setOpen(true)
          setActive(-1)
        }}
        onFocus={() => setOpen(true)}
        // A dialog can move focus once after it opens: close only if focus really left.
        onBlur={() => window.setTimeout(() => {
          if (document.activeElement !== input.current) setOpen(false)
        }, 120)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && open) {
            event.preventDefault()
            setOpen(false)
            setActive(-1)
            return
          }
          if (!shown.length) return
          if (event.key === 'ArrowDown') {
            event.preventDefault()
            setActive((i) => Math.min(shown.length - 1, i + 1))
          } else if (event.key === 'ArrowUp') {
            event.preventDefault()
            setActive((i) => Math.max(0, i - 1))
          } else if (event.key === 'Home') {
            event.preventDefault()
            setActive(0)
          } else if (event.key === 'End') {
            event.preventDefault()
            setActive(shown.length - 1)
          } else if (event.key === 'Enter' && active >= 0) {
            event.preventDefault()
            pick(shown[active])
          }
        }}
      />
      {shown.length > 0 && (
        <ul className="picker-list" role="listbox" id={listId} aria-label={`${label}: suggestions`}>
          {shown.map((option, i) => (
            <li
              key={option.value}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={i === active ? 'active' : undefined}
              onMouseDown={(event) => {
                event.preventDefault()
                pick(option)
              }}
            >
              <span>{option.label}</span>
              <span className="muted">{KIND_LABEL[option.kind]}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
