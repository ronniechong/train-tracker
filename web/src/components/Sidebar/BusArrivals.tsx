import type { BusArrival, BusArrivalState } from '../../api-types'
import { describeArrival } from '../../lib/busArrival'
import { placeName } from '../../lib/busNames'
import { cx } from '../../lib/cx'
import panel from '../StationPanel/StationPanel.module.css'
import styles from './BusArrivals.module.css'

const BADGE_CLASS: Record<BusArrivalState, string> = {
  live: panel.onTimeBadge,
  predicted: panel.scheduledBadge,
  scheduled: panel.scheduledBadge,
  not_tracked: panel.scheduledBadge,
  cancelled: panel.cancelledBadge,
}

/** Used by both the sidebar and the map popup, so they can't disagree.
 * `compact` is one line per bus, for when the destination is shown elsewhere. */
export function BusArrivals({ arrivals, now, compact = false }: {
  arrivals: BusArrival[]
  now: string
  compact?: boolean
}) {
  return (
    <ul className={cx(panel.scheduleList, compact && styles.compact)}>
      {arrivals.map((arrival) => {
        const text = describeArrival(arrival, now)
        const detail = [text.estimate, text.note, arrival.last_stop && 'Ends here'].filter(Boolean).join(' · ')
        return (
          <li key={`${arrival.service_date}:${arrival.trip_id}:${arrival.stop_index}`} className={panel.scheduleRow}>
            {!compact && (
              <span className={panel.scheduleHeadsign} title={arrival.destination}>{placeName(arrival.destination)}</span>
            )}
            <span className={panel.scheduleTime}>{text.time}</span>
            {compact && <span className={styles.inlineDetail}>{detail}</span>}
            <span className={BADGE_CLASS[arrival.state]}>{text.badge}</span>
            {!compact && detail && <span className={styles.arrivalDetail}>{detail}</span>}
          </li>
        )
      })}
    </ul>
  )
}
