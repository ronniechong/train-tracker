import { useState } from 'react'
import { Header } from '../Header'
import { Section, Placeholder } from '../Section'
import { SearchBox } from '../Search/SearchBox'
import { useNavTabs } from '../../hooks/useNavTabs'
import type { Loaded } from '../../hooks/useBusApi'
import type { Theme } from '../../hooks/useTheme'
import type { BusLive, BusPattern, BusRoute, BusRouteDetail, BusStop } from '../../api-types'
import { trackEvent } from '../../lib/analytics'
import { arrivalsAt, describeArrival } from '../../lib/busArrival'
import { routeLabel, searchBusRoutes } from '../../lib/busSearch'
import { cx } from '../../lib/cx'
import { formatTime } from '../../lib/formatTime'
import { haversineM } from '../../lib/geo'
import { directionColor } from '../../map/busGeometry'
import { SidebarFooter } from './SidebarFooter'
import sidebarStyles from './Sidebar.module.css'
import styles from './BusSidebar.module.css'

const dayFormatter = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' })

/** "20261227T161002Z" → "28 Dec 2026", or null if it isn't in that form. */
function timetableDate(version: string): string | null {
  const m = /^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/.exec(version)
  return m ? dayFormatter.format(new Date(`${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}Z`)) : null
}

function day(date: string): string {
  return dayFormatter.format(new Date(`${date}T00:00:00`))
}

function towards(destinations: string[]): string {
  return destinations.slice(0, 2).join(' / ')
}

function RouteBadge({ route }: { route: BusRoute }) {
  return route.number ? <span className={styles.badge}>{route.number}</span> : null
}

function Directions({ route, direction, counts, onSelect }: {
  route: BusRoute
  direction: number
  counts: Map<number, number>
  onSelect: (direction: number) => void
}) {
  return (
    <ul className={styles.directions}>
      {route.directions.map((d) => (
        <li key={d.id}>
          <button
            type="button"
            className={cx(styles.direction, d.id === direction && styles.selected)}
            aria-pressed={d.id === direction}
            onClick={() => onSelect(d.id)}
          >
            <span className={styles.swatch} style={{ backgroundColor: directionColor(d.id) }} />
            <span className={styles.grow}>To {towards(d.destinations)}</span>
            {counts.has(d.id) && (
              <span className={styles.dim}>{counts.get(d.id)} {counts.get(d.id) === 1 ? 'bus' : 'buses'}</span>
            )}
          </button>
        </li>
      ))}
    </ul>
  )
}

function StopPanel({ stop, live, pattern, index, onClear }: {
  stop: BusStop
  live: BusLive | null
  pattern: BusPattern | undefined
  index: number
  onClear: () => void
}) {
  const arrivals = live && pattern ? arrivalsAt(live, pattern, index) : []
  const others = stop.routes.filter((r) => r.id !== live?.route_id && r.number)
  return (
    <Section title="Your stop">
      <div className={styles.stopHeader}>
        <span className={styles.stopName}>{stop.name}{stop.bay && ` (bay ${stop.bay})`}</span>
        <button type="button" className={styles.clear} onClick={onClear} aria-label="Clear stop">×</button>
      </div>
      {live && arrivals.length === 0 && <Placeholder>No buses in the next 90 minutes</Placeholder>}
      <ul className={styles.arrivals}>
        {arrivals.map((arrival) => {
          const text = describeArrival(arrival, live!.generated_at)
          return (
            <li key={`${arrival.service_date}:${arrival.trip_id}:${arrival.stop_index}`} className={styles.arrival}>
              <span className={styles.time}>{text.time}</span>
              <span className={styles.arrivalDetail}>
                <span>To {arrival.destination}{arrival.last_stop && ', ends here'}</span>
                {text.estimate && <span className={styles.estimate}>{text.estimate}</span>}
                <span className={cx(styles.dim, arrival.state === 'cancelled' && styles.cancelled)}>{text.note}</span>
              </span>
            </li>
          )
        })}
      </ul>
      {stop.near_station && <p className={styles.meta}>Near {stop.near_station} station</p>}
      {others.length > 0 && <p className={styles.meta}>Also here: {others.map((r) => r.number).join(', ')}</p>}
      {stop.url && (
        <p className={styles.meta}>
          <a href={stop.url} target="_blank" rel="noopener noreferrer" data-goatcounter-click="click-ptv-stop-page">
            This stop on the PTV website
          </a>
        </p>
      )}
    </Section>
  )
}

