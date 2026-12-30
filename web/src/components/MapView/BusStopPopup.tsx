import type { BusLive, BusRoute, BusStop } from '../../api-types'
import { BusArrivals } from '../Sidebar/BusArrivals'
import { StopTitle } from '../Sidebar/BusTitles'
import panel from '../StationPanel/StationPanel.module.css'
import styles from './BusStopPopup.module.css'

const MAX_OTHER_ROUTES = 8

export function BusStopPopup({ stop, route, live, direction }: {
  stop: BusStop
  route: BusRoute
  live: Map<number, BusLive> | null
  direction: number
}) {
  const dirs = [...new Set([direction, ...route.directions.map((d) => d.id), ...(live?.keys() ?? [])])]
  const perDir = dirs.flatMap((id) => {
    const body = live?.get(id)
    const arrivals = body?.stops.find((s) => s.stop_id === stop.stop_id)?.arrivals ?? []
    return arrivals.length > 0 ? [{ id, now: body!.generated_at, arrivals }] : []
  })
  const others = stop.routes.filter((r) => r.id !== route.id && r.number).map((r) => r.number)
  const more = others.length - MAX_OTHER_ROUTES
  return (
    <div className={styles.popup}>
      <StopTitle stop={stop} heading />
      {stop.near_station && <p className={panel.caption}>Near {stop.near_station} station</p>}
      {live && perDir.length === 0 && (
        <BusArrivals route={route} arrivals={[]} now={live.get(direction)?.generated_at ?? ''} />
      )}
      {perDir.map((d) => (
        <BusArrivals key={d.id} route={route} arrivals={d.arrivals} now={d.now} />
      ))}
      {others.length > 0 && (
        <p className={panel.caption}>
          Also here: {others.slice(0, MAX_OTHER_ROUTES).join(', ')}{more > 0 && ` and ${more} more`}
        </p>
      )}
    </div>
  )
}
