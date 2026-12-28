import type { BusRoute } from '../api-types'

const MAX_RESULTS = 8

export function routeLabel(route: BusRoute): string {
  return route.number || route.name
}

/** Matches the number, or every word against the name and destinations, which
 * carry the town. Closest number matches come first: "1" is in many numbers. */
export function searchBusRoutes(routes: BusRoute[], query: string): BusRoute[] {
  const needle = query.trim().toLowerCase()
  if (!needle) return []
  const words = needle.split(/\s+/)
  const ranked: { route: BusRoute; rank: number }[] = []
  for (const route of routes) {
    const number = route.number.toLowerCase()
    const text = [number, route.name, ...route.directions.flatMap((d) => d.destinations)].join(' ').toLowerCase()
    if (number === needle) ranked.push({ route, rank: 0 })
    else if (number.startsWith(needle)) ranked.push({ route, rank: 1 })
    else if (words.every((word) => text.includes(word))) ranked.push({ route, rank: 2 })
  }
  return ranked
    .sort((a, b) => a.rank - b.rank)
    .slice(0, MAX_RESULTS)
    .map(({ route }) => route)
}
