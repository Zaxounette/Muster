import type { MutableRefObject } from 'react'
import type { Tab } from '../appMeta'
import type { CommercialSettingsTab } from '../extensions'
import type { Me, Overview, PersonEntry, PersonFilter, Product, SetupState } from '../types'
import { ApiTokensPanel } from './ApiTokensPanel'
import { BaselinesPanel } from './BaselinesPanel'
import { ConnectorsPanel } from './ConnectorsPanel'
import { CoveragePanel } from './CoveragePanel'
import { FindingsPanel } from './FindingsPanel'
import { GracePeriodsPanel } from './GracePeriodsPanel'
import { GrantsPanel } from './GrantsPanel'
import { PeoplePanel } from './PeoplePanel'
import { PersonPage } from './PersonPage'
import { SetupChecklist } from './SetupChecklist'
import type { SetupTarget } from './SetupChecklist'

interface AppPanelsProps {
  activeTab: Tab
  activeCommercialTab: CommercialSettingsTab | null
  tenant: string
  baselineEditId: string | null
  setBaselineEditId: (id: string | null) => void
  version: number
  me: Me
  signedIn: boolean
  signInOn: boolean
  noConnector: boolean
  setupData: SetupState | null
  testsTotal: number | null
  overviewData: Overview | null
  rcFocus: string | null
  typeFocus: string | null
  personFilter: PersonFilter | null
  activePersonId: string | null
  activePersonEntry: PersonEntry | null
  pendingSearch: MutableRefObject<string | null>
  can: (permission: string) => boolean
  hasFeature: (feature: string) => boolean
  refresh: () => void
  notify: (kind: 'ok' | 'error', text: string) => void
  setTab: (tab: Tab) => void
  setRcFocus: (id: string | null) => void
  setTypeFocus: (id: string | null) => void
  setPersonFilter: (person: PersonFilter | null) => void
  setPaneFor: (person: PersonEntry | null) => void
  onClosePerson: () => void
  onOpenTestForPerson: (testId: string, person: PersonFilter) => void
  openGrant: (id: string) => void
  openRootCause: (target: Product, id: string) => void
  openFindingType: (id: string) => void
  openGracePeriods: (focusKey?: string | null, fromGroupId?: string | null) => void
  openSetupTarget: (target: SetupTarget) => void
}

export function AppPanels({
  activeTab,
  activeCommercialTab,
  tenant,
  baselineEditId,
  setBaselineEditId,
  version,
  me,
  signedIn,
  signInOn: _signInOn,
  noConnector: _noConnector,
  setupData,
  testsTotal,
  overviewData,
  rcFocus,
  typeFocus: _typeFocus,
  personFilter,
  activePersonId,
  activePersonEntry,
  pendingSearch: _pendingSearch,
  can,
  hasFeature,
  refresh,
  notify,
  setTab,
  setRcFocus,
  setTypeFocus: _setTypeFocus,
  setPersonFilter,
  setPaneFor,
  onClosePerson,
  onOpenTestForPerson,
  openGrant,
  openRootCause: _openRootCause,
  openFindingType,
  openGracePeriods,
  openSetupTarget,
}: AppPanelsProps) {
  if (activeCommercialTab) {
    return (
      <>
        {activeCommercialTab.render({
          tenant,
          version,
          can,
          hasFeature,
          notify,
          refresh,
          openGrant,
          openTests: () => setTab('findings'),
        })}
      </>
    )
  }

  switch (activeTab) {
    case 'setup':
      return setupData ? (
        <SetupChecklist
          data={setupData}
          version={version}
          testsTotal={testsTotal}
          canAdmin={can('settings:write')}
          onOpen={openSetupTarget}
          onChanged={refresh}
          onNotify={notify}
        />
      ) : (
        <div className="panel-state">Loading setup steps…</div>
      )

    case 'findings':
      return (
        <FindingsPanel
          signedIn={signedIn}
          overview={overviewData}
          onOpenFindingType={openFindingType}
          version={version}
          canWrite={can('findings:write')}
          canEditSpec={can('spec:write')}
          canManageTests={can('settings:write')}
          canRetest={can('reconcile:run')}
          hasFeature={hasFeature}
          onOpenGrant={openGrant}
          onNotify={notify}
          onMutated={refresh}
          me={me.user.email}
          person={personFilter}
          onClearPerson={() => setPersonFilter(null)}
          focusGroup={rcFocus}
          onFocusGroup={setRcFocus}
          onOpenGracePeriods={openGracePeriods}
        />
      )

    case 'leaver-findings':
      return (
        <FindingsPanel
          signedIn={signedIn}
          overview={overviewData}
          onOpenFindingType={openFindingType}
          product="leavers"
          version={version}
          canWrite={can('findings:write')}
          canEditSpec={can('spec:write')}
          canManageTests={can('settings:write')}
          canRetest={can('reconcile:run')}
          hasFeature={hasFeature}
          onOpenGrant={openGrant}
          onNotify={notify}
          onMutated={refresh}
          me={me.user.email}
          person={personFilter}
          onClearPerson={() => setPersonFilter(null)}
          focusGroup={rcFocus}
          onFocusGroup={setRcFocus}
          onOpenGracePeriods={openGracePeriods}
        />
      )

    case 'people':
      return activePersonId ? (
        <PersonPage
          personId={activePersonId}
          initialPerson={activePersonEntry}
          version={version}
          onBack={onClosePerson}
          onOpenTest={onOpenTestForPerson}
        />
      ) : (
        <PeoplePanel version={version} onOpenPerson={setPaneFor} />
      )

    case 'grants':
      return <GrantsPanel version={version} onOpenGrant={openGrant} />

    case 'coverage':
      return (
        <CoveragePanel
          version={version}
          onOpenGrant={openGrant}
          onOpenConnections={() => setTab('connectors')}
          canManageConnectors={can('connectors:read')}
          hasFeature={hasFeature}
          onNotify={notify}
        />
      )

    case 'connectors':
      return can('connectors:read') ? (
        <ConnectorsPanel version={version} onNotify={notify} onMutated={refresh} />
      ) : null

    case 'grace-periods':
      return (
        <GracePeriodsPanel
          version={version}
          canWrite={can('spec:write')}
          hasFeature={hasFeature}
          onNotify={notify}
          onSaved={refresh}
          onOpenTest={(groupId) => {
            setRcFocus(groupId)
            setTab('findings')
          }}
        />
      )

    case 'baselines':
      return can('spec:read') ? (
        <BaselinesPanel
          canWrite={can('spec:write')}
          hasFeature={hasFeature}
          onNotify={notify}
          onPublished={refresh}
          editingId={baselineEditId}
          onEditChange={setBaselineEditId}
        />
      ) : null

    case 'finding-types':
      return null

    case 'api-tokens':
      return can('api_tokens:write') ? <ApiTokensPanel tenant={tenant} onNotify={notify} /> : null

    default:
      return null
  }
}
