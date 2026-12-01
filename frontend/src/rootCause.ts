// Shared by the root cause list and the root cause page.

import { theIdp } from './idp'
import { appLabel as appName, formatRiskLine } from './labels'
import type { ActionKind, FindingGroup } from './types'

export const DONE: Record<ActionKind, string> = {
  acknowledge: 'Acknowledged',
  mute: 'Muted',
  assign: 'Assigned',
  reopen: 'Opened again',
}

export function groupActions(group: FindingGroup): ActionKind[] {
  const has = (status: string) => (group.by_status[status] ?? 0) > 0
  const actions: ActionKind[] = []
  if (has('open')) actions.push('acknowledge')
  if (has('open') || has('acknowledged')) actions.push('mute')
  actions.push('assign')
  if (has('acknowledged') || has('muted')) actions.push('reopen')
  return actions
}

/** Root cause actions apply to every finding in it: say so, the same way. */
export const ACTION_LABEL: Record<ActionKind, string> = {
  acknowledge: 'Acknowledge all',
  mute: 'Mute all',
  assign: 'Assign all',
  reopen: 'Open all again',
}

export { appName }

/** "<what> · <where>" (M3): the server's title, the same in every place. */
export function groupTitle(group: FindingGroup): string {
  if (group.title) return group.title
  // Directory findings have no group: name what the accounts have in common.
  if (group.kind === 'connector_stale') return `${group.chain} · no successful read`
  if (group.kind === 'unmanaged_account') return `${appName(group.app)} accounts not in ${theIdp()}`
  // Finding types (v0.55.0): the type's own name; the affected items are listed on the page.
  if (isFindingType(group)) return group.root.name
  if (group.baseline_id === 'no-baseline') return `${appName(group.app)} accounts after the exit · no baseline`
  return `${group.root.name} · ${group.group}`
}

export function groupEffect(group: FindingGroup): string {
  if (group.line) return formatRiskLine(group.line)
  if (group.kind === 'connector_stale') {
    return 'The system cannot see changes in this tool. The grants it reads show old state.'
  }
  // Always the same shape (design critique, Next 11): what failed, then what
  // it caused, so the line does not change form from one pass to the next.
  const app = appName(group.app)
  if (group.kind === 'unmanaged_account') return `${app} has accounts that ${theIdp()} does not manage.`
  if (isFindingType(group)) return formatRiskLine(`${group.root.detail ?? group.root.name}.`)
  if (group.baseline_id === 'no-baseline') return `${app} keeps accounts after the exit, and no baseline gives them.`
  const failed = `${group.root.name} fails in ${app}.`
  if (group.root.upstream && group.impacted.length > 0) {
    const impacted = group.impacted.map((hop) => hop.name.toLowerCase()).join(', ')
    return `${failed} It stops the ${impacted} step.`
  }
  return failed
}

/** Kinds shown as a finding type: general words, one row per affected item (v0.55.0). */
export function isFindingType(group: Pick<FindingGroup, 'kind'>): boolean {
  return group.kind === 'unexplained_member' || group.kind === 'directory_config'
}
