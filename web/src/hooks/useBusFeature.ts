import { useFlags, useFlagsmithLoading } from '@flagsmith/flagsmith/react'
import type { VlineRouteGate } from './useVlineFeature'

/** `bus-tracker` gates both the Bus tab and the `/bus` route. */
export function useBusFeatureEnabled(): boolean {
  const flags = useFlags(['bus-tracker'])
  return flags['bus-tracker']?.enabled ?? false
}

/** Waits for the flags to load, so a direct visit isn't redirected early. */
export function useBusRouteGate(): VlineRouteGate {
  const enabled = useBusFeatureEnabled()
  const loadingState = useFlagsmithLoading()
  if (loadingState?.isLoading) return 'loading'
  return enabled ? 'enabled' : 'disabled'
}
