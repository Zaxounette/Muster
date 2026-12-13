import type {
  AddToBaselinePreview,
  AttributeList,
  BaselineGrant,
  BaselineMatch,
  BaselineOptions,
  BaselinesResponse,
  Connector,
  ConnectorBootstrap,
  ConnectorMapping,
  ConnectorSaveRequest,
  ConnectorSaveResult,
  ConnectorsResponse,
  DiscoverBaselinesResponse,
  GracePeriodsResponse,
  LiveSpec,
  PublishResult,
  SetupState,
  SpecDiff,
  SpecVersionInfo,
} from '../types'
import { request } from './client'

export const settingsApi = {
  connectors: () => request<ConnectorsResponse>('/connectors'),

  connectorBootstrap: (pluginId: string) =>
    request<{ plugin_id: string; bootstrap: ConnectorBootstrap | null }>(
      `/connectors/${encodeURIComponent(pluginId)}/bootstrap`,
    ),

  connectorMapping: (id: string) =>
    request<ConnectorMapping>(`/connectors/${encodeURIComponent(id)}/mapping`),

  saveConnectorConfig: (id: string, body: ConnectorSaveRequest) =>
    request<ConnectorSaveResult>(`/connectors/${encodeURIComponent(id)}/config`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  testConnector: (id: string) =>
    request<Connector>(`/connectors/${encodeURIComponent(id)}/test`, {
      method: 'POST',
    }),

  specSource: () => request<{ path: string; yaml: string }>('/spec/source'),

  specLive: () => request<LiveSpec>('/spec'),

  gracePeriods: (signal?: AbortSignal) => request<GracePeriodsResponse>('/grace-periods', { signal }),

  baselines: () => request<BaselinesResponse>('/baselines'),
  discoverBaselines: (minConfidence?: number, minCohortSize?: number) => {
    const qs = new URLSearchParams()
    if (minConfidence !== undefined) qs.set('min_confidence', String(minConfidence))
    if (minCohortSize !== undefined) qs.set('min_cohort_size', String(minCohortSize))
    const suffix = qs.toString()
    return request<DiscoverBaselinesResponse>(`/baselines/discover${suffix ? `?${suffix}` : ''}`)
  },
  setup: (signal?: AbortSignal) => request<SetupState>('/setup', { signal }),
  setupBaselinesReviewed: () => request<SetupState>('/setup/baselines-reviewed', { method: 'POST' }),
  baselineAttributes: () => request<AttributeList>('/baselines/attributes'),
  baselineAttributesRefresh: () => request<AttributeList>('/baselines/attributes/refresh', { method: 'POST' }),
  baselineMatch: (when: string) =>
    request<BaselineMatch>('/baselines/match', { method: 'POST', body: JSON.stringify({ when }) }),
  baselineDraft: (
    id: string,
    body: { when?: string; grant?: BaselineGrant[]; previous_id?: string | null; remove?: boolean },
  ) => request<{ yaml: string }>(`/baselines/${encodeURIComponent(id)}/draft`, { method: 'POST', body: JSON.stringify(body) }),

  specVersions: () => request<{ versions: SpecVersionInfo[] }>('/spec/versions'),

  specVersion: (version: number) => request<SpecVersionInfo>(`/spec/versions/${version}`),

  specPublish: (yaml: string, reason: string, baseVersion: number | null) =>
    request<PublishResult>('/spec', {
      method: 'PUT',
      body: JSON.stringify({ yaml, reason, base_version: baseVersion }),
    }),

  specRestore: (version: number, reason: string, baseVersion: number | null) =>
    request<PublishResult>(`/spec/versions/${version}/restore`, {
      method: 'POST',
      body: JSON.stringify({ reason, base_version: baseVersion }),
    }),

  specPreview: (proposed: string) =>
    request<SpecDiff>('/spec/preview', { method: 'POST', body: JSON.stringify({ proposed }) }),

  specPreviewMarkdown: (proposed: string) =>
    request<{ markdown: string }>('/spec/preview?format=markdown', {
      method: 'POST',
      body: JSON.stringify({ proposed }),
    }),

  baselineOptions: (findingId: string) =>
    request<BaselineOptions>(`/findings/${encodeURIComponent(findingId)}/baseline-options`),

  addToBaseline: (findingId: string, body: { baseline_id: string; reason?: string; dry_run?: boolean }) =>
    request<AddToBaselinePreview | (PublishResult & { baseline_id: string; access: string })>(
      `/findings/${encodeURIComponent(findingId)}/add-to-baseline`,
      { method: 'POST', body: JSON.stringify(body) },
    ),
}
