import { useEffect, useMemo, useState } from 'react'
import { Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { DrawerToggle } from '../DrawerToggle/DrawerToggle'
import { BusMapView } from '../MapView/BusMapView'
import { BusStopPopup } from '../MapView/BusStopPopup'
import { BusSidebar } from '../Sidebar/BusSidebar'
import { useBusLive, useBusRouteDetails, useBusRoutes } from '../../hooks/useBusApi'
import { useBusRouteGate } from '../../hooks/useBusFeature'
import { useTheme } from '../../hooks/useTheme'
import { trackBusRouteSelect, trackEvent } from '../../lib/analytics'
import { forgetBus, rememberBus, rememberedBus } from '../../lib/busMemory'
import { busMapData, busMarkers } from '../../map/busGeometry'
import { BUS_AREA } from '../../map/busMapConfig'
import type { BusRoute } from '../../api-types'
import appStyles from '../../App.module.css'

function busPath(routeId: string, direction: number, stopId: string | null): string {
  const path = `/bus/${encodeURIComponent(routeId)}/${direction}`
  return stopId ? `${path}?stop=${encodeURIComponent(stopId)}` : path
}

/** The URL holds the route, direction and stop, so any view can be bookmarked. */
export function BusPage() {
  const gate = useBusRouteGate()
  const enabled = gate === 'enabled'
  const navigate = useNavigate()
  const { routeId, direction: directionParam } = useParams()
  const [searchParams] = useSearchParams()
  const [theme, setTheme] = useTheme()
  // Mobile off-canvas drawer over the map, same as the train page: the map
  // is always the hero and the sidebar slides in behind the hamburger.
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [recenterRequest, setRecenterRequest] = useState<number | null>(null)
  const [selectedBusId, setSelectedBusId] = useState<string | null>(null)
  // Bus tracking, same state shape as the train page's: trackedBusId
  // survives while the bus stays in the feed (the marker manager's removal
  // callback clears it), isFollowing pauses on manual pan/zoom until the
  // resume CTA.
  const [trackedBusId, setTrackedBusId] = useState<string | null>(null)
  const [isFollowingBus, setIsFollowingBus] = useState(false)

  const routes = useBusRoutes(enabled)
  const route = routes.data?.find((r) => r.id === routeId) ?? null
  const direction = route?.directions.find((d) => String(d.id) === directionParam)?.id ?? route?.directions[0]?.id ?? 0
  const stopId = searchParams.get('stop')

  const details = useBusRouteDetails(route)
  const live = useBusLive(route)
  const detail = details.data?.get(direction) ?? null
  const stop = detail?.stops.find((s) => s.stop_id === stopId) ?? null

  const mapData = useMemo(() => busMapData(details.data, direction, BUS_AREA), [details.data, direction])
  const markers = useMemo(
    () => busMarkers(route, live.data, details.data),
    [route, live.data, details.data],
  )

  useEffect(() => {
    if (!enabled || routeId) return
    const saved = rememberedBus()
    if (saved) navigate(busPath(saved.routeId, saved.direction, saved.stopId), { replace: true })
  }, [enabled, routeId, navigate])

  useEffect(() => {
    if (route) rememberBus({ routeId: route.id, direction, stopId })
  }, [route, direction, stopId])

  if (gate === 'loading') return null
  if (gate === 'disabled') return <Navigate to="/" replace />

  function selectRoute(next: BusRoute): void {
    trackBusRouteSelect(next.id)
    setSelectedBusId(null)
    setDrawerOpen(false)
    navigate(busPath(next.id, next.directions[0].id, null))
  }

  function clearRoute(): void {
    trackEvent('click-bus-clear-route')
    forgetBus()
    setSelectedBusId(null)
    navigate('/bus')
  }

  function selectDirection(next: number): void {
    if (!route || next === direction) return
    trackEvent('select-bus-direction')
    navigate(busPath(route.id, next, null))
  }

  function handleToggleTrackBus(id: string): void {
    if (trackedBusId === id) {
      setTrackedBusId(null)
      setIsFollowingBus(false)
    } else {
      setTrackedBusId(id)
      setIsFollowingBus(true)
    }
    setSelectedBusId(null)
  }

  // The marker manager reports every marker teardown -- a route or
  // direction change rebuilds the marker set, so this also untracks a bus
  // left behind by either.
  function handleBusRemoved(id: string): void {
    if (id !== trackedBusId) return
    setTrackedBusId(null)
    setIsFollowingBus(false)
  }

  function selectStop(next: string | null, source: 'list' | 'map' | 'closest'): void {
    if (!route) return
    const chosen = next === stopId ? null : next
    if (chosen === null && stopId === null) return
    if (chosen) trackEvent('select-bus-stop', `via ${source}`)
    if (chosen && source !== 'map') setDrawerOpen(false)
    navigate(busPath(route.id, direction, chosen), { replace: true })
  }

  return (
    <div className={appStyles.shell}>
      <DrawerToggle open={drawerOpen} onToggle={() => setDrawerOpen((prev) => !prev)} />
      {drawerOpen && (
        <div
          className={appStyles.drawerBackdrop}
          onClick={() => {
            trackEvent('click-dismiss-drawer-backdrop')
            setDrawerOpen(false)
          }}
        />
      )}
      <BusSidebar
        routes={routes}
        routeId={routeId ?? null}
        route={route}
        direction={direction}
        detail={detail}
        detailError={details.error}
        live={live.data?.get(direction) ?? null}
        liveError={live.error}
        busCounts={new Map([...(live.data ?? [])].map(([id, body]) => [id, body.buses.length]))}
        stop={stop}
        open={drawerOpen}
        theme={theme}
        onThemeChange={setTheme}
        onSelectRoute={selectRoute}
        onClearRoute={clearRoute}
        onSelectDirection={selectDirection}
        onSelectStop={selectStop}
        onRecenter={() => {
          setRecenterRequest((n) => (n ?? 0) + 1)
          setDrawerOpen(false)
        }}
      />
      <BusMapView
        mapData={mapData}
        markers={markers}
        routeId={route?.id ?? null}
        stop={stop}
        stopPopup={route && stop && <BusStopPopup stop={stop} route={route} live={live.data?.get(direction) ?? null} />}
        selectedBusId={selectedBusId}
        onBusClick={(id) => setSelectedBusId((prev) => (prev === id ? null : id))}
        onStopClick={(id) => {
          if (id === null) setSelectedBusId(null)
          selectStop(id, 'map')
        }}
        trackedBusId={trackedBusId}
        isFollowing={isFollowingBus}
        onToggleTrack={handleToggleTrackBus}
        onBusRemoved={handleBusRemoved}
        onUserMapInteraction={() => setIsFollowingBus(false)}
        onResumeTracking={() => setIsFollowingBus(true)}
        theme={theme}
        recenterRequest={recenterRequest}
      />
    </div>
  )
}
