import { createContext, useContext } from 'react'

/** What the empty states need to say why a list is empty. */
export interface SetupInfo {
  /** Enabled connectors; null while it loads. */
  connectors: number | null
  /** Finished reconcile passes; null while it loads. */
  passes: number | null
  /** Opens the setup checklist. */
  openSetup?: () => void
}

export const SetupContext = createContext<SetupInfo>({ connectors: null, passes: null })

export function useSetupInfo(): SetupInfo {
  return useContext(SetupContext)
}
