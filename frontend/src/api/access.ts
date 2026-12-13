import type {
  CoverageGapsResponse,
  CoverageReport,
  GrantDetail,
  GrantsResponse,
  LeaversResponse,
  MoversResponse,
  PeopleResponse,
  PersonDetail,
} from '../types'
import { query, request } from './client'

export const accessApi = {
  coverageGaps: (app?: string) =>
    request<CoverageGapsResponse>(`/coverage-gaps${query({ app })}`),

  coverage: (params: { app?: string; reason?: string; days?: number } = {}) =>
    request<CoverageReport>(`/coverage${query(params)}`),

  grants: (
    params: {
      app?: string
      result?: string
      product?: string
      lifecycle?: 'active' | 'mover' | 'leaver' | 'all'
      q?: string
      limit?: number
      offset?: number
    } = {},
    signal?: AbortSignal,
  ) => request<GrantsResponse>(`/grants${query(params)}`, { signal }),

  grant: (id: string, signal?: AbortSignal) =>
    request<GrantDetail>(`/grants/${encodeURIComponent(id)}`, { signal }),

  /** M1: a risk, in the same shape as an access. */
  risk: (id: string, signal?: AbortSignal) =>
    request<GrantDetail>(`/risks/${encodeURIComponent(id)}`, { signal }),

  people: (signal?: AbortSignal) => request<PeopleResponse>('/people', { signal }),

  personDetail: (key: string) => request<PersonDetail>(`/people/detail${query({ key })}`),
  personDetailById: (personId: string) =>
    request<PersonDetail>(`/people/detail${query({ person_id: personId })}`),

  leavers: () => request<LeaversResponse>('/leavers'),

  movers: () => request<MoversResponse>('/movers'),
}
