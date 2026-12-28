import { useEffect, useRef, useState } from 'react'
import type * as maplibregl from 'maplibre-gl'
import { BUS_MAP_CONFIG } from '../../map/busMapConfig'
import type { BusMapData } from '../../map/busGeometry'
import { createMapController } from '../../map/mapController'
import { createStationPopupManager, type StationPopupManager } from '../../map/stationPopup'
import { createTrainMarkerManager, type TrainMarkerManager } from '../../map/trainMarkers'
import { createTrainPopupManager, type TrainPopupManager } from '../../map/trainPopup'
import { LoadingOverlay } from '../LoadingOverlay'
import type { BusStop, Train } from '../../api-types'
import type { Route, Station } from '../../geometry'
import type { Theme } from '../../hooks/useTheme'
import { cx } from '../../lib/cx'
import styles from './MapView.module.css'

const NONE_HIDDEN: ReadonlySet<string> = new Set()
const STOP_ZOOM = 14

interface BusMapViewProps {
  className?: string
  mapData: BusMapData
  markers: { trains: Map<string, Train>; routesById: Map<string, Route> }
  routeId: string | null
  stop: BusStop | null
  selectedBusId: string | null
  onBusClick: (id: string) => void
  onStopClick: (stopId: string | null) => void
  theme: Theme
  recenterRequest: number | null
}

function replaceAll<V>(target: Map<string, V>, source: Iterable<readonly [string, V]>): void {
  target.clear()
  for (const [key, value] of source) target.set(key, value)
}

/** One route at a time, both directions, using the train map's own markers and
 * popups. Those keep the lookup maps they are given, so the maps are refilled
 * rather than replaced. */
export function BusMapView({
  className, mapData, markers, routeId, stop, selectedBusId, onBusClick, onStopClick, theme, recenterRequest,
}: BusMapViewProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const markerManagerRef = useRef<TrainMarkerManager | null>(null)
  const busPopupRef = useRef<TrainPopupManager | null>(null)
  const stopPopupRef = useRef<StationPopupManager | null>(null)
  const controllerRef = useRef(createMapController(BUS_MAP_CONFIG))
  const routesByIdRef = useRef(new Map<string, Route>())
  const stopsByIdRef = useRef(new Map<string, Station>())
  const onBusClickRef = useRef(onBusClick)
  onBusClickRef.current = onBusClick
  const onStopClickRef = useRef(onStopClick)
  onStopClickRef.current = onStopClick
  const appliedThemeRef = useRef(theme)
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    const controller = controllerRef.current
    const map = controller.initMap(container, appliedThemeRef.current)
    mapRef.current = map

    map.on('load', () => {
      controller.resetInitialView(map)
      controller.addGeometryLayers(map, NONE_HIDDEN)
      controller.registerStationInteractions(map, (id) => onStopClickRef.current(id))
      markerManagerRef.current = createTrainMarkerManager(
        map, routesByIdRef.current, (id) => onBusClickRef.current(id), () => {},
      )
      busPopupRef.current = createTrainPopupManager(map, routesByIdRef.current)
      stopPopupRef.current = createStationPopupManager(map, stopsByIdRef.current, new Map(), new Map())
      setLoaded(true)
    })

    return () => {
      markerManagerRef.current?.destroy()
      busPopupRef.current?.destroy()
      stopPopupRef.current?.destroy()
      map.remove()
      mapRef.current = null
      setLoaded(false)
    }
  }, [])

  useEffect(() => {
    if (!loaded || !mapRef.current) return
    replaceAll(stopsByIdRef.current, mapData.geometry.stations.map((s) => [s.id, s] as const))
    controllerRef.current.setGeometry(mapRef.current, mapData.geometry, mapData.routesByStationId)
  }, [loaded, mapData])

  const hasGeometry = mapData.geometry.routes.length > 0
  useEffect(() => {
    if (!loaded || !mapRef.current || (routeId !== null && !hasGeometry)) return
    controllerRef.current.fitGeometry(mapRef.current)
  }, [loaded, routeId, hasGeometry, recenterRequest])

  useEffect(() => {
    if (!loaded || !mapRef.current) return
    stopPopupRef.current?.sync(stop?.stop_id ?? null, null)
    if (stop) {
      const map = mapRef.current
      map.easeTo({ center: [stop.lon, stop.lat], zoom: Math.max(map.getZoom(), STOP_ZOOM) })
    }
    // Only when a different stop is chosen, not on each day's refetch.
  }, [loaded, stop?.stop_id])

  useEffect(() => {
    if (!loaded) return
    replaceAll(routesByIdRef.current, markers.routesById)
    markerManagerRef.current?.sync(markers.trains, NONE_HIDDEN, false, null)
    const bus = selectedBusId ? (markers.trains.get(selectedBusId) ?? null) : null
    busPopupRef.current?.sync(selectedBusId, bus, false, undefined, undefined, undefined)
  }, [loaded, markers, selectedBusId])

  useEffect(() => {
    if (!loaded || !mapRef.current || appliedThemeRef.current === theme) return
    appliedThemeRef.current = theme
    const map = mapRef.current
    controllerRef.current.setMapStyle(map, theme, () => controllerRef.current.addGeometryLayers(map, NONE_HIDDEN))
  }, [loaded, theme])

  return (
    <main className={cx(styles.mapContainer, styles.busMap, className)}>
      <div ref={containerRef} className={styles.map} />
      <LoadingOverlay visible={!loaded} />
    </main>
  )
}
