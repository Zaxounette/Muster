import type { ReactNode } from 'react'
import type { Glyph } from './appMeta'

export interface CommercialRenderContext {
  tenant: string
  version: number
  can: (permission: string) => boolean
  hasFeature: (feature: string) => boolean
  notify: (kind: 'ok' | 'error', text: string) => void
  refresh: () => void
  openGrant: (id: string) => void
  openTests: () => void
}

export interface CommercialSettingsTab {
  id: string
  label: string
  path: string
  title?: string
  subtitle?: string
  permission?: string
  feature?: string
  glyph?: Glyph
  render: (ctx: CommercialRenderContext) => ReactNode
}

export type CommercialSlotName =
  | 'reports_audit_pack'
  | 'account_owner_panel'
  | 'baselines_spec_lock'
  | 'issue_waiver_dialog'
  | 'grace_periods_editor'

export type CommercialSlotRenderer = (props: Record<string, unknown>) => ReactNode

let settingsTabs: CommercialSettingsTab[] | undefined
let slots: Map<CommercialSlotName, CommercialSlotRenderer> | undefined

function tabsList(): CommercialSettingsTab[] {
  return (settingsTabs ??= [])
}

function slotsMap(): Map<CommercialSlotName, CommercialSlotRenderer> {
  return (slots ??= new Map<CommercialSlotName, CommercialSlotRenderer>())
}

export function registerSettingsTab(tab: CommercialSettingsTab): void {
  const list = tabsList()
  const idx = list.findIndex((t) => t.id === tab.id)
  if (idx >= 0) list[idx] = tab
  else list.push(tab)
}

export function registerSlot(slot: CommercialSlotName, renderer: CommercialSlotRenderer): void {
  slotsMap().set(slot, renderer)
}

export function getSettingsTabs(): readonly CommercialSettingsTab[] {
  return tabsList()
}

export function getSlot(name: CommercialSlotName): CommercialSlotRenderer | null {
  return slotsMap().get(name) ?? null
}

export function findSettingsTabByPath(path: string): CommercialSettingsTab | null {
  const normalized = path.replace(/^\/+|\/+$/g, '')
  return (
    tabsList().find((tab) => {
      const tabPath = tab.path.replace(/^\/+|\/+$/g, '')
      return tabPath === normalized || `settings/${tabPath}` === normalized
    }) ?? null
  )
}
