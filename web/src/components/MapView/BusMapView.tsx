import { useEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import * as maplibregl from 'maplibre-gl'
import { BUS_MAP_CONFIG } from '../../map/busMapConfig'
import type { BusMapData } from '../../map/busGeometry'
import { createMapController } from '../../map/mapController'
import '../../map/stationPopup.css'
import '../../map/popupTip.css'
import { createTrainMarkerManager, type TrainMarkerManager } from '../../map/trainMarkers'
import { createTrainPopupManager, type TrainPopupManager } from '../../map/trainPopup'
import { LoadingOverlay } from '../LoadingOverlay'
import type { BusStop, Train } from '../../api-types'
import type { Route } from '../../geometry'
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
  stopPopup: ReactNode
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
  className, mapData, markers, routeId, stop, stopPopup, selectedBusId, onBusClick, onStopClick, theme, recenterRequest,
}: BusMapViewProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<maplibregl.Map | null>(null)
  const markerManagerRef = useRef<TrainMarkerManager | null>(null)
  const busPopupRef = useRef<TrainPopupManager | null>(null)
  const stopPopupRef = useRef<maplibregl.Popup | null>(null)
  // React fills this element; MapLibre places it.
  const [stopPopupElement] = useState(() => document.createElement('div'))
  const controllerRef = useRef(createMapController(BUS_MAP_CONFIG))
  const routesByIdRef = useRef(new Map<string, Route>())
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
      stopPopupRef.current = new maplibregl.Popup({
        className: 'station-popup', closeButton: false, closeOnClick: false, focusAfterOpen: false,
        maxWidth: 'none', offset: 10,
      }).setDOMContent(stopPopupElement)
      setLoaded(true)
    })

    return () => {
      markerManagerRef.current?.destroy()
      busPopupRef.current?.destroy()
      stopPopupRef.current?.remove()
      map.remove()
      mapRef.current = null
      setLoaded(false)
    }
  }, [])

  useEffect(() => {
    if (!loaded || !mapRef.current) return
    controllerRef.current.setGeometry(mapRef.current, mapData.geometry, mapData.routesByStationId)
  }, [loaded, mapData])

  const hasGeometry = mapData.geometry.routes.length > 0
  useEffect(() => {
    if (!loaded || !mapRef.current || (routeId !== null && !hasGeometry)) return
    controllerRef.current.fitGeometry(mapRef.current)
  }, [loaded, routeId, hasGeometry, recenterRequest])

  useEffect(() => {
    if (!loaded || !mapRef.current) return
    const map = mapRef.current
    if (!stop) {
      stopPopupRef.current?.remove()
    } else {
      stopPopupRef.current?.setLngLat([stop.lon, stop.lat]).addTo(map)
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
      {createPortal(stopPopup, stopPopupElement)}
    </main>
  )
}
