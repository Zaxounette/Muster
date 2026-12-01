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
  onChange: (next: string[]) => void
}

/**
 * Multiselect filter button + menu matching TestsFilters / PeopleFilters.
 */
export function FilterMenu({ label, options, selected, onChange }: FilterMenuProps) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onDocClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDocClick)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDocClick)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const active = selected.length > 0 && selected.length < options.length
  const toggle = (val: string) => {
    if (selected.includes(val)) {
      onChange(selected.filter((x) => x !== val))
    } else {
      onChange([...selected, val])
    }
  }

  return (
    <div className="pk" ref={wrapRef}>
      <button
        type="button"
        className={`fb${active ? ' on' : ''}`}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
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
        <div className="pk-menu" role="listbox" aria-multiselectable="true" aria-label={label}>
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
                    <svg width="10" height="10" viewBox="0 0 12 12" fill="none" stroke="#fff" strokeWidth="2.4">
                      <path d="M2.5 6.2l2.2 2.2 4.8-5" />
                    </svg>
                  )}
                </span>
                <span>{opt.label}</span>
                {opt.count !== undefined && <span className="n">{opt.count}</span>}
              </button>
            )
          })}
          <hr />
          <div className="pk-ft">
            <button type="button" className="link-btn" onClick={() => onChange(options.map((o) => o.value))}>
              Select all
            </button>
            <button type="button" className="link-btn" onClick={() => onChange([])}>
              Clear
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
