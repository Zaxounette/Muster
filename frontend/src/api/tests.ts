import type {
  IssueTab,
  ActionKind,
  AssigneeOption,
  ChainStat,
  Finding,
  FindingGroup,
  FindingGroupsResponse,
  FindingsResponse,
  Overview,
  Product,
  FindingTypeView,
  CheckGroup,
  RemediationLinkView,
  FindingTypeDetail,
  UnifiedTestsResponse,
} from '../types'
import { query, request } from './client'

export const testsApi = {
  tests: (
    params: {
      lifecycle?: 'active' | 'mover' | 'leaver' | 'all'
      status?: string
      phase?: string
      app?: string
      kind?: 'access' | 'risk' | 'all'
      q?: string
    } = {},
    signal?: AbortSignal,
  ) => request<UnifiedTestsResponse>(`/tests${query(params)}`, { signal }),

  overview: (product: Product = 'baseline', signal?: AbortSignal) =>
    request<Overview>(`/overview${query({ product })}`, { signal }),

  chains: () => request<{ chains: ChainStat[] }>('/chains'),

  findings: (
    params: {
      status?: string
      kind?: string
      app?: string
      product?: Product
      person?: string
      mine?: 'true'
      issues?: IssueTab | 'all'
      lifecycle?: 'active' | 'mover' | 'all'
    } = {},
    signal?: AbortSignal,
  ) => request<FindingsResponse>(`/findings${query(params)}`, { signal }),

  acknowledge: (id: string, body: { assignee?: string; note?: string }) =>
    request<Finding>(`/findings/${encodeURIComponent(id)}/acknowledge`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  mute: (id: string, body: { minutes: number; note?: string }) =>
    request<Finding>(`/findings/${encodeURIComponent(id)}/mute`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  assign: (id: string, body: { assignee: string }) =>
    request<Finding>(`/findings/${encodeURIComponent(id)}/assign`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  reopen: (id: string) =>
    request<Finding>(`/findings/${encodeURIComponent(id)}/reopen`, {
      method: 'POST',
    }),

  findingGroups: (
    params: {
      status?: string
      app?: string
      product?: Product
      person?: string
      mine?: 'true'
      issues?: IssueTab | 'all'
      lifecycle?: 'active' | 'mover' | 'all'
    } = {},
    signal?: AbortSignal,
  ) =>
    request<FindingGroupsResponse>(`/finding-groups${query(params)}`, { signal }),

  findingGroup: (id: string) => request<FindingGroup>(`/finding-groups/${encodeURIComponent(id)}`),

  groupAction: (
    id: string,
    action: ActionKind,
    body?: { assignee?: string; note?: string; minutes?: number },
  ) =>
    request<FindingGroup>(
      `/finding-groups/${encodeURIComponent(id)}/${action}`,
      {
        method: 'POST',
        body: body === undefined ? undefined : JSON.stringify(body),
      },
    ),

  reconcile: (
    scope: 'fast' | 'medium' | 'full',
    opts?: { app?: string; person_id?: string; from_inventory?: boolean },
  ) =>
    request<{
      run_id: string
      scope: string
      status: string
      grants: number
      open_findings: number
    }>(
      `/reconcile${query({
        scope,
        app: opts?.app,
        person_id: opts?.person_id,
        from_inventory: opts?.from_inventory === undefined ? undefined : String(opts.from_inventory),
      })}`,
      { method: 'POST' },
    ),

  assignees: (q: string) => request<{ options: AssigneeOption[] }>(`/assignees${query({ q })}`),

  findingTypes: (all = false) =>
    request<{ types: FindingTypeView[]; kinds: FindingTypeView[]; hidden?: number; groups?: CheckGroup[] }>(
      `/finding-types${all ? '?all=true' : ''}`,
    ),
  findingType: (id: string) => request<FindingTypeDetail>(`/finding-types/${encodeURIComponent(id)}`),
  setCheckEnabled: (id: string, enabled: boolean) =>
    request<{ id: string; enabled: boolean }>(`/finding-types/${encodeURIComponent(id)}/enabled`, {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),

  addRootCauseLink: (id: string, body: { url: string; label: string }) =>
    request<RemediationLinkView>(`/finding-groups/${encodeURIComponent(id)}/links`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  removeRootCauseLink: (id: string, linkId: string) =>
    request<null>(`/finding-groups/${encodeURIComponent(id)}/links/${encodeURIComponent(linkId)}`, { method: 'DELETE' }),

  bulkFindings: (body: {
    finding_ids: string[]
    action: ActionKind
    assignee?: string
    note?: string
    minutes?: number
  }) =>
    request<{ changed: number; skipped: number; missing: number }>('/findings/bulk', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

}
