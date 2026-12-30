import { Fragment, useState, type ReactNode } from 'react'
import { Header } from '../Header'
import { Section, Placeholder } from '../Section'
import { SearchBox } from '../Search/SearchBox'
import { useNavTabs } from '../../hooks/useNavTabs'
import type { Loaded } from '../../hooks/useBusApi'
import type { Theme } from '../../hooks/useTheme'
import type { BusLive, BusRoute, BusRouteDetail, BusStop } from '../../api-types'
import { trackEvent } from '../../lib/analytics'
import { arrivalsAt, describeArrival, isStopping, serviceChanges } from '../../lib/busArrival'
import { shortPlaceName } from '../../lib/busNames'
import { routeLabel, searchBusRoutes } from '../../lib/busSearch'
import { busVariations, type BusVariation } from '../../lib/busVariations'
import { cx } from '../../lib/cx'
import { haversineM } from '../../lib/geo'
import { directionColor } from '../../map/busGeometry'
import { BusArrivals } from './BusArrivals'
import { RouteTitle, StopTitle } from './BusTitles'
import { SidebarFooter } from './SidebarFooter'
import sidebarStyles from './Sidebar.module.css'
import panel from '../StationPanel/StationPanel.module.css'
import search from '../Search/Search.module.css'
import list from '../TrainList/TrainList.module.css'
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

// destinations come commonest-first: [0] is the direction's real terminus,
// the rest are short-turn ends, shown as secondary "also" text rather than
// joined like co-destinations.
function towards(destinations: string[]): { primary: string; variants: string[] } {
  const [primary = '', ...variants] = [...new Set(destinations.map(shortPlaceName))]
  return { primary, variants }
}

function PanelHeader({ title, clearLabel, onClear }: { title: ReactNode; clearLabel: string; onClear: () => void }) {
  return (
    <div className={panel.header}>
      {title}
      <button type="button" className={panel.close} onClick={onClear} aria-label={clearLabel}>×</button>
    </div>
  )
}

function Directions({ route, direction, counts, onSelect }: {
  route: BusRoute
  direction: number
  counts: Map<number, number>
  onSelect: (direction: number) => void
}) {
  return (
    <ul className={styles.directions}>
      {route.directions.map((d) => {
        const { primary, variants } = towards(d.destinations)
        return (
        <li key={d.id}>
          <button
            type="button"
            className={cx(list.row, styles.direction, d.id === direction && list.highlighted)}
            aria-pressed={d.id === direction}
            onClick={() => onSelect(d.id)}
          >
            <span className={panel.swatch} style={{ backgroundColor: directionColor(d.id) }} />
            <span className={styles.grow}>
              To {primary}
              {variants.length > 0 && (
                <span className={styles.directionAlt} title={variants.join(', ')}>
                  also {variants.slice(0, 2).join(', ')}
                  {variants.length > 2 && ` +${variants.length - 2} more`}
                </span>
              )}
            </span>
            {counts.has(d.id) && (
              <span className={panel.trainMeta}>{counts.get(d.id)} {counts.get(d.id) === 1 ? 'bus' : 'buses'}</span>
            )}
          </button>
        </li>
        )
      })}
    </ul>
  )
}

function ServiceChanges({ live, stopsById }: { live: BusLive; stopsById: Map<string, BusStop> }) {
  const { cancelledTrips, skippedStopIds } = serviceChanges(live)
  const names = skippedStopIds.map((id) => stopsById.get(id)?.name).filter(Boolean)
  return (
    <>
      {cancelledTrips > 0 && (
        <p className={styles.warning}>PTV says {cancelledTrips} {cancelledTrips === 1 ? 'trip is' : 'trips are'} cancelled in this direction.</p>
      )}
      {names.length > 0 && <p className={styles.warning}>PTV says some buses won’t stop at: {names.join('; ')}.</p>}
    </>
  )
}

function StopPanel({ route, stop, live, variation, index, onClear }: {
  route: BusRoute
  stop: BusStop
  live: BusLive | null
  variation: BusVariation | undefined
  index: number
  onClear: () => void
}) {
  const arrivals = live && variation ? arrivalsAt(live, variation, index) : []
  const others = stop.routes.filter((r) => r.id !== route.id && r.number)
  return (
    <Section title="Stop">
      <PanelHeader title={<StopTitle stop={stop} heading />} clearLabel="Clear stop" onClear={onClear} />
      {stop.near_station && <p className={panel.caption}>Near {stop.near_station} station</p>}
      {live && <BusArrivals route={route} arrivals={arrivals} now={live.generated_at} />}
      {others.length > 0 && <p className={panel.caption}>Also here: {others.map((r) => r.number).join(', ')}</p>}
      {stop.url && (
        <p className={panel.caption}>
          <a href={stop.url} target="_blank" rel="noopener noreferrer" data-goatcounter-click="click-ptv-stop-page">
            This stop on the PTV website
          </a>
        </p>
      )}
    </Section>
  )
}

