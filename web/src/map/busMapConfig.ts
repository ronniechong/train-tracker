import type { Bounds } from '../geometry'
import type { MapDataConfig } from './mapController'

// Every route in the feed, with a small margin: Melbourne, Geelong, Ballarat,
// Bendigo and the Latrobe Valley. Panning stops here.
export const BUS_AREA: Bounds = { west: 143.6, east: 146.95, south: -38.7, north: -36.5 }

export const BUS_MAP_CONFIG: MapDataConfig = {
  // Filled in when a route is chosen.
  geometry: { stations: [], routes: [], bounds: BUS_AREA },
  routesByStationId: new Map(),
  center: [144.9631, -37.8136],
  initialZoom: 10,
  minZoom: 7,
  stationMinZoom: 12,
  sourceIdPrefix: 'bus',
}
