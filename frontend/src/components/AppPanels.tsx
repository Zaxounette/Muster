import type { MutableRefObject } from 'react'
import type { Tab } from '../appMeta'
import type { CommercialSettingsTab } from '../extensions'
import type { Me, Overview, PersonEntry, PersonFilter, Product, SetupState } from '../types'
import { ApiTokensPanel } from './ApiTokensPanel'
import { BaselinesPanel } from './BaselinesPanel'
import { ConnectorsPanel } from './ConnectorsPanel'
import { CoveragePanel } from './CoveragePanel'
import { FindingsPanel } from './FindingsPanel'
import { FindingTypePage } from './FindingTypePage'
import { GrantsPanel } from './GrantsPanel'
import { OverviewPanel } from './OverviewPanel'
import { PeoplePanel } from './PeoplePanel'
import { SetupChecklist } from './SetupChecklist'
import type { SetupTarget } from './SetupChecklist'

interface AppPanelsProps {
  activeTab: Tab
  activeCommercialTab: CommercialSettingsTab | null
  tenant: string
  version: number
  me: Me
  signedIn: boolean
  signInOn: boolean
  noConnector: boolean
  setupData: SetupState | null
  overviewData: Overview | null
  overviewLoading: boolean
  overviewError: string | null
  rcFocus: string | null
  typeFocus: string | null
  personFilter: PersonFilter | null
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
  openGrant: (id: string) => void
  openRootCause: (target: Product, id: string) => void
  openFindingType: (id: string) => void
  openSetupTarget: (target: SetupTarget) => void
}

export function AppPanels({
  activeTab,
  activeCommercialTab,
  tenant,
  version,
  me,
  signedIn,
  signInOn: _signInOn,
  noConnector,
  setupData,
  overviewData,
  overviewLoading,
  overviewError,
  rcFocus,
  typeFocus,
  personFilter,
  pendingSearch,
  can,
  hasFeature,
  refresh,
  notify,
  setTab,
  setRcFocus,
  setTypeFocus,
  setPersonFilter,
  setPaneFor,
  openGrant,
  openRootCause,
  openFindingType,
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
          canAdmin={can('settings:write')}
          onOpen={openSetupTarget}
          onChanged={refresh}
          onNotify={notify}
        />
      ) : (
        <div className="panel-state">Loading setup steps…</div>
      )

    case 'overview':
      return (
        <>
          {setupData && noConnector && (
            <SetupChecklist
              data={setupData}
              canAdmin={can('settings:write')}
              onOpen={openSetupTarget}
              onChanged={refresh}
              onNotify={notify}
            />
          )}
          {setupData && !noConnector && setupData.necessary_open > 0 && (() => {
            const req = setupData.steps.filter((s) => s.necessary)
            const reqDone = req.filter((s) => s.done).length
            const reqPct = Math.round((100 * reqDone) / (req.length || 1))
            return (
              <div className="banner info setup-banner">
                <div className="setup-banner-main">
                  <strong>
                    Setup: {reqDone} of {req.length} required steps done
                  </strong>
                  <span className="setup-bar" role="img" aria-label={`${reqDone} of ${req.length} required steps done`}>
                    <span style={{ width: `${Math.max(reqPct, 2)}%` }} />
                  </span>
                </div>
                <button type="button" className="btn" onClick={() => setTab('setup')}>
                  Continue setup →
                </button>
              </div>
            )
          })()}
          {overviewError && (
            <div className="error-box">
              <span>{overviewError}</span>
              <button type="button" className="btn small" onClick={refresh}>
                Try again
              </button>
            </div>
          )}
          {noConnector ? null : overviewData ? (
            <OverviewPanel
              data={overviewData}
              onNavigate={(next, search) => {
                setPersonFilter(null)
                setRcFocus(null)
                pendingSearch.current = search ?? null
                setTab(next)
              }}
              onOpenRootCause={(id) => {
                setPersonFilter(null)
                setRcFocus(id)
                setTab('findings')
              }}
              onOpenLeavers={() => {
                setTab('leaver-findings')
              }}
            />
          ) : (
            overviewLoading && <div className="panel-state">Loading overview…</div>
          )}
        </>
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
        />
      )

    case 'people':
    case 'exits':
    case 'movers':
      return <PeoplePanel version={version} onOpenPerson={setPaneFor} />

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
      return can('connectors:read') ? <ConnectorsPanel version={version} onNotify={notify} /> : null

    case 'baselines':
      return can('spec:read') ? (
        <BaselinesPanel canWrite={can('spec:write')} hasFeature={hasFeature} onNotify={notify} onPublished={refresh} />
      ) : null

    case 'finding-types':
      return typeFocus ? (
        <FindingTypePage
          key={typeFocus}
          typeId={typeFocus}
          canWrite={can('settings:write')}
          onBack={() => {
            setTypeFocus(null)
            setTab('findings')
          }}
          onOpenRootCause={(target, id) => {
            setTypeFocus(null)
            openRootCause(target, id)
          }}
          onNotify={notify}
          onChanged={refresh}
        />
      ) : null

    case 'api-tokens':
      return can('api_tokens:write') ? <ApiTokensPanel tenant={tenant} onNotify={notify} /> : null

    default:
      return null
  }
}
