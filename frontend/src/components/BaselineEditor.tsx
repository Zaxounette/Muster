import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Input } from '@ui-sdk/react/input'
import {
  SegmentedControl,
  SegmentedControlIndicator,
  SegmentedControlItem,
} from '@ui-sdk/react/segmented-control'
import { api, errorMessage } from '../api'
import { idpTitle } from '../idp'
import { appLabel } from '../labels'
import { toolForApp } from '../tools'
import type {
  AttributeList,
  BaselineGrant,
  BaselineMatch,
  BaselineRow,
  ConditionOp,
  DiscoveredBaseline,
  SpecAccessRow,
  SpecDiff,
} from '../types'
import { AttributePicker } from './AttributePicker'
import { BaselineStarter, type StarterPattern } from './BaselineStarter'
import { BaselineValueCombobox } from './BaselineValueCombobox'
import { FormDialog } from './FormDialog'
import { FormSelect } from './FormSelect'
import { RowMenu } from './RowMenu'
import { StatusPill } from './StatusPill'
import { ToolIcon } from './ToolIcon'
import {
  BASELINE_ID_RE,
  OP_LABEL,
  SAMPLE_PASTE_YAML,
  buildWhenExpr,
  buildWhenPartial,
  conditionsToRows,
  grantKey,
  grantSummary,
  impactCountText,
  parseBaselineYaml,
  parseWhenExpr,
  serializeBaselineYaml,
  serializeGrantYaml,
  type CondRow,
} from './baselineYaml'

export interface BaselineEditorProps {
  row: BaselineRow | null
  apps: string[]
  names: string[]
  writable: boolean
  isLocked?: boolean
  specPath?: string
  diff: SpecDiff | null
  diffDirty: boolean
  reason: string
  saving: boolean
  error: string | null
  onReasonChange: (value: string) => void
  onEdited: () => void
  onDraft: (yaml: string) => Promise<void> | void
  onSave: () => Promise<void> | void
  onClose: () => void
  onNotify: (kind: 'ok' | 'error', text: string) => void
}

interface ResourceFinderItem {
  key: string
  kindType: 'attr' | 'grant'
  kindLabel: string
  app: string
  attr?: string
  value?: string
  group?: string
  binding?: string
  scope?: string
  path?: string
  role?: string
  detail: string
}

interface PreviewTableRow {
  key: string
  changeLabel: 'Added' | 'Removed' | 'Scope'
  tone: 'ok' | 'bad' | 'warn'
  app: string
  appText: string
  target: string
  impacted: number
}

function initialConditionsFor(row: BaselineRow | null): { conds: CondRow[]; celMode: boolean; rawWhen: string } {
  if (!row) {
    return { conds: [{ attribute: '', op: 'is', value: '' }], celMode: false, rawWhen: '' }
  }
  if (row.conditions && row.conditions.length > 0) {
    return { conds: conditionsToRows(row.conditions), celMode: false, rawWhen: row.when }
  }
  const parsed = parseWhenExpr(row.when)
  if (parsed.ok && parsed.conditions.length > 0) {
    return { conds: parsed.conditions, celMode: false, rawWhen: row.when }
  }
  return { conds: [{ attribute: '', op: 'is', value: '' }], celMode: true, rawWhen: row.when }
}

function normalizeGrant(g: BaselineGrant): BaselineGrant {
  if (g.app === 'gcp') {
    const out: BaselineGrant = {
      app: 'gcp',
      group: g.group,
      path: g.path || 'group',
    }
    if (g.binding) out.binding = g.binding
    if (g.scope) out.scope = g.scope
    if (g.pool) out.pool = g.pool
    if (g.principal_group) out.principal_group = g.principal_group
    return out
  }
  return {
    app: g.app,
    group: g.group,
    role: g.role || 'member',
  }
}

/**
 * Proposal C — Guided Starter (Stage 1) & Single-Column Sentence Flow Editor (Stage 2).
 * Centered max-width 860px layout with integrated Value Combobox, progressive GCP fields,
 * bidirectional YAML mode, Resource finder (Ctrl + .), Action Bar, and Preview card.
 */