function StopRow({ stop, selected, live, variation, index, onClick }: {
  stop: BusStop
  selected: boolean
  live: BusLive | null
  variation: BusVariation
  index: number
  onClick: () => void
}) {
  const arrivals = live ? arrivalsAt(live, variation, index) : []
  const nextIndex = arrivals.findIndex(isStopping)
  const next = nextIndex >= 0 ? describeArrival(arrivals[nextIndex], live!.generated_at) : null
  const later = arrivals.filter((_, i) => i !== nextIndex)
  return (
    <li>
      <button type="button" className={cx(list.row, selected && list.highlighted)} aria-pressed={selected} onClick={onClick}>
        <span className={list.rowMain}>
          <StopTitle stop={stop} />
          <span className={styles.times}>
            {arrivals.length === 0 && live && <span className={panel.trainMeta}>None in 90 min</span>}
            {/* The next bus pairs its timetable time with its own likely
                range; later trips stay as plain times (their ranges are in
                the stop's arrivals panel). */}
            {next && (
              <span className={styles.slot}>
                <span>{next.time}</span>
                {next.estimate && <span className={styles.slotEstimate}>{next.estimate}</span>}
              </span>
            )}
            {later.length > 0 && (
              <span className={styles.later}>
                {next ? 'then ' : ''}
                {later.map((a, i) => {
                  const text = describeArrival(a, live!.generated_at)
                  return (
                    <Fragment key={`${a.service_date}:${a.trip_id}:${a.stop_index}`}>
                      {i > 0 && ', '}
                      {text.time}
                      {!isStopping(a) && <span className={panel.cancelledBadge}> {text.badge}</span>}
                    </Fragment>
                  )
                })}
              </span>
            )}
          </span>
        </span>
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
      <p className={cx(panel.caption, styles.status)} role="status">{message}</p>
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
      {live && live.unlisted_buses > 0 && (
        <p className={styles.warning}>
          {live.unlisted_buses === 1 ? '1 more bus is' : `${live.unlisted_buses} more buses are`} running on this
          route but not listed in the timetable we have, so we can’t show where or when.
        </p>
      )}
      {route.last_seen_at === null && <p className={styles.warning}>No bus on this route has reported its position since tracking began.</p>}
      <p className={panel.caption}>
        The main times are PTV’s timetable{published && `, as downloaded ${published}`}. PTV can change it during the day.
      </p>
      {live && (
        <p className={panel.caption}>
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
  const [variationId, setVariationId] = useState<string | null>(null)

  const variations = busVariations(detail)
  const chosen = variations.find((v) => v.id === variationId) ?? variations[0]
  const variation = stop && !chosen?.stopIds.includes(stop.stop_id)
    ? (variations.find((v) => v.stopIds.includes(stop.stop_id)) ?? chosen)
    : chosen
  const tripsToday = variations.reduce((sum, v) => sum + v.tripsToday, 0)
  const stopsById = new Map(detail?.stops.map((s) => [s.stop_id, s]))

  return (
    <aside className={cx(sidebarStyles.sidebar, styles.sidebar, open && sidebarStyles.open, !open && styles.closed)}>
      <Header
        theme={theme} onThemeChange={onThemeChange} tabs={navTabs} activeTabId="bus"
        tagline="Tracking buses, almost real-time 😅"
      />
      <SearchBox
        title="Find a bus"
        placeholder="Choose or search a route…"
        emptyText={routes.data ? 'No matching route' : 'Loading routes…'}
        browse
        search={(query) => searchBusRoutes(routes.data ?? [], query)}
        keyOf={(r) => r.id}
        onSelect={onSelectRoute}
        renderResult={(r) => (
          <RouteTitle route={r} />
        )}
      />
      {routes.error && <Section><Placeholder>Bus data isn’t available right now. Try again later.</Placeholder></Section>}
      {!routes.error && !routeId && (
        <Section><Placeholder>Choose a route to see its stops, times and buses.</Placeholder></Section>
      )}
      {routes.data && routeId && !route && (
        <Section><Placeholder>That route isn’t in the current timetable.</Placeholder></Section>
      )}
      {route && (
        <>
          <Section title="Route">
            <PanelHeader title={<RouteTitle route={route} heading />} clearLabel={`Clear route ${routeLabel(route)}`} onClear={onClearRoute} />
            <Directions route={route} direction={direction} counts={busCounts} onSelect={onSelectDirection} />
            {live && <ServiceChanges live={live} stopsById={stopsById} />}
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
              route={route} stop={stop} live={live} variation={variation} index={variation?.stopIds.indexOf(stop.stop_id) ?? -1}
              onClear={() => onSelectStop(null, 'list')}
            />
          )}
          <Section title="Stops">
            {detailError && <Placeholder>Couldn’t load this route’s stops. Try again later.</Placeholder>}
            {!detail && !detailError && <Placeholder>Loading stops…</Placeholder>}
            {detail && detail.stops.length > 0 && (
              <ClosestStop stops={detail.stops} onFound={(id) => id !== stop?.stop_id && onSelectStop(id, 'closest')} />
            )}
            {variation && variations.length > 1 && (
              <label className={styles.variation}>
                <span className={panel.trainMeta}>This route varies. Showing:</span>
                <select
                  className={cx(search.input, search.dropdown)}
                  value={variation.id}
                  onChange={(event) => {
                    trackEvent('select-bus-variation')
                    setVariationId(event.target.value)
                  }}
                >
                  {variations.map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}
                </select>
              </label>
            )}
            {variation && (
              <p className={panel.caption}>
                {variation.stopIds.length} stops · {variation.tripsToday}
                {variations.length > 1 && ` of ${tripsToday}`} {tripsToday === 1 ? 'trip' : 'trips'} today
              </p>
            )}
            {variation && (
              <ol className={styles.stops}>
                {variation.stopIds.map((id, index) => {
                  const rowStop = stopsById.get(id)
                  return rowStop && (
                    <StopRow
                      key={`${id}:${index}`}
                      stop={rowStop}
                      selected={id === stop?.stop_id}
                      live={live}
                      variation={variation}
                      index={index}
                      onClick={() => onSelectStop(id, 'list')}
                    />
                  )
                })}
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
