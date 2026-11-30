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

  grants: (params: {
    app?: string
    result?: string
    product?: string
    lifecycle?: 'active' | 'mover' | 'leaver' | 'all'
    q?: string
    limit?: number
    offset?: number
  } = {}) => request<GrantsResponse>(`/grants${query(params)}`),

  grant: (id: string) =>
    request<GrantDetail>(`/grants/${encodeURIComponent(id)}`),

  /** M1: a risk, in the same shape as an access. */
  risk: (id: string) =>
    request<GrantDetail>(`/risks/${encodeURIComponent(id)}`),

  people: () => request<PeopleResponse>('/people'),

  personDetail: (key: string) => request<PersonDetail>(`/people/detail${query({ key })}`),

  leavers: () => request<LeaversResponse>('/leavers'),

  movers: () => request<MoversResponse>('/movers'),
}
