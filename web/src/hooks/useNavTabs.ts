import type { TabDef } from '../components/Tabs'
import { useBusFeatureEnabled } from './useBusFeature'
import { useVlineFeatureEnabled } from './useVlineFeature'

/** The page switcher in every header. Undefined when Metro is the only page. */
export function useNavTabs(): TabDef[] | undefined {
  const vline = useVlineFeatureEnabled()
  const bus = useBusFeatureEnabled()
  const tabs: TabDef[] = [{ id: 'metro', label: 'Metro', to: '/' }]
  if (vline) tabs.push({ id: 'vline', label: 'V/Line', to: '/vline' })
  if (bus) tabs.push({ id: 'bus', label: 'Bus', to: '/bus' })
  return tabs.length > 1 ? tabs : undefined
}
