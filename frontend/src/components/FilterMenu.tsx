import { useEffect, useRef, useState } from 'react'

export interface FilterOption {
  value: string
  label: string
  count?: number
}

interface FilterMenuProps {
  label: string
  options: FilterOption[]
  selected: string[]
  defaultSelected?: string[]
  onChange: (next: string[]) => void
}

/**
 * Multiselect filter button + menu matching TestsFilters / PeopleFilters.
 */
export function FilterMenu({ label, options, selected, defaultSelected, onChange }: FilterMenuProps) {
  const [open, setOpen] = useState(false)
  const [alignRight, setAlignRight] = useState(false)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const listboxRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    if (wrapRef.current) {
      const rect = wrapRef.current.getBoundingClientRect()
      setAlignRight(rect.left + 240 > window.innerWidth)
    }
    const onDocClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', onDocClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const active = defaultSelected
    ? selected.length !== defaultSelected.length || !defaultSelected.every((v) => selected.includes(v))
    : selected.length > 0 && selected.length < options.length
  const toggle = (val: string) => {
    if (selected.includes(val)) {
      onChange(selected.filter((x) => x !== val))
    } else {
      onChange([...selected, val])
    }
  }

  const onListboxKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(listboxRef.current?.querySelectorAll<HTMLButtonElement>('[role="option"]') ?? [])
    if (items.length === 0) return
    const current = items.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      items[(current + 1) % items.length].focus()
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      items[(current - 1 + items.length) % items.length].focus()
    } else if (e.key === 'Home') {
      e.preventDefault()
      items[0].focus()
    } else if (e.key === 'End') {
      e.preventDefault()
      items[items.length - 1].focus()
    }
  }

  return (
    <div className="pk" ref={wrapRef}>
      <button
        ref={triggerRef}
        type="button"
        className={`fb${active ? ' on' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault()
            setOpen(true)
            window.requestAnimationFrame(() => {
              listboxRef.current?.querySelector<HTMLButtonElement>('[role="option"]')?.focus()
            })
          }
        }}
      >
        <span>{label}</span>
        {active && (
          <span className="cnt" aria-label={`${selected.length} selected`}>
            {selected.length}
          </span>
        )}
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
          <path d="M3 4.5l3 3 3-3" />
        </svg>
      </button>
      {open && (
        <div className={`pk-menu${alignRight ? ' right' : ''}`}>
          <div
            ref={listboxRef}
            role="listbox"
            aria-multiselectable="true"
            aria-label={label}
            onKeyDown={onListboxKeyDown}
          >
            {options.map((opt) => {
              const isSel = selected.includes(opt.value)
              return (
                <button
                  key={opt.value}
                  type="button"
                  role="option"
                  aria-selected={isSel}
                  className={`pk-o${isSel ? ' on' : ''}`}
                  onClick={() => toggle(opt.value)}
                >
                  <span className={`cb${isSel ? ' on' : ''}`} aria-hidden="true">
                    {isSel && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="2.4">
                        <path d="M2.5 6.2l2.2 2.2 4.8-5" />
                      </svg>
                    )}
                  </span>
                  <span>{opt.label}</span>
                  {opt.count !== undefined && <span className="n">{opt.count}</span>}
                </button>
              )
            })}
          </div>
          <hr />
          <div className="pk-ft">
            <button type="button" className="link-btn" onClick={() => onChange(options.map((o) => o.value))}>
              Select all
            </button>
            <button type="button" className="link-btn" onClick={() => onChange(defaultSelected ?? [])}>
              {defaultSelected ? 'Reset' : 'Clear'}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
