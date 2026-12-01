import type { MutableRefObject } from 'react'
import { TabsPanel } from '@ui-sdk/react/tabs'
import type { Tab } from '../appMeta'
import type { Me, Overview, PersonEntry, PersonFilter, Product, SetupState } from '../types'
import { ApiTokensPanel } from './ApiTokensPanel'
import { BaselinesPanel } from './BaselinesPanel'
import { ConnectorsPanel } from './ConnectorsPanel'
import { CoveragePanel } from './CoveragePanel'
import { FindingsPanel } from './FindingsPanel'
import { FindingTypePage } from './FindingTypePage'
import { FindingTypesPanel } from './FindingTypesPanel'
import { GrantsPanel } from './GrantsPanel'
import { LeaversPanel } from './LeaversPanel'
import { MoversPanel } from './MoversPanel'
import { OverviewPanel } from './OverviewPanel'
import { PeoplePanel } from './PeoplePanel'
import { SetupChecklist } from './SetupChecklist'
import type { SetupTarget } from './SetupChecklist'
import { UsersPanel } from './UsersPanel'

interface AppPanelsProps {
  activeTab: Tab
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
  return (
    <>
      <TabsPanel value="setup">
        {setupData ? (
          <SetupChecklist
            data={setupData}
            canAdmin={can('settings:write')}
            onOpen={openSetupTarget}
            onChanged={refresh}
            onNotify={notify}
          />
        ) : (
          <div className="panel-state">Loading setup steps…</div>
        )}
      </TabsPanel>

      <TabsPanel value="overview">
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
      </TabsPanel>

      <TabsPanel value="findings">
        <FindingsPanel
          signedIn={signedIn}
          onOpenFindingType={openFindingType}
          version={version}
          canWrite={can('findings:write')}
          canEditSpec={can('spec:write')}
          canManageTests={can('settings:write')}
          onOpenGrant={openGrant}
          onNotify={notify}
          onMutated={refresh}
          me={me.user.email}
          person={personFilter}
          onClearPerson={() => setPersonFilter(null)}
          focusGroup={activeTab === 'findings' ? rcFocus : null}
          onFocusGroup={setRcFocus}
        />
      </TabsPanel>

      <TabsPanel value="people">
        <PeoplePanel version={version} onOpenPerson={setPaneFor} />
      </TabsPanel>

      <TabsPanel value="exits">
        <LeaversPanel version={version} onOpenGrant={openGrant} />
      </TabsPanel>

      <TabsPanel value="movers">
        <MoversPanel version={version} onOpenGrant={openGrant} />
      </TabsPanel>

      <TabsPanel value="leaver-findings">
        <FindingsPanel
          signedIn={signedIn}
          onOpenFindingType={openFindingType}
          product="leavers"
          version={version}
          canWrite={can('findings:write')}
          onOpenGrant={openGrant}
          onNotify={notify}
          onMutated={refresh}
          me={me.user.email}
          person={personFilter}
          onClearPerson={() => setPersonFilter(null)}
          focusGroup={activeTab === 'leaver-findings' ? rcFocus : null}
          onFocusGroup={setRcFocus}
        />
      </TabsPanel>

      <TabsPanel value="grants">
        <GrantsPanel version={version} onOpenGrant={openGrant} />
      </TabsPanel>

      <TabsPanel value="coverage">
        <CoveragePanel version={version} onOpenGrant={openGrant} onOpenConnections={() => setTab('connectors')} />
      </TabsPanel>

      {can('connectors:read') && (
        <TabsPanel value="connectors">
          <ConnectorsPanel version={version} onNotify={notify} />
        </TabsPanel>
      )}

      {can('spec:read') && (
        <TabsPanel value="baselines">
          <BaselinesPanel
            canWrite={can('spec:write')}
            onNotify={notify}
            onPublished={refresh}
          />
        </TabsPanel>
      )}

      <TabsPanel value="finding-types">
        {typeFocus ? (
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
        ) : (
          <FindingTypesPanel
            canWrite={can('settings:write')}
            onOpen={setTypeFocus}
            onNotify={notify}
            onChanged={refresh}
          />
        )}
      </TabsPanel>

      {can('users:read') && (
        <TabsPanel value="users">
          <UsersPanel onNotify={notify} />
        </TabsPanel>
      )}

      {can('api_tokens:write') && (
        <TabsPanel value="api-tokens">
          <ApiTokensPanel tenant={tenant} onNotify={notify} />
        </TabsPanel>
      )}
    </>
  )
}
