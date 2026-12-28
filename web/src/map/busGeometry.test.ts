import { describe, expect, it } from 'vitest'
import type { BusLive, BusPosition, BusRoute, BusRouteDetail } from '../api-types'
import { busMapData, busMarkers, directionColor } from './busGeometry'
import { BUS_AREA } from './busMapConfig'

const ROUTE: BusRoute = {
  id: '1', number: '1', name: 'A - B', last_seen_at: null,
  directions: [{ id: 0, destinations: ['B'] }, { id: 1, destinations: ['A'] }],
}

function detail(direction: number): BusRouteDetail {
  return {
    generated_at: '', route: ROUTE, direction,
    stops: [{ stop_id: `s${direction}`, name: `Stop ${direction}`, lat: -37.8, lon: 145, bay: null, url: null, near_station: null, routes: [], place_route_count: 1 }],
    patterns: [{ id: 'p', destinations: ['B'], trips_today: 1, stop_ids: [`s${direction}`], line: [[145, -37.8], [145.1, -37.9]] }],
  }
}

function bus(over: Partial<BusPosition>): BusPosition {
  return {
    trip_id: 't', service_date: '20260105', destination: 'B', pattern_id: 'p', lat: -37.8, lon: 145, bearing: 200,
    heading: 90, reported_at: '2026-01-05T01:00:00Z', off_route: false, next_stop_index: 0, ...over,
  }
}

const DETAILS = new Map([[0, detail(0)], [1, detail(1)]])

describe('busMapData', () => {
  it('draws both directions, the chosen one last, with only its stops', () => {
    const { geometry } = busMapData(DETAILS, 0, BUS_AREA)
    expect(geometry.routes.map((r) => r.color)).toEqual([directionColor(1), directionColor(0)])
    expect(geometry.stations.map((s) => s.id)).toEqual(['s0'])
    expect(geometry.bounds).toEqual({ west: 145, east: 145.1, south: -37.9, north: -37.8 })
  })

  it('falls back to the whole area with no route', () => {
    expect(busMapData(null, 0, BUS_AREA).geometry).toEqual({ stations: [], routes: [], bounds: BUS_AREA })
  })
})

describe('busMarkers', () => {
  function bearingOf(over: Partial<BusPosition>): number | null | undefined {
    const live = new Map([[1, { buses: [bus(over)] } as BusLive]])
    return [...busMarkers(ROUTE, live, DETAILS).trains.values()][0].bearing
  }

  it('points along the route, trusting the feed only when off route', () => {
    expect(bearingOf({})).toBe(90)
    expect(bearingOf({ heading: 0 })).toBe(0)
    expect(bearingOf({ heading: null, off_route: true })).toBe(200)
    expect(bearingOf({ heading: null })).toBeNull()
  })

  it('names the destination and next stop', () => {
    const { trains, routesById } = busMarkers(ROUTE, new Map([[1, { buses: [bus({})] } as BusLive]]), DETAILS)
    const [train] = trains.values()
    expect(train.next_stop_name).toBe('Stop 1')
    expect(routesById.get(train.route_id!)).toMatchObject({ name: '1 to B', color: directionColor(1) })
  })
})
