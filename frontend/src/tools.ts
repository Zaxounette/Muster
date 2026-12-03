import { idpName } from './idp'

export type Tool = 'workday' | 'okta' | 'workspace' | 'gcp' | 'slack' | 'github' | 'idp' | 'generic'

export const TOOL_NAMES: Record<Tool, string> = {
  workday: 'Workday',
  okta: 'Okta',
  workspace: 'Google Workspace',
  gcp: 'Google Cloud (GCP)',
  slack: 'Slack',
  github: 'GitHub',
  // M5: the connected identity provider's own name.
  get idp() {
    return idpName() || 'Identity provider'
  },
  generic: 'Unknown source',
}

/** Which tool a hop belongs to, for the flow markers. */
export function toolForHop(kind: string, app: string): Tool {
  if (kind === 'hr_attribute') return 'workday'
  if (['idp_profile', 'rule', 'idp_group', 'push'].includes(kind)) return 'okta'
  // C4: the last use is read from the app, like its state.
  if (kind === 'app_state' || kind === 'usage') {
    if (app === 'workspace' || app === 'gcp' || app === 'slack' || app === 'github') return app
    return 'generic'
  }
  if (['scim', 'app_presence', 'usergroup'].includes(kind)) return 'slack'
  if (['google_group', 'group_expansion'].includes(kind)) return 'workspace'
  if (['iam_binding', 'federation', 'federation_session'].includes(kind)) return 'gcp'
  return 'generic'
}

/** Icons for a chain label, e.g. "Okta → group → GCP IAM". */
export function chainTools(chain: string): Tool[] {
  if (chain.includes('GitHub')) return ['okta', 'github']
  if (chain.includes('Slack')) return ['okta', 'slack']
  if (chain.includes('federation')) return ['okta', 'gcp']
  if (chain.includes('GCP IAM')) return ['okta', 'workspace', 'gcp']
  if (chain.includes('Workspace')) return ['okta', 'workspace']
  return ['okta', 'generic']
}

/** Tool for an app name used in tables and the vendor status card. */
export function toolForApp(app: string): Tool {
  if (app === 'workspace' || app === 'gcp' || app === 'slack' || app === 'okta' || app === 'github') return app
  if (app === 'idp') {
    return idpName().toLowerCase() === 'okta' ? 'okta' : 'idp'
  }
  return 'generic'
}

/** The tool behind a directory account: the IdP account is named by its source plugin. */
export function accountTool(app: string, source: string): Tool {
  if (app !== 'idp') return toolForApp(app)
  // The directory plugin's mark when the product has one; else a neutral IdP mark.
  const tool = toolForApp(source.split(':')[0])
  return tool === 'generic' ? 'idp' : tool
}

/** Display name of a directory account's tool. */
export function accountToolName(app: string, source: string): string {
  const tool = accountTool(app, source)
  if (tool !== 'generic') return TOOL_NAMES[tool]
  return app === 'idp' ? idpName() || 'Identity provider' : app
}