export function BaselineEditor({
  row,
  apps,
  names,
  writable,
  isLocked = false,
  specPath = '',
  diff,
  diffDirty,
  reason,
  saving,
  error,
  onReasonChange,
  onEdited,
  onDraft,
  onSave,
  onClose,
  onNotify,
}: BaselineEditorProps) {
  const initialWhen = useMemo(() => initialConditionsFor(row), [row])
  const isNew = row === null

  const [starterStage, setStarterStage] = useState(isNew)
  const [fromStarter, setFromStarter] = useState(isNew)
  const [editorMode, setEditorMode] = useState<'visual' | 'yaml'>('visual')

  const [name, setName] = useState(row?.id ?? '')
  const [conds, setConds] = useState<CondRow[]>(() => initialWhen.conds)
  const [celMode, setCelMode] = useState(initialWhen.celMode)
  const [rawWhen, setRawWhen] = useState(initialWhen.rawWhen)
  const [grants, setGrants] = useState<BaselineGrant[]>(() =>
    row?.grant.length ? row.grant.map(normalizeGrant) : [],
  )
  const [removingBaseline, setRemovingBaseline] = useState(false)

  const [yamlText, setYamlText] = useState(() =>
    serializeBaselineYaml(
      row?.id ?? '',
      initialWhen.celMode ? initialWhen.rawWhen : buildWhenPartial(initialWhen.conds),
      row?.grant.length ? row.grant.map(normalizeGrant) : [],
    ),
  )
  const [yamlError, setYamlError] = useState<string | null>(null)

  const [schema, setSchema] = useState<AttributeList | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const [match, setMatch] = useState<BaselineMatch | null>(null)
  const [busy, setBusy] = useState(false)

  const [previewOpen, setPreviewOpen] = useState(false)
  const [previewShowUsers, setPreviewShowUsers] = useState(false)

  const [rfOpen, setRfOpen] = useState(false)
  const [rfQuery, setRfQuery] = useState('')
  const [rfGrants, setRfGrants] = useState<ResourceFinderItem[]>([])
  const [rfLoaded, setRfLoaded] = useState(false)

  const yamlRef = useRef<HTMLTextAreaElement>(null)

  const appChoices = useMemo(() => {
    const base = ['workspace', 'gcp', 'slack', 'github', ...apps, ...grants.map((g) => g.app)].filter(Boolean)
    return [...new Set(base)]
  }, [apps, grants])

  useEffect(() => {
    let cancelled = false
    api
      .baselineAttributes()
      .then((body) => {
        if (!cancelled) setSchema(body)
      })
      .catch((err) => {
        if (!cancelled) setSchema({ names: [], read_at: null, source: null, error: errorMessage(err), known: false })
      })
    return () => {
      cancelled = true
    }
  }, [])

  const currentWhenStrict = useMemo(() => {
    if (celMode) return rawWhen.trim() ? rawWhen.trim() : null
    return buildWhenExpr(conds)
  }, [celMode, rawWhen, conds])

  const currentWhenPartial = useMemo(() => {
    if (celMode) return rawWhen
    return buildWhenPartial(conds)
  }, [celMode, rawWhen, conds])

  // Debounced read-only match query (powers discovered IdP values in Value Combobox + Preview user list).
  useEffect(() => {
    if (starterStage) return
    let cancelled = false
    const timer = window.setTimeout(() => {
      api
        .baselineMatch(currentWhenStrict ?? '')
        .then((body) => {
          if (!cancelled) setMatch(body)
        })
        .catch((err) => {
          if (!cancelled) {
            setMatch({ valid: false, error: errorMessage(err), count: null, people: [], attributes: {} })
          }
        })
    }, 250)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [currentWhenStrict, starterStage])

  // Keyboard shortcut: Ctrl + . (or Cmd + .) opens Resource Finder in Stage 2.
  useEffect(() => {
    if (starterStage) return
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === '.') {
        event.preventDefault()
        setRfQuery('')
        setRfOpen(true)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [starterStage])

  // Load observed grants when Resource Finder opens.
  useEffect(() => {
    if (!rfOpen || rfLoaded) return
    let cancelled = false
    api
      .grants({ limit: 100 })
      .then((res) => {
        if (cancelled) return
        const seen = new Set<string>()
        const items: ResourceFinderItem[] = []
        for (const g of res.grants) {
          const key = `${g.app}|${g.group}|${g.binding ?? ''}`
          if (seen.has(key)) continue
          seen.add(key)
          items.push({
            key: `grant:${key}`,
            kindType: 'grant',
            kindLabel: `${appLabel(g.app)} resource`,
            app: g.app,
            group: g.group,
            binding: g.binding ?? undefined,
            path: g.app === 'gcp' ? (g.chain.toLowerCase().includes('federation') ? 'federation' : 'group') : undefined,
            role: g.app === 'gcp' ? undefined : 'member',
            detail: g.binding ? `${g.group} · ${g.binding}` : g.group,
          })
        }
        setRfGrants(items)
        setRfLoaded(true)
      })
      .catch(() => {
        if (!cancelled) setRfLoaded(true)
      })
    return () => {
      cancelled = true
    }
  }, [rfOpen, rfLoaded])

  const syncYamlFromState = useCallback(
    (nextId: string, nextWhen: string, nextGrants: BaselineGrant[]) => {
      setYamlText(serializeBaselineYaml(nextId, nextWhen, nextGrants))
      setYamlError(null)
    },
    [],
  )

  const refreshAttributes = async () => {
    setRefreshing(true)
    try {
      const body = await api.baselineAttributesRefresh()
      setSchema(body)
      onNotify(
        body.error ? 'error' : 'ok',
        body.error ? 'The system cannot read the attribute list.' : 'The attribute list is up to date.',
      )
    } catch (err) {
      onNotify('error', errorMessage(err))
    } finally {
      setRefreshing(false)
    }
  }

  const attributesMap = useMemo(() => match?.attributes ?? {}, [match?.attributes])
  const schemaNames = useMemo(() => {
    const base = schema?.names ?? []
    if (base.length > 0) return base
    return Object.keys(attributesMap).sort()
  }, [schema?.names, attributesMap])

  const notInSchema = (attribute: string) =>
    Boolean(schema?.known && attribute && !(schema.names ?? []).includes(attribute))

  const idError = useMemo(() => {
    if (removingBaseline) return null
    if (!name) return null
    if (!BASELINE_ID_RE.test(name)) {
      return "Use a-z, 0-9, '.', '_', and '-' (80 characters or fewer)."
    }
    if (name !== row?.id && names.includes(name)) {
      return `A baseline named "${name}" already exists.`
    }
    return null
  }, [name, names, row?.id, removingBaseline])

  const attrsOk = celMode || conds.every((c) => !notInSchema(c.attribute))
  const grantsOk = grants.length > 0 && grants.every((g) => Boolean(g.app) && Boolean(g.group.trim()))

  const ruleGap = useMemo(() => {
    if (removingBaseline) return null
    if (!name.trim()) return 'Enter a baseline ID to save.'
    if (idError) return idError
    if (!currentWhenStrict) return 'Complete at least one Who matches condition to save.'
    if (!attrsOk) return `Choose valid ${idpTitle()} attributes to save.`
    if (!grantsOk) return 'Enter a group name on every Expected access row to save.'
    if (match?.valid === false) return match.error ?? 'Fix the Who matches expression to save.'
    return null
  }, [removingBaseline, name, idError, currentWhenStrict, attrsOk, grantsOk, match])

  // Compute local dirty delta relative to initial row snapshot.
  const localDiff = useMemo(() => {
    const origId = row?.id ?? ''
    const origWhen = row?.when ?? ''
    const origGrants = (row?.grant ?? []).map(normalizeGrant)
    const currGrants = removingBaseline ? [] : grants.map(normalizeGrant)

    const origMap = new Map(origGrants.map((g) => [grantKey(g), g]))
    const currMap = new Map(currGrants.map((g) => [grantKey(g), g]))
    let addedCount = 0
    let removedCount = 0
    for (const k of currMap.keys()) if (!origMap.has(k)) addedCount++
    for (const k of origMap.keys()) if (!currMap.has(k)) removedCount++

    const whenChanged = !removingBaseline && origWhen.trim() !== currentWhenPartial.trim()
    const idChanged = !removingBaseline && origId !== name
    const changed = removingBaseline || addedCount > 0 || removedCount > 0 || whenChanged || idChanged

    let deltaLabel = ''
    if (removingBaseline) {
      deltaLabel = `Removing baseline (−${origGrants.length} access)`
    } else {
      const parts: string[] = []
      if (addedCount > 0) parts.push(`+${addedCount} added`)
      if (removedCount > 0) parts.push(`−${removedCount} removed`)
      if (whenChanged) parts.push('scope updated')
      if (idChanged) parts.push('ID updated')
      deltaLabel = parts.join(' · ') || 'Draft changed'
    }

    return { changed, addedCount, removedCount, whenChanged, idChanged, deltaLabel }
  }, [row, removingBaseline, grants, currentWhenPartial, name])

  const runPreviewFor = useCallback(
    async (
      targetId: string,
      targetWhen: string | null,
      targetGrants: BaselineGrant[],
      isRemove: boolean,
      expandUsers = false,
    ) => {
      if (!isRemove && (!targetId.trim() || !targetWhen || targetGrants.length === 0)) return
      setBusy(true)
      setPreviewOpen(true)
      if (expandUsers) setPreviewShowUsers(true)
      try {
        const payload = isRemove
          ? { remove: true, previous_id: row?.id ?? targetId }
          : {
              when: targetWhen ?? '',
              grant: targetGrants.map(normalizeGrant),
              previous_id: row?.id ?? null,
            }
        const [draftRes, matchRes] = await Promise.all([
          api.baselineDraft(targetId.trim(), payload),
          isRemove ? Promise.resolve(null) : api.baselineMatch(targetWhen ?? ''),
        ])
        if (matchRes) setMatch(matchRes)
        await onDraft(draftRes.yaml)
      } catch (err) {
        onNotify('error', errorMessage(err))
      } finally {
        setBusy(false)
      }
    },
    [row, onDraft, onNotify],
  )

  const handlePreviewClick = async () => {
    if (removingBaseline) {
      if (!row) return
      await runPreviewFor(row.id, null, [], true, false)
      return
    }
    if (ruleGap || !currentWhenStrict) {
      setPreviewOpen(true)
      return
    }
    await runPreviewFor(name, currentWhenStrict, grants, false, false)
  }

  // Stage 1 Starter handlers
  const handlePickDiscovered = (candidate: DiscoveredBaseline) => {
    const parsed = parseWhenExpr(candidate.when)
    const nextConds =
      parsed.ok && parsed.conditions.length > 0 ? parsed.conditions : [{ attribute: '', op: 'is' as ConditionOp, value: '' }]
    const nextCel = !parsed.ok
    const nextGrants = candidate.grants.map((g) => normalizeGrant({ app: g.app, group: g.group, role: g.role }))

    setName(candidate.id)
    setConds(nextConds)
    setCelMode(nextCel)
    setRawWhen(candidate.when)
    setGrants(nextGrants)
    setRemovingBaseline(false)
    syncYamlFromState(candidate.id, candidate.when, nextGrants)
    setStarterStage(false)
    setFromStarter(true)
    setEditorMode('visual')
    onEdited()
    void runPreviewFor(candidate.id, candidate.when, nextGrants, false, true)
  }

  const handlePickPattern = (pattern: StarterPattern) => {
    const nextWhen = buildWhenPartial(pattern.conditions)
    const nextGrants = pattern.grants.map(normalizeGrant)
    setName(pattern.id)
    setConds(pattern.conditions.map((c) => ({ ...c })))
    setCelMode(false)
    setRawWhen(nextWhen)
    setGrants(nextGrants)
    setRemovingBaseline(false)
    syncYamlFromState(pattern.id, nextWhen, nextGrants)
    setStarterStage(false)
    setFromStarter(true)
    setEditorMode('visual')
    onEdited()
    void runPreviewFor(pattern.id, nextWhen, nextGrants, false, false)
  }

  const handleStartFromScratch = () => {
    const nextConds: CondRow[] = [{ attribute: '', op: 'is', value: '' }]
    setName('')
    setConds(nextConds)
    setCelMode(false)
    setRawWhen('')
    setGrants([])
    setRemovingBaseline(false)
    setPreviewOpen(false)
    setPreviewShowUsers(false)
    syncYamlFromState('', '', [])
    setStarterStage(false)
    setFromStarter(true)
    setEditorMode('visual')
  }

  const handleStartFromPaste = () => {
    setStarterStage(false)
    setFromStarter(true)
    setEditorMode('yaml')
    setRemovingBaseline(false)
    setPreviewOpen(false)
    handleYamlInput(SAMPLE_PASTE_YAML)
    window.setTimeout(() => {
      yamlRef.current?.focus()
      yamlRef.current?.select()
    }, 20)
  }

  // Visual field mutators
  const updateId = (value: string) => {
    const cleaned = value.toLowerCase().replace(/\s+/g, '')
    setName(cleaned)
    setRemovingBaseline(false)
    syncYamlFromState(cleaned, currentWhenPartial, grants)
    onEdited()
  }

  const updateCond = (idx: number, patch: Partial<CondRow>) => {
    setRemovingBaseline(false)
    const next = conds.map((c, j) => (j === idx ? { ...c, ...patch } : c))
    setConds(next)
    syncYamlFromState(name, buildWhenPartial(next), grants)
    onEdited()
  }

  const addCond = () => {
    setRemovingBaseline(false)
    const next: CondRow[] = [...conds, { attribute: '', op: 'is', value: '' }]
    setConds(next)
    syncYamlFromState(name, buildWhenPartial(next), grants)
    onEdited()
  }

  const removeCond = (idx: number) => {
    setRemovingBaseline(false)
    const next = conds.filter((_, j) => j !== idx)
    setConds(next)
    syncYamlFromState(name, buildWhenPartial(next), grants)
    onEdited()
  }

  const updateRawWhen = (value: string) => {
    setRemovingBaseline(false)
    setRawWhen(value)
    syncYamlFromState(name, value, grants)
    onEdited()
  }

  const switchToSimpleConditions = () => {
    const parsed = parseWhenExpr(rawWhen)
    if (!parsed.ok) {
      onNotify('error', 'Expression uses OR or parentheses — keep editing as expression.')
      return
    }
    const nextConds =
      parsed.conditions.length > 0 ? parsed.conditions : [{ attribute: '', op: 'is' as ConditionOp, value: '' }]
    setConds(nextConds)
    setCelMode(false)
    syncYamlFromState(name, buildWhenPartial(nextConds), grants)
  }

  const updateGrant = (idx: number, patch: Partial<BaselineGrant>) => {
    setRemovingBaseline(false)
    const next = grants.map((g, j) => {
      if (j !== idx) return g
      const merged: BaselineGrant = { ...g, ...patch }
      if (patch.app !== undefined) {
        if (patch.app === 'gcp') {
          merged.path = merged.path || 'group'
          merged.binding = merged.binding || 'roles/viewer'
          merged.scope = merged.scope || ''
          delete merged.role
        } else {
          merged.role = merged.role || 'member'
          delete merged.path
          delete merged.binding
          delete merged.scope
          delete merged.pool
          delete merged.principal_group
        }
      }
      if (patch.path !== undefined && patch.path !== 'federation') {
        delete merged.pool
      }
      return merged
    })
    setGrants(next)
    syncYamlFromState(name, currentWhenPartial, next)
    onEdited()
  }

  const addGrant = () => {
    setRemovingBaseline(false)
    const defaultApp = appChoices[0] || 'workspace'
    const nextItem: BaselineGrant =
      defaultApp === 'gcp'
        ? { app: 'gcp', path: 'group', group: '', binding: 'roles/viewer', scope: '' }
        : { app: defaultApp, group: '', role: 'member' }
    const next = [...grants, nextItem]
    setGrants(next)
    syncYamlFromState(name, currentWhenPartial, next)
    onEdited()
  }

  const duplicateGrant = (idx: number) => {
    setRemovingBaseline(false)
    const copy = { ...grants[idx] }
    const next = [...grants.slice(0, idx + 1), copy, ...grants.slice(idx + 1)]
    setGrants(next)
    syncYamlFromState(name, currentWhenPartial, next)
    onEdited()
    onNotify('ok', 'Duplicated access item.')
  }

  const copyGrantYaml = (idx: number) => {
    const snippet = serializeGrantYaml(grants[idx])
    navigator.clipboard?.writeText(snippet).catch(() => undefined)
    onNotify('ok', 'Copied access YAML.')
  }

  const removeGrant = (idx: number) => {
    setRemovingBaseline(false)
    const next = grants.filter((_, j) => j !== idx)
    setGrants(next)
    syncYamlFromState(name, currentWhenPartial, next)
    onEdited()
  }

  // YAML mode handlers
  const handleYamlInput = (text: string) => {
    setRemovingBaseline(false)
    setYamlText(text)
    const parsed = parseBaselineYaml(text, name, currentWhenPartial, appChoices)
    if (!parsed.ok) {
      setYamlError(parsed.error)
      return
    }
    setYamlError(null)
    setName(parsed.id)
    const cp = parseWhenExpr(parsed.whenExpr)
    if (cp.ok) {
      setCelMode(false)
      setConds(cp.conditions.length > 0 ? cp.conditions : [{ attribute: '', op: 'is', value: '' }])
      setRawWhen(parsed.whenExpr)
    } else {
      setCelMode(true)
      setRawWhen(parsed.whenExpr)
    }
    setGrants(parsed.grants.map(normalizeGrant))
    onEdited()
  }

  const switchMode = (nextMode: 'visual' | 'yaml') => {
    if (nextMode === 'visual' && yamlError) return
    setEditorMode(nextMode)
    if (nextMode === 'yaml') {
      setYamlText(serializeBaselineYaml(name, currentWhenPartial, grants))
    }
  }

  const openPasteMode = () => {
    setEditorMode('yaml')
    setYamlText(serializeBaselineYaml(name, currentWhenPartial, grants))
    window.setTimeout(() => {
      yamlRef.current?.focus()
      yamlRef.current?.select()
    }, 20)
    onNotify('ok', 'Paste a YAML block — it syncs back to Visual automatically.')
  }

  const copyCurrentYaml = () => {
    const content = editorMode === 'yaml' ? yamlText : serializeBaselineYaml(name, currentWhenPartial, grants)
    navigator.clipboard?.writeText(content).catch(() => undefined)
    onNotify('ok', 'Copied baseline YAML.')
  }

  const formatYaml = () => {
    if (yamlError) return
    setYamlText(serializeBaselineYaml(name, currentWhenPartial, grants))
    onNotify('ok', 'Formatted YAML.')
  }

  const revertYaml = () => {
    setYamlError(null)
    setYamlText(serializeBaselineYaml(name, currentWhenPartial, grants))
    onNotify('ok', 'Reverted YAML.')
  }

  const resetDraft = () => {
    const orig = initialConditionsFor(row)
    const origGrants = row?.grant.length ? row.grant.map(normalizeGrant) : []
    setRemovingBaseline(false)
    onReasonChange('')
    setYamlError(null)
    setName(row?.id ?? '')
    setConds(orig.conds)
    setCelMode(orig.celMode)
    setRawWhen(orig.rawWhen)
    setGrants(origGrants)
    setPreviewOpen(false)
    setPreviewShowUsers(false)
    syncYamlFromState(row?.id ?? '', orig.celMode ? orig.rawWhen : buildWhenPartial(orig.conds), origGrants)
    onEdited()
    onNotify('ok', 'Reset draft.')
  }

  const stageRemoveBaseline = () => {
    if (!row) return
    setRemovingBaseline(true)
    setPreviewOpen(true)
    setPreviewShowUsers(false)
    void runPreviewFor(row.id, null, [], true, false)
  }

  const cancelRemoveBaseline = () => {
    setRemovingBaseline(false)
    onReasonChange('')
    onEdited()
  }

  // Resource Finder catalog (IdP attributes + observed app grants)
  const rfCatalog = useMemo<ResourceFinderItem[]>(() => {
    const attrItems: ResourceFinderItem[] = []
    for (const [attr, vals] of Object.entries(attributesMap)) {
      for (const val of vals.slice(0, 6)) {
        attrItems.push({
          key: `attr:${attr}:${val}`,
          kindType: 'attr',
          kindLabel: `${idpTitle()} attribute`,
          app: 'idp',
          attr,
          value: val,
          detail: `${attr} == ${JSON.stringify(val)}`,
        })
      }
    }
    return [...rfGrants, ...attrItems]
  }, [attributesMap, rfGrants])

  const rfFiltered = useMemo(() => {
    const q = rfQuery.trim().toLowerCase()
    if (!q) return rfCatalog.slice(0, 30)
    return rfCatalog
      .filter(
        (item) =>
          item.kindLabel.toLowerCase().includes(q) ||
          item.detail.toLowerCase().includes(q) ||
          (item.group ?? '').toLowerCase().includes(q) ||
          (item.attr ?? '').toLowerCase().includes(q),
      )
      .slice(0, 30)
  }, [rfCatalog, rfQuery])

  const insertResource = (item: ResourceFinderItem) => {
    setRemovingBaseline(false)
    if (item.kindType === 'attr' && item.attr && item.value) {
      const nextConds: CondRow[] =
        conds.length === 1 && !conds[0].attribute && !conds[0].value
          ? [{ attribute: item.attr, op: 'is', value: item.value }]
          : [...conds, { attribute: item.attr, op: 'is', value: item.value }]
      setCelMode(false)
      setConds(nextConds)
      syncYamlFromState(name, buildWhenPartial(nextConds), grants)
    } else if (item.kindType === 'grant' && item.group) {
      const nextGrant: BaselineGrant =
        item.app === 'gcp'
          ? {
              app: 'gcp',
              path: item.path || 'group',
              group: item.group,
              binding: item.binding || 'roles/viewer',
              scope: item.scope || '',
            }
          : {
              app: item.app,
              group: item.group,
              role: item.role || 'member',
            }
      const nextGrants = [...grants, nextGrant]
      setGrants(nextGrants)
      syncYamlFromState(name, currentWhenPartial, nextGrants)
    }
    setRfOpen(false)
    onEdited()
    onNotify('ok', `Inserted ${item.kindLabel}.`)
  }

  // Preview table rows computed from real specdiff.py (person, grant) changes
  const previewRows = useMemo<PreviewTableRow[]>(() => {
    if (!diff || diffDirty) return []
    const rows: PreviewTableRow[] = []

    const groupAccessRows = (list: SpecAccessRow[], changeLabel: 'Added' | 'Removed', tone: 'ok' | 'bad') => {
      const grouped = new Map<string, { app: string; group: string; path: string; people: Set<string> }>()
      for (const item of list) {
        const k = `${item.app}|${item.group}|${item.path}`
        let entry = grouped.get(k)
        if (!entry) {
          entry = { app: item.app, group: item.group, path: item.path, people: new Set() }
          grouped.set(k, entry)
        }
        entry.people.add(item.person.id)
      }
      for (const [k, entry] of grouped) {
        const matchedGrant = grants.find((g) => g.app === entry.app && g.group === entry.group)
        const targetText = matchedGrant
          ? grantSummary(matchedGrant)
          : entry.path && entry.path !== 'auto'
            ? `${entry.group} · ${entry.path}`
            : entry.group
        rows.push({
          key: `${changeLabel}:${k}`,
          changeLabel,
          tone,
          app: entry.app,
          appText: appLabel(entry.app),
          target: targetText,
          impacted: entry.people.size,
        })
      }
    }

    groupAccessRows(diff.gains, 'Added', 'ok')
    groupAccessRows(diff.losses, 'Removed', 'bad')

    const blDiff = diff.baselines.find((b) => b.id === (name || row?.id))
    if (blDiff && !removingBaseline && blDiff.when.from !== blDiff.when.to && blDiff.when.to) {
      const impactedPeople = new Set<string>([
        ...diff.gains.map((g) => g.person.id),
        ...diff.losses.map((l) => l.person.id),
      ])
      const deltaUsers = Math.max(
        impactedPeople.size,
        Math.abs((blDiff.matched.to ?? 0) - (blDiff.matched.from ?? 0)),
      )
      rows.push({
        key: `Scope:${blDiff.id}`,
        changeLabel: 'Scope',
        tone: 'warn',
        app: 'idp',
        appText: idpTitle(),
        target: blDiff.when.to,
        impacted: deltaUsers,
      })
    }

    return rows
  }, [diff, diffDirty, grants, name, row?.id, removingBaseline])

  // Email lookup for expanded matched users in Preview
  const emailByName = useMemo(() => {
    const map = new Map<string, string>()
    if (diff) {
      for (const r of [...diff.gains, ...diff.losses, ...diff.moved]) {
        if (r.person.name && r.person.email) map.set(r.person.name, r.person.email)
      }
    }
    return map
  }, [diff])

  const activeConditionBadge = useMemo(() => {
    const active = conds.filter((c) => c.attribute.trim() && c.value.trim())
    if (active.length === 0) return currentWhenPartial || null
    return active.map((c) => `${c.attribute}: ${c.value}`).join(' · ')
  }, [conds, currentWhenPartial])

  if (starterStage) {
    return (
      <BaselineStarter
        onBack={onClose}
        onPickDiscovered={handlePickDiscovered}
        onPickPattern={handlePickPattern}
        onStartFromScratch={handleStartFromScratch}
        onStartFromPaste={handleStartFromPaste}
      />
    )
  }

  const gate = diff?.publish
  const needsReason = Boolean(gate?.needs_reason || removingBaseline)
  const reasonOk = !needsReason || reason.trim().length >= 5
  const blocked = gate?.blocked ?? []
  const canSave =
    writable &&
    !isLocked &&
    !saving &&
    !yamlError &&
    !idError &&
    !ruleGap &&
    !diffDirty &&
    diff !== null &&
    diff.summary.changed &&
    blocked.length === 0 &&
    reasonOk

  const matchedCount = removingBaseline ? 0 : (match?.count ?? 0)
  const matchedPeople = removingBaseline ? [] : (match?.people ?? [])
  const gainsCount = !diffDirty && diff ? diff.summary.gains : 0
  const lossesCount = !diffDirty && diff ? diff.summary.losses : 0

  const yamlLineCount = Math.max(1, yamlText.split('\n').length)
  const yamlGutter = Array.from({ length: yamlLineCount }, (_, i) => i + 1).join('\n')

  return (
    <div className="bl-sentence-wrap">
      <div className="bl-crumb-bar">
        <nav className="bl-crumb" aria-label="Breadcrumb">
          <button type="button" className="bl-crumb-link" onClick={onClose}>
            ← Baselines
          </button>
          <span aria-hidden="true">/</span>
          <span className="bl-crumb-current">{name || 'New baseline'}</span>
        </nav>
        {fromStarter && (
          <button
            type="button"
            className="btn ghost small"
            onClick={() => {
              setStarterStage(true)
              setPreviewOpen(false)
            }}
          >
            ← Choose another starter
          </button>
        )}
      </div>

      {/* Header: Baseline ID + StatusPill on left; Visual | YAML + Copy YAML + Remove baseline on right */}
      <header className="bl-editor-head">
        <div className="bl-id-group">
          <Input
            id="bl-id"
            className={idError ? 'bl-id-input bl-input-err' : 'bl-id-input'}
            value={name}
            disabled={removingBaseline || isLocked}
            maxLength={80}
            placeholder="baseline-name"
            aria-label="Baseline ID"
            onValueChange={updateId}
          />
          {removingBaseline ? (
            <StatusPill tone="bad" label="Pending removal" />
          ) : isNew ? (
            <StatusPill tone="neutral" label="Draft" />
          ) : (
            <StatusPill tone="ok" label="Live" />
          )}
          {idError && <span className="field-error">{idError}</span>}
        </div>

        <div className="bl-editor-head-actions">
          <SegmentedControl
            className="seg"
            value={editorMode}
            aria-label="Editor mode"
            onValueChange={(val) => {
              if (val === 'visual' || val === 'yaml') switchMode(val)
            }}
          >
            <SegmentedControlIndicator className="seg-indicator" />
            <SegmentedControlItem value="visual" className="seg-item" disabled={Boolean(yamlError)}>
              Visual
            </SegmentedControlItem>
            <SegmentedControlItem value="yaml" className="seg-item">
              YAML
            </SegmentedControlItem>
          </SegmentedControl>

          <button type="button" className="btn" onClick={copyCurrentYaml}>
            Copy YAML
          </button>

          {!isNew && writable && !isLocked && (
            removingBaseline ? (
              <button type="button" className="btn" onClick={cancelRemoveBaseline}>
                Keep baseline
              </button>
            ) : (
              <button
                type="button"
                className="btn ghost bl-danger-ghost"
                disabled={busy || saving}
                onClick={stageRemoveBaseline}
              >
                Remove baseline
              </button>
            )
          )}
        </div>
      </header>

      {isLocked && (
        <div className="bl-banner bl-banner-info">
          <span>
            <strong>
              Locked to <span className="mono">{specPath || 'spec file'}</span>.
            </strong>{' '}
            Preview changes here, then copy the YAML for a pull request.
          </span>
          <button type="button" className="btn small" onClick={copyCurrentYaml}>
            Copy YAML for PR
          </button>
        </div>
      )}

      {removingBaseline && (
        <div className="bl-banner bl-banner-drift">
          <span>
            <strong>
              Remove <span className="mono">{name}</span>?
            </strong>{' '}
            Review user impact in Preview below and enter a reason to save.
          </span>
          <button type="button" className="btn small" onClick={cancelRemoveBaseline}>
            Keep baseline
          </button>
        </div>
      )}

      {editorMode === 'yaml' ? (
        <section className="card bl-yaml-card">
          <div className="bl-yaml-toolbar">
            {yamlError ? (
              <StatusPill tone="bad" label="Fix YAML before switching to Visual" />
            ) : (
              <StatusPill
                tone="ok"
                label={`Synced · ${grants.length} access ${grants.length === 1 ? 'item' : 'items'}`}
              />
            )}
            <div className="bl-yaml-actions">
              <button
                type="button"
                className="btn small"
                onClick={() => {
                  setRfQuery('')
                  setRfOpen(true)
                }}
              >
                Resource finder (Ctrl + .)
              </button>
              <button
                type="button"
                className="btn small"
                onClick={() => {
                  handleYamlInput(SAMPLE_PASTE_YAML)
                  onNotify('ok', 'Pasted sample YAML block.')
                }}
              >
                Paste sample block
              </button>
              <button type="button" className="btn small" disabled={Boolean(yamlError)} onClick={formatYaml}>
                Format
              </button>
              <button type="button" className="btn small" onClick={copyCurrentYaml}>
                Copy
              </button>
            </div>
          </div>

          {yamlError && (
            <div className="bl-banner bl-banner-drift">
              <span>{yamlError}</span>
              <button type="button" className="btn small" onClick={revertYaml}>
                Revert
              </button>
            </div>
          )}

          <div className={yamlError ? 'bl-yaml-frame bl-yaml-frame-err' : 'bl-yaml-frame'}>
            <div className="bl-yaml-gutter" aria-hidden="true">
              {yamlGutter}
            </div>
            <textarea
              ref={yamlRef}
              className="bl-yaml-ta"
              spellCheck={false}
              aria-label="Baseline YAML"
              value={yamlText}
              onChange={(event) => handleYamlInput(event.target.value)}
            />
          </div>

          <p className="bl-yaml-hint">
            Paste a full baseline block (<span className="mono">id</span>, <span className="mono">when</span>,{' '}
            <span className="mono">grant</span>) or a list of <span className="mono">- app:</span> items to replace.
          </p>
        </section>
      ) : (
        <div className="bl-flow-stack">
          {/* 1. Who matches card (clean — zero matched-user pill/drawer here) */}
          <section className="card bl-card-overflow">
            <div className="card-head">
              <span className="bl-card-head-title">
                <ToolIcon tool={toolForApp('idp')} size={18} />
                <h2 className="card-title">Who matches</h2>
              </span>
              <button
                type="button"
                className="btn ghost small bl-head-push"
                disabled={refreshing}
                onClick={() => void refreshAttributes()}
              >
                {refreshing ? 'Refreshing…' : 'Refresh attributes'}
              </button>
            </div>

            <div className="bl-card-body">
              {schema?.error && (
                <p className="field-error bl-attr-error">
                  The system cannot read the attribute list: {schema.error}
                </p>
              )}

              {celMode ? (
                <div className="bl-cel-box">
                  <textarea
                    className="bl-textarea mono"
                    rows={2}
                    aria-label="Condition expression"
                    value={rawWhen}
                    onChange={(event) => updateRawWhen(event.target.value)}
                  />
                  <div>
                    <button type="button" className="btn ghost small" onClick={switchToSimpleConditions}>
                      Switch to simple conditions
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <div className="bl-cond-list">
                    {conds.map((c, idx) => {
                      const attrId = `bl-cond-attr-${idx}`
                      const opId = `bl-cond-op-${idx}`
                      const valId = `bl-cond-val-${idx}`
                      const valueSuggestions = c.attribute ? (attributesMap[c.attribute] ?? []) : []
                      return (
                        <div key={idx} className="bl-cond-item">
                          <div className="bl-cond-row">
                            <span className="bl-where-label">{idx === 0 ? 'Where' : 'And'}</span>
                            <div className="bl-cond-attr">
                              <AttributePicker
                                id={attrId}
                                label={`Attribute ${idx + 1}`}
                                names={schemaNames}
                                value={c.attribute}
                                onChange={(v) => updateCond(idx, { attribute: v })}
                              />
                            </div>
                            <div className="bl-cond-op">
                              <FormSelect
                                id={opId}
                                label={`Operator ${idx + 1}`}
                                value={c.op}
                                onChange={(v) => updateCond(idx, { op: v as ConditionOp })}
                              >
                                {(Object.keys(OP_LABEL) as ConditionOp[]).map((op) => (
                                  <option key={op} value={op}>
                                    {OP_LABEL[op]}
                                  </option>
                                ))}
                              </FormSelect>
                            </div>
                            <BaselineValueCombobox
                              id={valId}
                              label={`Value ${idx + 1}`}
                              op={c.op}
                              value={c.value}
                              options={valueSuggestions}
                              onChange={(v) => updateCond(idx, { value: v })}
                            />
                            {conds.length > 1 && (
                              <button
                                type="button"
                                className="btn ghost small bl-icon-remove"
                                aria-label={`Remove condition ${idx + 1}`}
                                onClick={() => removeCond(idx)}
                              >
                                ×
                              </button>
                            )}
                          </div>
                          {notInSchema(c.attribute) && (
                            <p className="field-error bl-cond-error">
                              {idpTitle()} has no attribute named {c.attribute}. Choose an attribute from the list.
                            </p>
                          )}
                        </div>
                      )
                    })}
                  </div>

                  <div className="bl-add-cond-wrap">
                    <button type="button" className="btn ghost small" onClick={addCond}>
                      + Add condition
                    </button>
                  </div>
                </>
              )}
            </div>
          </section>

          {/* 2. Expected access card */}
          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Expected access</h2>
              <button type="button" className="btn ghost small bl-head-push" onClick={openPasteMode}>
                Paste YAML block…
              </button>
            </div>

            {grants.length === 0 ? (
              <div className="bl-access-empty">
                Add the first app this role must have, or click <strong>Paste YAML block…</strong> to paste from a file.
              </div>
            ) : (
              <div className="bl-access-list">
                {grants.map((g, idx) => {
                  const showPool = g.app === 'gcp' && (g.path === 'federation' || Boolean(g.pool))
                  return (
                    <div key={idx} className="bl-access-row">
                      <div className="bl-access-main">
                        <span className="bl-access-app">
                          <ToolIcon tool={toolForApp(g.app || 'workspace')} size={18} />
                          <FormSelect
                            id={`bl-grant-app-${idx}`}
                            label={`Application ${idx + 1}`}
                            value={g.app}
                            onChange={(v) => updateGrant(idx, { app: v })}
                          >
                            {appChoices.map((a) => (
                              <option key={a} value={a}>
                                {appLabel(a)}
                              </option>
                            ))}
                          </FormSelect>
                        </span>

                        <Input
                          id={`bl-grant-group-${idx}`}
                          className="bl-input bl-access-group mono"
                          value={g.group}
                          aria-label={`Group name ${idx + 1}`}
                          placeholder="Group name (e.g. eng-platform)"
                          onValueChange={(v) => updateGrant(idx, { group: v })}
                        />

                        {g.app !== 'gcp' ? (
                          <div className="bl-access-role">
                            <FormSelect
                              id={`bl-grant-role-${idx}`}
                              label={`Role ${idx + 1}`}
                              value={g.role || 'member'}
                              onChange={(v) => updateGrant(idx, { role: v })}
                            >
                              <option value="member">member</option>
                              <option value="manager">manager</option>
                              <option value="owner">owner</option>
                            </FormSelect>
                          </div>
                        ) : (
                          <div className="bl-access-path">
                            <FormSelect
                              id={`bl-grant-path-${idx}`}
                              label={`Verification path ${idx + 1}`}
                              value={g.path || 'group'}
                              onChange={(v) => updateGrant(idx, { path: v })}
                            >
                              <option value="group">Via Google group</option>
                              <option value="federation">Via {idpTitle()} federation</option>
                              <option value="auto">Auto-detect path</option>
                            </FormSelect>
                          </div>
                        )}

                        <RowMenu
                          label={`Actions for access ${idx + 1}`}
                          items={[
                            { key: 'dup', text: 'Duplicate', run: () => duplicateGrant(idx) },
                            { key: 'yaml', text: 'Copy as YAML', run: () => copyGrantYaml(idx) },
                            { key: 'remove', text: 'Remove', run: () => removeGrant(idx) },
                          ]}
                        />
                      </div>

                      {g.app === 'gcp' && (
                        <div className="bl-gcp-fields">
                          <Input
                            id={`bl-grant-scope-${idx}`}
                            className="bl-input mono"
                            value={g.scope ?? ''}
                            aria-label={`GCP scope ${idx + 1}`}
                            placeholder="Scope (e.g. projects/platform-prod)"
                            onValueChange={(v) => updateGrant(idx, { scope: v })}
                          />
                          <Input
                            id={`bl-grant-binding-${idx}`}
                            className="bl-input mono"
                            value={g.binding ?? ''}
                            aria-label={`IAM role ${idx + 1}`}
                            placeholder="IAM role (e.g. roles/viewer)"
                            onValueChange={(v) => updateGrant(idx, { binding: v })}
                          />
                          {showPool && (
                            <Input
                              id={`bl-grant-pool-${idx}`}
                              className="bl-input mono"
                              value={g.pool ?? ''}
                              aria-label={`Federation pool ${idx + 1}`}
                              placeholder="Pool (e.g. okta-workforce)"
                              onValueChange={(v) => updateGrant(idx, { pool: v })}
                            />
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
              </div>
            )}

            <div className="bl-access-foot">
              <button type="button" className="btn" onClick={addGrant}>
                + Add access
              </button>
            </div>
          </section>
        </div>
      )}

      {/* Action Bar */}
      <div className="card bl-action-bar">
        <div className="bl-action-status">
          {localDiff.changed ? (
            <StatusPill tone={removingBaseline ? 'bad' : 'warn'} label={localDiff.deltaLabel} />
          ) : (
            <span className="bl-action-prompt">Open Preview to inspect matched {idpTitle()} users.</span>
          )}
        </div>
        <div className="bl-action-buttons">
          {localDiff.changed && (
            <button type="button" className="btn" disabled={busy || saving} onClick={resetDraft}>
              Reset
            </button>
          )}
          <button
            type="button"
            className="btn primary"
            disabled={busy || saving || Boolean(yamlError) || Boolean(idError) || (!removingBaseline && Boolean(ruleGap))}
            onClick={() => void handlePreviewClick()}
          >
            {busy ? 'Previewing…' : 'Preview'}
          </button>
        </div>
      </div>

      {/* Preview Card */}
      {previewOpen && (
        <section className="card bl-preview-card" aria-label="Preview">
          <div className="card-head bl-preview-head">
            <h2 className="card-title">Preview</h2>
            <button type="button" className="btn small bl-head-push" onClick={() => setPreviewOpen(false)}>
              Close
            </button>
          </div>

          <div className="bl-kpi-strip">
            <div className="bl-kpi-cell bl-kpi-users">
              <div>
                <div className="bl-kpi-label">{idpTitle()} users matched</div>
                <div className="bl-kpi-val">{matchedCount}</div>
              </div>
              <button
                type="button"
                className="btn ghost small"
                onClick={() => setPreviewShowUsers((v) => !v)}
              >
                {previewShowUsers ? 'Hide users' : 'View users'}
              </button>
            </div>

            <div className="bl-kpi-cell">
              <div className="bl-kpi-label">Access added</div>
              <div className="bl-kpi-val bl-kpi-ok">+{gainsCount}</div>
            </div>

            <div className="bl-kpi-cell">
              <div className="bl-kpi-label">Access removed</div>
              <div className="bl-kpi-val bl-kpi-drift">{lossesCount > 0 ? `−${lossesCount}` : '0'}</div>
            </div>
          </div>

          {previewShowUsers && (
            <div className="bl-preview-users">
              <div className="bl-preview-users-head">
                <span className="bl-kpi-label">
                  Matched {idpTitle()} users ({matchedCount})
                </span>
              </div>
              {matchedPeople.length === 0 ? (
                <div className="bl-preview-users-empty">
                  {removingBaseline
                    ? 'Baseline removal clears all expected access on this rule.'
                    : `No ${idpTitle()} users match this rule.`}
                </div>
              ) : (
                <ul className="bl-preview-users-list">
                  {matchedPeople.map((personName) => {
                    const email = emailByName.get(personName)
                    return (
                      <li key={personName} className="bl-preview-user-row">
                        <span>
                          <strong>{personName}</strong>
                          {email && <span className="muted"> {email}</span>}
                        </span>
                        {activeConditionBadge && <StatusPill tone="info" label={activeConditionBadge} dot={false} />}
                      </li>
                    )
                  })}
                  {matchedCount > matchedPeople.length && (
                    <li className="bl-preview-users-empty">
                      +{matchedCount - matchedPeople.length} more matched users
                    </li>
                  )}
                </ul>
              )}
            </div>
          )}

          {error && (
            <div className="error-box">
              <span>{error}</span>
            </div>
          )}

          {blocked.length > 0 && (
            <div className="error-box">
              <span>Cannot save: {blocked.join(' ')}</span>
            </div>
          )}

          <div className="table-wrap">
            <table className="bl-preview-table" aria-label="Preview changes">
              <thead>
                <tr>
                  <th>Change</th>
                  <th>App</th>
                  <th>Target</th>
                  <th>Next Sync</th>
                </tr>
              </thead>
              <tbody>
                {busy ? (
                  <tr>
                    <td colSpan={4} className="muted">
                      Computing preview…
                    </td>
                  </tr>
                ) : previewRows.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="muted">
                      {diffDirty
                        ? 'Draft changed since last preview. Click Preview to refresh.'
                        : `No pending changes (${impactCountText(matchedCount)} currently).`}
                    </td>
                  </tr>
                ) : (
                  previewRows.map((r) => (
                    <tr key={r.key}>
                      <td>
                        <StatusPill tone={r.tone} label={r.changeLabel} dot={false} />
                      </td>
                      <td>
                        <span className="app-line">
                          <ToolIcon tool={toolForApp(r.app)} size={15} />
                          <span>{r.appText}</span>
                        </span>
                      </td>
                      <td className="mono">{r.target}</td>
                      <td>{impactCountText(r.impacted)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="bl-preview-foot">
            <div className="bl-preview-reason">
              <Input
                id="bl-publish-reason"
                className={needsReason && !reasonOk ? 'bl-input bl-input-err' : 'bl-input'}
                value={reason}
                disabled={isLocked || !writable}
                maxLength={500}
                aria-label="Reason"
                placeholder={needsReason ? 'Reason (Required)' : 'Change note (optional)'}
                onValueChange={onReasonChange}
              />
              {!isLocked && localDiff.changed && ruleGap && <span className="bl-foot-hint">{ruleGap}</span>}
            </div>

            <div className="bl-preview-submit">
              {isLocked && <span className="bl-foot-hint">Locked to {specPath || 'spec file'}</span>}
              <button
                type="button"
                className="btn primary"
                disabled={!canSave}
                onClick={() => void onSave()}
              >
                {saving ? 'Saving…' : 'Save'}
              </button>
            </div>
          </div>
        </section>
      )}

      {/* Resource Finder (Ctrl + .) */}
      {rfOpen && (
        <FormDialog
          title="Resource finder"
          description={`Insert connected ${idpTitle()} attributes, groups, or Google Cloud (GCP) bindings.`}
          onClose={() => setRfOpen(false)}
          footer={
            <button type="button" className="btn" onClick={() => setRfOpen(false)}>
              Close
            </button>
          }
        >
          <div className="bl-rf-body">
            <Input
              type="search"
              className="bl-input"
              value={rfQuery}
              aria-label="Search resources"
              placeholder="Search attributes, groups, projects, or roles…"
              onValueChange={setRfQuery}
            />
            <div className="bl-rf-list">
              {rfFiltered.length === 0 ? (
                <div className="bl-rf-empty">No matching connected resources.</div>
              ) : (
                rfFiltered.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    className="bl-rf-item"
                    onClick={() => insertResource(item)}
                  >
                    <span className="bl-rf-item-main">
                      <ToolIcon tool={toolForApp(item.app)} size={16} />
                      <span className="bl-rf-item-text">
                        <span className="bl-rf-item-kind">{item.kindLabel}</span>
                        <span className="bl-rf-item-detail mono">{item.detail}</span>
                      </span>
                    </span>
                    <StatusPill tone="info" label="Insert" dot={false} />
                  </button>
                ))
              )}
            </div>
          </div>
        </FormDialog>
      )}
    </div>
  )
}
