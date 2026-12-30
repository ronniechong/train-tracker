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
  // Bus tracking mirrors the train map's: trackedBusId marks the followed
  // trip (ring/glow via the marker manager), isFollowing gates the camera
  // follow, manual pan/zoom pauses following until the resume CTA.
  trackedBusId: string | null
  isFollowing: boolean
  onToggleTrack: (id: string) => void
  onBusRemoved: (id: string) => void
  onUserMapInteraction: () => void
  onResumeTracking: () => void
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
  className, mapData, markers, routeId, stop, stopPopup, selectedBusId, onBusClick, onStopClick,
  trackedBusId, isFollowing, onToggleTrack, onBusRemoved, onUserMapInteraction, onResumeTracking,
  theme, recenterRequest,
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
  const onBusRemovedRef = useRef(onBusRemoved)
  onBusRemovedRef.current = onBusRemoved
  const onUserMapInteractionRef = useRef(onUserMapInteraction)
  onUserMapInteractionRef.current = onUserMapInteraction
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
        map, routesByIdRef.current, (id) => onBusClickRef.current(id), (id) => onBusRemovedRef.current(id),
      )
      busPopupRef.current = createTrainPopupManager(map, routesByIdRef.current, 'bus')
      stopPopupRef.current = new maplibregl.Popup({
        className: 'station-popup', closeButton: false, closeOnClick: false, focusAfterOpen: false,
        maxWidth: 'none', offset: 10,
      }).setDOMContent(stopPopupElement)
      // Same deliberate choice as the train map: programmatic zooms
      // (stop fly, geometry fit) also pause following.
      map.on('dragstart', () => onUserMapInteractionRef.current())
      map.on('zoomstart', () => onUserMapInteractionRef.current())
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
    markerManagerRef.current?.sync(markers.trains, NONE_HIDDEN, false, trackedBusId)
    const bus = selectedBusId ? (markers.trains.get(selectedBusId) ?? null) : null
    busPopupRef.current?.sync(
      selectedBusId, bus, selectedBusId === trackedBusId,
      () => {
        if (selectedBusId) onToggleTrack(selectedBusId)
      },
      undefined, undefined,
    )
  }, [loaded, markers, selectedBusId, trackedBusId, onToggleTrack])

  // Sat-nav-style camera follow, same as the train map: pan-only easeTo on
  // every position update while isFollowing holds.
  useEffect(() => {
    if (!loaded || !mapRef.current || !trackedBusId || !isFollowing) return
    const bus = markers.trains.get(trackedBusId)
    if (!bus || bus.latitude === null || bus.longitude === null) return
    mapRef.current.easeTo({ center: [bus.longitude, bus.latitude], duration: 400 })
  }, [loaded, trackedBusId, isFollowing, markers])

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
      {trackedBusId && !isFollowing && (
        <button type="button" className={styles.resumeTrackingButton} onClick={onResumeTracking}>
          Recenter &amp; resume tracking
        </button>
      )}
      {createPortal(stopPopup, stopPopupElement)}
    </main>
  )
}
