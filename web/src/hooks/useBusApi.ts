import { useEffect, useState } from 'react'
import { API_BASE_URL } from '../config'
import type { BusLive, BusRoute, BusRouteDetail, BusRoutesResponse } from '../api-types'

const REFRESH_INTERVAL_MS = 30_000

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/bus${path}`)
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

/** Keyed by direction id. Every direction of the route, or an error. */
function getDirections<T>(route: BusRoute, suffix: string): Promise<Map<number, T>> {
  return Promise.all(
    route.directions.map(async ({ id }) => {
      const body = await getJson<T>(`/routes/${encodeURIComponent(route.id)}/${id}${suffix}`)
      return [id, body] as const
    }),
  ).then((entries) => new Map(entries))
}

export interface Loaded<T> {
  data: T | null
  error: boolean
}

export function useBusRoutes(enabled: boolean): Loaded<BusRoute[]> {
  const [state, setState] = useState<Loaded<BusRoute[]>>({ data: null, error: false })
  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    getJson<BusRoutesResponse>('/routes').then(
      (body) => !cancelled && setState({ data: body.routes, error: false }),
      () => !cancelled && setState({ data: null, error: true }),
    )
    return () => {
      cancelled = true
    }
  }, [enabled])
  return state
}

interface ForRoute<T> extends Loaded<Map<number, T>> {
  routeId: string | null
}

/** Stops and lines. Reloads when the local date changes: the patterns shown
 * are today's. */
export function useBusRouteDetails(route: BusRoute | null): Loaded<Map<number, BusRouteDetail>> {
  const [state, setState] = useState<ForRoute<BusRouteDetail>>({ routeId: null, data: null, error: false })
  const today = new Date().toDateString()
  useEffect(() => {
    if (!route) return
    let cancelled = false
    getDirections<BusRouteDetail>(route, '').then(
      (data) => !cancelled && setState({ routeId: route.id, data, error: false }),
      () => !cancelled && setState({ routeId: route.id, data: null, error: true }),
    )
    return () => {
      cancelled = true
    }
  }, [route, today])
  return state.routeId === route?.id ? state : { data: null, error: false }
}

/** Buses and arrivals, refreshed while the page is visible. A failed refresh
 * keeps the last data and sets `error`. */
export function useBusLive(route: BusRoute | null): Loaded<Map<number, BusLive>> {
  const [state, setState] = useState<ForRoute<BusLive>>({ routeId: null, data: null, error: false })
  useEffect(() => {
    if (!route) return
    let cancelled = false

    function load(): void {
      if (document.hidden) return
      getDirections<BusLive>(route!, '/live').then(
        (data) => !cancelled && setState({ routeId: route!.id, data, error: false }),
        () =>
          !cancelled &&
          setState((prev) => ({ routeId: route!.id, data: prev.routeId === route!.id ? prev.data : null, error: true })),
      )
    }

    load()
    const interval = setInterval(load, REFRESH_INTERVAL_MS)
    document.addEventListener('visibilitychange', load)
    return () => {
      cancelled = true
      clearInterval(interval)
      document.removeEventListener('visibilitychange', load)
    }
  }, [route])
  return state.routeId === route?.id ? state : { data: null, error: false }
}
