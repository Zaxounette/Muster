import { useEffect, useState } from 'react'

export type ThemePreference = 'light' | 'dark' | 'system'

const STORAGE_KEY = 'muster_theme'

export function getThemePreference(): ThemePreference {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (raw === 'light' || raw === 'dark' || raw === 'system') return raw
  } catch {
    // Ignore storage errors in restricted contexts.
  }
  return 'system'
}

export function resolveTheme(pref: ThemePreference): 'light' | 'dark' {
  if (pref === 'light' || pref === 'dark') return pref
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
    return 'dark'
  }
  return 'light'
}

export function applyTheme(pref: ThemePreference): void {
  const resolved = resolveTheme(pref)
  document.documentElement.dataset.theme = resolved
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) {
    meta.setAttribute('content', resolved === 'dark' ? '#0f172a' : '#4f46e5')
  }
}

export function setThemePreference(pref: ThemePreference): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, pref)
  } catch {
    // Ignore storage errors.
  }
  applyTheme(pref)
  window.dispatchEvent(new CustomEvent('muster-theme-change', { detail: pref }))
}

export function initTheme(): void {
  applyTheme(getThemePreference())
  if (typeof window === 'undefined' || !window.matchMedia) return
  const mq = window.matchMedia('(prefers-color-scheme: dark)')
  const onChange = () => {
    if (getThemePreference() === 'system') applyTheme('system')
  }
  mq.addEventListener('change', onChange)
}

export function useTheme(): [ThemePreference, (next: ThemePreference) => void] {
  const [pref, setPref] = useState<ThemePreference>(() => getThemePreference())

  useEffect(() => {
    const onCustom = (e: Event) => {
      const next = (e as CustomEvent<ThemePreference>).detail
      if (next === 'light' || next === 'dark' || next === 'system') setPref(next)
    }
    const onStorage = (e: StorageEvent) => {
      if (e.key === STORAGE_KEY) setPref(getThemePreference())
    }
    window.addEventListener('muster-theme-change', onCustom)
    window.addEventListener('storage', onStorage)
    return () => {
      window.removeEventListener('muster-theme-change', onCustom)
      window.removeEventListener('storage', onStorage)
    }
  }, [])

  return [pref, setThemePreference]
}
