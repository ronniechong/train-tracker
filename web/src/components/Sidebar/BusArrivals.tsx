import type { BusArrival, BusArrivalState, BusRoute } from '../../api-types'
import { describeArrival } from '../../lib/busArrival'
import { shortPlaceName } from '../../lib/busNames'
import { cx } from '../../lib/cx'
import panel from '../StationPanel/StationPanel.module.css'
import styles from './BusArrivals.module.css'

const BADGE_CLASS: Record<BusArrivalState, string> = {
  live: panel.onTimeBadge,
  predicted: panel.scheduledBadge,
  scheduled: panel.scheduledBadge,
  not_tracked: panel.scheduledBadge,
  cancelled: panel.cancelledBadge,
  skipped: panel.cancelledBadge,
}

/** The next buses at a stop, for both the sidebar and the map popup. One line
 * per bus when they all go to the same place, which the heading then names. */
export function BusArrivals({ route, arrivals, now }: { route: BusRoute; arrivals: BusArrival[]; now: string }) {
  const destinations = [...new Set(arrivals.map((a) => shortPlaceName(a.destination)))]
  const compact = destinations.length === 1
  return (
    <>
      <h3 className={cx(panel.directionLabel, styles.service)}>
        {route.number || 'Next buses'}{compact && ` to ${destinations[0]}`}
      </h3>
      {arrivals.length === 0 && <p className={panel.empty}>No buses in the next 90 minutes.</p>}
      <ul className={cx(panel.scheduleList, compact && styles.compact)}>
        {arrivals.map((arrival) => {
          const text = describeArrival(arrival, now)
          const detail = [text.estimate, text.note, arrival.last_stop && 'Ends here'].filter(Boolean).join(' · ')
          return (
            <li key={`${arrival.service_date}:${arrival.trip_id}:${arrival.stop_index}`} className={panel.scheduleRow}>
              {!compact && (
                <span className={panel.scheduleHeadsign} title={arrival.destination}>{shortPlaceName(arrival.destination)}</span>
              )}
              <span className={panel.scheduleTime}>{text.time}</span>
              {compact && <span className={styles.inlineDetail}>{detail}</span>}
              <span className={BADGE_CLASS[arrival.state]}>{text.badge}</span>
              {!compact && detail && <span className={styles.arrivalDetail}>{detail}</span>}
            </li>
          )
        })}
      </ul>
    </>
  )
}
