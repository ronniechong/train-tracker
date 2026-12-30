import type { BusLive, BusRoute, BusRouteDetail, Train } from '../api-types'
import { shortPlaceName } from '../lib/busNames'
import type { Bounds, Geometry, Route, Station } from '../geometry'

// Blue and orange stay apart for the common kinds of colour blindness.
const DIRECTION_COLORS = ['#E8730C', '#1F6FB2']

export function directionColor(direction: number): string {
  return DIRECTION_COLORS[direction] ?? DIRECTION_COLORS[0]
}

export interface BusMapData {
  geometry: Geometry
  routesByStationId: Map<string, Set<string>>
}

function boundsOf(points: [number, number][], fallback: Bounds): Bounds {
  if (points.length === 0) return fallback
  const lons = points.map((p) => p[0])
  const lats = points.map((p) => p[1])
  return { west: Math.min(...lons), east: Math.max(...lons), south: Math.min(...lats), north: Math.max(...lats) }
}

/** The chosen direction is drawn last, so it stays on top where both share a road. */
export function busMapData(details: Map<number, BusRouteDetail> | null, direction: number, area: Bounds): BusMapData {
  const stations = new Map<string, Station>()
  const routes: Route[] = []
  const routesByStationId = new Map<string, Set<string>>()
  const ordered = [...(details ?? [])].sort(([a], [b]) => Number(a === direction) - Number(b === direction))
  for (const [id, detail] of ordered) {
    for (const pattern of detail.patterns) {
      routes.push({
        id: `${id}:${pattern.id}`, name: detail.route.number || detail.route.name,
        color: directionColor(id), stationIds: pattern.stop_ids, shape: pattern.line,
      })
    }
    if (id !== direction) continue
    for (const stop of detail.stops) {
      stations.set(stop.stop_id, { id: stop.stop_id, name: stop.name, lat: stop.lat, lon: stop.lon })
      routesByStationId.set(stop.stop_id, new Set())
    }
  }
  return {
    geometry: { stations: [...stations.values()], routes, bounds: boundsOf(routes.flatMap((r) => r.shape), area) },
    routesByStationId,
  }
}

/** Buses in the shape the shared map markers draw. */
export function busMarkers(
  route: BusRoute | null, live: Map<number, BusLive> | null, details: Map<number, BusRouteDetail> | null,
): { trains: Map<string, Train>; routesById: Map<string, Route> } {
  const trains = new Map<string, Train>()
  const routesById = new Map<string, Route>()
  if (!route || !live) return { trains, routesById }
  for (const [direction, { buses }] of live) {
    const detail = details?.get(direction)
    const stopNames = new Map(detail?.stops.map((s) => [s.stop_id, s.name]))
    for (const bus of buses) {
      const routeId = `${direction}:${bus.destination}`
      routesById.set(routeId, {
        id: routeId, name: `${route.number || route.name} to ${shortPlaceName(bus.destination)}`,
        color: directionColor(direction), stationIds: [], shape: [],
      })
      const stops = detail?.patterns.find((p) => p.id === bus.pattern_id)?.stop_ids
      const nextStop = bus.next_stop_index === null ? undefined : stops?.[bus.next_stop_index]
      const id = `${bus.service_date}:${bus.trip_id}`
      trains.set(id, {
        trip_id: id,
        route_id: routeId,
        status: 'live',
        latitude: bus.lat,
        longitude: bus.lon,
        bearing: bus.heading ?? (bus.off_route ? bus.bearing : null),
        position_updated_at: bus.reported_at,
        schedule_updated_at: null,
        last_seen_at: bus.reported_at,
        start_time: null,
        trip_headsign: bus.destination,
        direction_id: direction,
        next_stop_id: nextStop ?? null,
        next_stop_name: (nextStop && stopNames.get(nextStop)) || null,
        next_stop_delay_seconds: null,
        progress_stop_sequence: null,
        progress_total_stops: null,
        skipped_stop_count: null,
      })
    }
  }
  return { trains, routesById }
}
