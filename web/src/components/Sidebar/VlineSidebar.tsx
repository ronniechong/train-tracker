import { Header } from '../Header'
import { VlineLegend } from '../Legend/VlineLegend'
import { StatusPanel } from '../StatusPanel'
import { TrainList } from '../TrainList'
import { VlineStationPanel } from '../StationPanel/VlineStationPanel'
import { Section } from '../Section'
import { useNavTabs } from '../../hooks/useNavTabs'
import { cx } from '../../lib/cx'
import { trackEvent } from '../../lib/analytics'
import type { LiveState } from '../../hooks/useLiveFeed'
import type { StationScheduleState } from '../../hooks/useStationSchedule'
import type { Theme } from '../../hooks/useTheme'
import { SidebarFooter } from './SidebarFooter'
import styles from './Sidebar.module.css'

interface VlineSidebarProps {
  liveState: LiveState
  hiddenRouteIds: ReadonlySet<string>
  onToggleRoute: (routeId: string, visible: boolean) => void
  hideGhosts: boolean
  onToggleHideGhosts: (hide: boolean) => void
  highlightedTripId: string | null
  onSelectTrain: (tripId: string) => void
  selectedStationId: string | null
  onClearStation: () => void
  onRecenter: () => void
  theme: Theme
  onThemeChange: (theme: Theme) => void
  /** Only meaningful below the mobile breakpoint -- see Sidebar.module.css.
   * Ignored (sidebar always visible) above it, same as Metro's Sidebar. */
  open: boolean
  schedule: StationScheduleState
}

/** V/Line's sidebar reuses Metro's existing shell rather than inventing a
 * new pattern -- Header/StatusPanel as-is, a V/Line-specific line-style
 * Legend, a genuinely new V/Line-only TrainList, and a StationPanel with
 * full schedule parity with Metro's own (see VlineStationPanel.tsx).
 * Search/Announcements are omitted entirely rather than shown as broken
 * or empty: neither feature (station search, service alerts, weekly
 * digest) exists for V/Line, so there's nothing for a "not available"
 * state to attach to. */
export function VlineSidebar({
  liveState,
  hiddenRouteIds,
  onToggleRoute,
  hideGhosts,
  onToggleHideGhosts,
  highlightedTripId,
  onSelectTrain,
  selectedStationId,
  onClearStation,
  onRecenter,
  theme,
  onThemeChange,
  open,
  schedule,
}: VlineSidebarProps) {
  const navTabs = useNavTabs()

  return (
    <aside className={cx(styles.sidebar, open && styles.open)}>
      <Header theme={theme} onThemeChange={onThemeChange} tabs={navTabs} activeTabId="vline" />
      <VlineLegend hiddenRouteIds={hiddenRouteIds} onToggle={onToggleRoute} />
      <Section>
        <button
          type="button"
          className={styles.recenterButton}
          onClick={() => {
            trackEvent('click-vline-recenter-map')
            onRecenter()
          }}
        >
          Recenter map
        </button>
      </Section>
      <TrainList
        trains={liveState.trains}
        hiddenRouteIds={hiddenRouteIds}
        hideGhosts={hideGhosts}
        highlightedTripId={highlightedTripId}
        onSelectTrain={onSelectTrain}
      />
      <VlineStationPanel
        stationId={selectedStationId}
        trains={liveState.trains}
        hideGhosts={hideGhosts}
        onClear={onClearStation}
        schedule={schedule}
      />
      <StatusPanel liveState={liveState} hideGhosts={hideGhosts} onToggleHideGhosts={onToggleHideGhosts} grow />
      <SidebarFooter />
    </aside>
  )
}
