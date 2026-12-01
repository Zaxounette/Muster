export { ApiError, UNAUTHORIZED_EVENT, errorMessage, getToken, isAbortError, setToken } from './api/client'
export type { DownloadResult } from './api/client'

import { authApi } from './api/auth'
import { testsApi } from './api/tests'
import { accessApi } from './api/access'
import { settingsApi } from './api/settings'

export const api = {
  ...authApi,
  ...testsApi,
  ...accessApi,
  ...settingsApi,
}
