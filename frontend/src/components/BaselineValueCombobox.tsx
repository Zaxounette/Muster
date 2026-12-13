import { useEffect, useRef, useState } from 'react'
import { Input } from '@ui-sdk/react/input'
import { idpTitle } from '../idp'
import type { ConditionOp } from '../types'

interface BaselineValueComboboxProps {
  id?: string
  label: string
  op: ConditionOp
  value: string
  options: string[]
  disabled?: boolean
  onChange: (next: string) => void
}

/**
 * Integrated Value Combobox: typeable Input + chevron dropdown of discovered IdP
 * values + custom value support. Zero chip strip underneath.
 */
export function BaselineValueCombobox({
  id,
  label,
  op,
  value,
  options,
  disabled = false,
  onChange,
}: BaselineValueComboboxProps) {
  const [open, setOpen] = useState(false)
  const [filtering, setFiltering] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const isMulti = op === 'is_one_of' || op === 'is_not_one_of'
  const trimmed = value.trim()
  const lastToken = isMulti ? (value.split(',').pop() ?? '').trim() : trimmed
  const visibleOptions =
    filtering && lastToken
      ? options.filter((opt) => opt.toLowerCase().includes(lastToken.toLowerCase()))
      : options
  const exactExists = options.some((opt) => opt.toLowerCase() === lastToken.toLowerCase())

  useEffect(() => {
    if (!open) return
    const onMouseDown = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false)
        setFiltering(false)
      }
    }
    document.addEventListener('mousedown', onMouseDown)
    return () => document.removeEventListener('mousedown', onMouseDown)
  }, [open])

  const selectOption = (opt: string) => {
    if (isMulti) {
      const parts = value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
      if (filtering && parts.length > 0) parts.pop()
      if (!parts.some((p) => p.toLowerCase() === opt.toLowerCase())) {
        parts.push(opt)
      }
      onChange(parts.join(', '))
      setFiltering(false)
    } else {
      onChange(opt)
      setOpen(false)
      setFiltering(false)
    }
  }

  const isSelected = (opt: string) => {
    if (isMulti) {
      return value
        .split(',')
        .map((s) => s.trim().toLowerCase())
        .includes(opt.toLowerCase())
    }
    return trimmed.toLowerCase() === opt.toLowerCase()
  }

  return (
    <div className="bl-combo-wrap" ref={wrapRef}>
      <Input
        ref={inputRef}
        id={id}
        className="bl-input bl-combo-input"
        value={value}
        disabled={disabled}
        autoComplete="off"
        aria-label={label}
        placeholder={isMulti ? 'Select or type values (e.g. EMEA, US)…' : 'Select or type a value…'}
        onFocus={() => {
          setOpen(true)
          setFiltering(false)
        }}
        onValueChange={(next) => {
          onChange(next)
          setOpen(true)
          setFiltering(true)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === 'Escape') {
            if (open) {
              event.preventDefault()
              setOpen(false)
              setFiltering(false)
            }
          }
        }}
      />
      <button
        type="button"
        className="bl-combo-chevron"
        tabIndex={-1}
        disabled={disabled}
        aria-label={`Show discovered ${idpTitle()} values`}
        onClick={(event) => {
          event.stopPropagation()
          if (open && !filtering) {
            setOpen(false)
          } else {
            setOpen(true)
            setFiltering(false)
            inputRef.current?.focus()
          }
        }}
      >
        <span aria-hidden="true">▾</span>
      </button>

      {open && (visibleOptions.length > 0 || (lastToken && !exactExists)) && (
        <div className="bl-combo-menu" role="listbox" aria-label={`Discovered ${idpTitle()} values`}>
          {visibleOptions.map((opt) => {
            const sel = isSelected(opt)
            return (
              <button
                key={opt}
                type="button"
                role="option"
                aria-selected={sel}
                className={sel ? 'bl-combo-opt selected' : 'bl-combo-opt'}
                onMouseDown={(event) => {
                  event.preventDefault()
                  selectOption(opt)
                }}
              >
                <span>{opt}</span>
                {sel && <span aria-hidden="true">✓</span>}
              </button>
            )
          })}
          {lastToken && !exactExists && (
            <button
              type="button"
              className="bl-combo-opt"
              onMouseDown={(event) => {
                event.preventDefault()
                setOpen(false)
                setFiltering(false)
              }}
            >
              <span>
                Use custom value: <strong className="mono">&ldquo;{lastToken}&rdquo;</strong>
              </span>
              <span className="bl-combo-hint">Enter</span>
            </button>
          )}
        </div>
      )}
    </div>
  )
}
