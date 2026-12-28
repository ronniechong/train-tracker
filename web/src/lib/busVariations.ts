import type { BusPattern, BusRouteDetail } from '../api-types'
import { stopNameParts } from './busNames'

/** Patterns with the same stops, which may be drawn along different roads. */
export interface BusVariation {
  /** The commonest pattern's id. */
  id: string
  patternIds: ReadonlySet<string>
  stopIds: string[]
  tripsToday: number
  label: string
}

function andMore(names: string[]): string {
  const rest = names.length - 1
  return rest > 0 ? `${names[0]} and ${rest} more` : names[0]
}

/** What sets each list of stops apart. "To B" starts where the commonest trip
 * does, and "From A" ends where it does. Stops skipped or added are named only
 * when the first and last stops match a commoner list. */
function labels(lists: string[][], nameOf: (stop: string) => string): string[] {
  const commonest = new Map<string, string[]>()
  return lists.map((stops) => {
    const [start, end] = [stops[0], stops[stops.length - 1]]
    let between = `${nameOf(start)} to ${nameOf(end)}`
    if (start === lists[0][0]) between = `To ${nameOf(end)}`
    else if (end === lists[0].at(-1)) between = `From ${nameOf(start)}`
    const usual = commonest.get(`${start}|${end}`)
    if (!usual) {
      commonest.set(`${start}|${end}`, stops)
      return between
    }
    const extra = stops.filter((s) => !usual.includes(s))
    const skipped = usual.filter((s) => !stops.includes(s))
    if (extra.length > 0) return `${between}, also ${andMore(extra.map(nameOf))}`
    if (skipped.length > 0) return `${between}, skips ${andMore(skipped.map(nameOf))}`
    return `${between}, ${stops.length} stops`
  })
}

/** Commonest today first. Only those running today, unless none are. */
export function busVariations(detail: BusRouteDetail | null): BusVariation[] {
  if (!detail) return []
  const groups = new Map<string, BusPattern[]>()
  for (const pattern of detail.patterns) {
    const key = pattern.stop_ids.join('|')
    groups.set(key, [...(groups.get(key) ?? []), pattern])
  }
  const all = [...groups.values()].map((patterns) => ({
    id: patterns[0].id,
    patternIds: new Set(patterns.map((p) => p.id)),
    stopIds: patterns[0].stop_ids,
    tripsToday: patterns.reduce((sum, p) => sum + p.trips_today, 0),
  }))
  const running = all.filter((v) => v.tripsToday > 0)
  const shown = (running.length > 0 ? running : all).sort((a, b) => b.tripsToday - a.tripsToday)

  const names = new Map(detail.stops.map((s) => [s.stop_id, s.name.trim()]))
  const full = shown.map((v) => v.stopIds.map((id) => names.get(id) ?? id))
  const short = labels(full, (name) => stopNameParts(name).main.replace('Shopping Centre', 'SC'))
  const long = labels(full, (name) => name)
  return shown.map((v, i) => ({ ...v, label: short.filter((l) => l === short[i]).length > 1 ? long[i] : short[i] }))
}