function StopRow({ name, selected, live, pattern, index, onClick }: {
  name: string
  selected: boolean
  live: BusLive | null
  pattern: BusPattern
  index: number
  onClick: () => void
}) {
  const arrivals = live ? arrivalsAt(live, pattern, index) : []
  const next = arrivals[0] && describeArrival(arrivals[0], live!.generated_at)
  return (
    <li>
      <button type="button" className={cx(styles.stop, selected && styles.selected)} aria-pressed={selected} onClick={onClick}>
        <span className={styles.stopRowName}>{name}</span>
        <span className={styles.times}>
          {arrivals.length === 0 && live && <span className={styles.dim}>None in 90 min</span>}
          {arrivals.map((a) => (
            <span key={`${a.service_date}:${a.trip_id}:${a.stop_index}`}>
              {formatTime(a.scheduled_at)}
              {a.state === 'cancelled' && <span className={styles.cancelled}> cancelled</span>}
            </span>
          ))}
        </span>
        {next?.estimate && <span className={styles.estimate}>{next.estimate}</span>}
      </button>
    </li>
  )
}

/** Location is read once, compared here, and never sent or stored. */
function ClosestStop({ stops, onFound }: { stops: BusStop[]; onFound: (stopId: string) => void }) {
  const [message, setMessage] = useState<string | null>(null)
  function find(): void {
    trackEvent('click-bus-closest-stop')
    if (!navigator.geolocation) return setMessage('This browser can’t share a location')
    setMessage('Finding your location…')
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const away = (s: BusStop) => haversineM(coords.latitude, coords.longitude, s.lat, s.lon)
        const closest = stops.reduce((best, s) => (away(s) < away(best) ? s : best))
        const metres = away(closest)
        setMessage(`${closest.name} is ${metres < 1000 ? `${Math.round(metres / 10) * 10} m` : `${(metres / 1000).toFixed(1)} km`} away in a straight line`)
        onFound(closest.stop_id)
      },
      () => setMessage('Couldn’t get your location'),
      { timeout: 10_000, maximumAge: 60_000 },
    )
  }
  return (
    <>
      <button type="button" className={sidebarStyles.recenterButton} onClick={find}>Find my closest stop</button>
      <p className={styles.meta} role="status">{message}</p>
    </>
  )
}

function Status({ route, live, liveError }: { route: BusRoute; live: BusLive | null; liveError: boolean }) {
  const published = live && timetableDate(live.timetable_version)
  return (
    <Section title="Data status">
      {liveError && <p className={styles.warning}>Couldn’t refresh. {live ? 'These times may be out of date.' : 'Trying again shortly.'}</p>}
      {live?.predictions.stale && <p className={styles.warning}>PTV’s live predictions have stopped updating. Showing the timetable only.</p>}
      {live?.positions.stale && <p className={styles.warning}>PTV’s bus positions have stopped updating.</p>}
      {route.last_seen_at === null && <p className={styles.warning}>No bus on this route has reported its position since tracking began.</p>}
      <p className={styles.meta}>
        The main times are PTV’s timetable{published && `, as downloaded ${published}`}. PTV can change it during the day.
      </p>
      {live && (
        <p className={styles.meta}>
          “Likely” times are this project’s estimate: PTV’s live prediction, widened by how far off
          it was between {day(live.range_basis.measured_from)} and {day(live.range_basis.measured_to)}. About 1 bus
          in 5 falls outside, and it may be less accurate at other times of year.
        </p>
      )}
    </Section>
  )
}

interface BusSidebarProps {
  routes: Loaded<BusRoute[]>
  /** From the URL; may not match any route. */
  routeId: string | null
  route: BusRoute | null
  direction: number
  detail: BusRouteDetail | null
  detailError: boolean
  live: BusLive | null
  liveError: boolean
  busCounts: Map<number, number>
  stop: BusStop | null
  open: boolean
  theme: Theme
  onThemeChange: (theme: Theme) => void
  onSelectRoute: (route: BusRoute) => void
  onClearRoute: () => void
  onSelectDirection: (direction: number) => void
  onSelectStop: (stopId: string | null, source: 'list' | 'closest') => void
  onRecenter: () => void
}

