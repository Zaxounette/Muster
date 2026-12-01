import { createContext, useContext } from 'react'
import type { Capabilities } from './types'

export interface CapabilitiesValue {
  capabilities: Capabilities | null
  hasFeature: (feature: string) => boolean
}

export const CapabilitiesContext = createContext<CapabilitiesValue>({
  capabilities: null,
  hasFeature: () => false,
})

export function useCapabilities(): CapabilitiesValue {
  return useContext(CapabilitiesContext)
}
