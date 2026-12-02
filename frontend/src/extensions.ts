import type { ReactNode } from 'react'

export interface CommercialRenderContext {
  tenant: string
  version: number
  can: (permission: string) => boolean
  hasFeature: (feature: string) => boolean
  notify: (kind: 'ok' | 'error', text: string) => void
  refresh: () => void
  openGrant: (id: string) => void
}

export interface CommercialSettingsTab {
  id: string
  label: string
  path: string
  title?: string
  subtitle?: string
  permission?: string
  feature?: string
  render: (ctx: CommercialRenderContext) => ReactNode
}

export type CommercialSlotName =
  | 'reports_audit_pack'
  | 'account_owner_panel'
  | 'baselines_spec_lock'
  | 'issue_waiver_dialog'

export type CommercialSlotRenderer = (props: Record<string, unknown>) => ReactNode

const settingsTabs: CommercialSettingsTab[] = []
const slots = new Map<CommercialSlotName, CommercialSlotRenderer>()

export function registerSettingsTab(tab: CommercialSettingsTab): void {
  const idx = settingsTabs.findIndex((t) => t.id === tab.id)
  if (idx >= 0) settingsTabs[idx] = tab
  else settingsTabs.push(tab)
}

export function registerSlot(slot: CommercialSlotName, renderer: CommercialSlotRenderer): void {
  slots.set(slot, renderer)
}

export function getSettingsTabs(): readonly CommercialSettingsTab[] {
  return settingsTabs
}

export function getSlot(name: CommercialSlotName): CommercialSlotRenderer | null {
  return slots.get(name) ?? null
}

export function findSettingsTabByPath(path: string): CommercialSettingsTab | null {
  const normalized = path.replace(/^\/+|\/+$/g, '')
  return (
    settingsTabs.find((tab) => {
      const tabPath = tab.path.replace(/^\/+|\/+$/g, '')
      return tabPath === normalized || `settings/${tabPath}` === normalized
    }) ?? null
  )
}

// Auto-load optional commercial bundle when present (no-op in Core).
import.meta.glob('./commercial/index.{ts,tsx}', { eager: true })