export function BusSidebar({
  routes, routeId, route, direction, detail, detailError, live, liveError, busCounts, stop, open, theme,
  onThemeChange, onSelectRoute, onClearRoute, onSelectDirection, onSelectStop, onRecenter,
}: BusSidebarProps) {
  const navTabs = useNavTabs()
  const [patternId, setPatternId] = useState<string | null>(null)

  const running = detail?.patterns.filter((p) => p.trips_today > 0) ?? []
  const patterns = running.length > 0 ? running : (detail?.patterns ?? [])
  const chosen = patterns.find((p) => p.id === patternId) ?? patterns[0]
  const pattern = stop && !chosen?.stop_ids.includes(stop.stop_id)
    ? (detail?.patterns.find((p) => p.stop_ids.includes(stop.stop_id)) ?? chosen)
    : chosen
  const stopsById = new Map(detail?.stops.map((s) => [s.stop_id, s]))

  return (
    <aside className={cx(sidebarStyles.sidebar, styles.sidebar, open && sidebarStyles.open, !open && styles.closed)}>
      <Header
        theme={theme} onThemeChange={onThemeChange} tabs={navTabs} activeTabId="bus"
        tagline="Tracking buses, almost real-time 😅"
      />
      <SearchBox
        title="Find a bus"
        placeholder="Route number, place or town…"
        emptyText="No matching route"
        search={(query) => searchBusRoutes(routes.data ?? [], query)}
        keyOf={(r) => r.id}
        onSelect={onSelectRoute}
        renderResult={(r) => (
          <>
            <span className={styles.result}><RouteBadge route={r} /> {r.name}</span>
            <span className={styles.dim}>To {r.directions.map((d) => d.destinations[0]).join(' or ')}</span>
          </>
        )}
      />
      {routes.error && <Section><Placeholder>Bus data isn’t available right now. Try again later.</Placeholder></Section>}
      {!routes.error && !routeId && (
        <Section><Placeholder>Search for a route to see its stops, times and buses.</Placeholder></Section>
      )}
      {routes.data && routeId && !route && (
        <Section><Placeholder>That route isn’t in the current timetable.</Placeholder></Section>
      )}
      {route && (
        <>
          <Section title="Route">
            <div className={styles.stopHeader}>
              <span className={styles.stopName}><RouteBadge route={route} /> {route.name}</span>
              <button type="button" className={styles.clear} onClick={onClearRoute} aria-label={`Clear route ${routeLabel(route)}`}>×</button>
            </div>
            <Directions route={route} direction={direction} counts={busCounts} onSelect={onSelectDirection} />
            <button
              type="button"
              className={sidebarStyles.recenterButton}
              onClick={() => {
                trackEvent('click-bus-recenter-map')
                onRecenter()
              }}
            >
              Recenter map
            </button>
          </Section>
          {stop && (
            <StopPanel
              stop={stop} live={live} pattern={pattern} index={pattern?.stop_ids.indexOf(stop.stop_id) ?? -1}
              onClear={() => onSelectStop(null, 'list')}
            />
          )}
          <Section title="Stops">
            {detailError && <Placeholder>Couldn’t load this route’s stops. Try again later.</Placeholder>}
            {!detail && !detailError && <Placeholder>Loading stops…</Placeholder>}
            {detail && detail.stops.length > 0 && (
              <ClosestStop stops={detail.stops} onFound={(id) => id !== stop?.stop_id && onSelectStop(id, 'closest')} />
            )}
            {pattern && patterns.length > 1 && (
              <label className={styles.variation}>
                <span className={styles.dim}>This route varies. Showing:</span>
                <select
                  value={pattern.id}
                  onChange={(event) => {
                    trackEvent('select-bus-variation')
                    setPatternId(event.target.value)
                  }}
                >
                  {[...new Set([...patterns, pattern])].map((p) => (
                    <option key={p.id} value={p.id}>
                      {towards(p.destinations)}: {p.stop_ids.length} stops, {p.trips_today} trips today
                    </option>
                  ))}
                </select>
              </label>
            )}
            {pattern && (
              <ol className={styles.stops}>
                {pattern.stop_ids.map((id, index) => (
                  <StopRow
                    key={`${id}:${index}`}
                    name={stopsById.get(id)?.name ?? id}
                    selected={id === stop?.stop_id}
                    live={live}
                    pattern={pattern}
                    index={index}
                    onClick={() => onSelectStop(id, 'list')}
                  />
                ))}
              </ol>
            )}
          </Section>
          <Status route={route} live={live} liveError={liveError} />
        </>
      )}
      <SidebarFooter />
    </aside>
  )
}
