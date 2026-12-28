import type { BusLive, BusRoute, BusStop } from '../../api-types'
import { BusArrivals } from '../Sidebar/BusArrivals'
import { StopTitle } from '../Sidebar/BusTitles'
import panel from '../StationPanel/StationPanel.module.css'
import styles from './BusStopPopup.module.css'

const MAX_OTHER_ROUTES = 8

export function BusStopPopup({ stop, route, live }: { stop: BusStop; route: BusRoute; live: BusLive | null }) {
  const arrivals = live?.stops.find((s) => s.stop_id === stop.stop_id)?.arrivals ?? []
  const others = stop.routes.filter((r) => r.id !== route.id && r.number).map((r) => r.number)
  const more = others.length - MAX_OTHER_ROUTES
  return (
    <div className={styles.popup}>
      <StopTitle stop={stop} heading />
      {stop.near_station && <p className={panel.caption}>Near {stop.near_station} station</p>}
      {live && <BusArrivals route={route} arrivals={arrivals} now={live.generated_at} />}
      {others.length > 0 && (
        <p className={panel.caption}>
          Also here: {others.slice(0, MAX_OTHER_ROUTES).join(', ')}{more > 0 && ` and ${more} more`}
        </p>
      )}
    </div>
  )
}
