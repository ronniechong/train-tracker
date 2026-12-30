import type { BusRoute, BusStop } from '../../api-types'
import { routeNameParts, shortPlaceName, stopNameParts } from '../../lib/busNames'
import { cx } from '../../lib/cx'
import styles from './BusTitles.module.css'

export function RouteTitle({ route, heading = false }: { route: BusRoute; heading?: boolean }) {
  const { main, via, labels } = routeNameParts(route.name)
  return (
    <span className={cx(styles.routeTitle, heading && styles.heading)}>
      <span className={styles.routeNumber}>{route.number}</span>{' '}
      <span className={styles.titleText}>
        <span className={styles.titleMain}>{shortPlaceName(main)}</span>{' '}
        {via && <span className={styles.titleSub}>via {shortPlaceName(via)}</span>}{' '}
        {labels.map((label) => <span key={label} className={styles.label}>{label}</span>)}
      </span>
    </span>
  )
}

export function StopTitle({ stop, heading = false }: { stop: BusStop; heading?: boolean }) {
  const { main, at } = stopNameParts(stop.name)
  return (
    <span className={cx(styles.titleText, heading && styles.heading)}>
      <span className={styles.titleMain}>{main}</span>{' '}
      {at && <span className={styles.titleSub}>at {at}</span>}{' '}
      {stop.bay && <span className={styles.label}>{stop.bay}</span>}
    </span>
  )
}
