import type { BusArrival, BusLive } from '../api-types'
import type { BusVariation } from './busVariations'
import { formatTime } from './formatTime'

export interface ArrivalText {
  /** Always the published timetable time, whatever else is known. */
  time: string
  badge: string
  /** Our estimate, kept apart from the published time. */
  estimate: string | null
  note: string | null
}

/** "12:23 – 12:29 PM": the first AM/PM is dropped when both match. */
function formatRange(earliest: string, latest: string): string {
  const [from, to] = [formatTime(earliest), formatTime(latest)]
  const suffix = /\s\S+$/.exec(to)?.[0]
  return `${suffix && from.endsWith(suffix) ? from.slice(0, -suffix.length) : from} – ${to}`
}

export function describeArrival(arrival: BusArrival, now: string): ArrivalText {
  const time = formatTime(arrival.scheduled_at)
  switch (arrival.state) {
    case 'cancelled':
      return { time, badge: 'Cancelled', estimate: null, note: null }
    case 'skipped':
      return { time, badge: 'Not stopping', estimate: null, note: 'PTV says this bus skips this stop' }
    case 'not_tracked':
      return { time, badge: 'No live data', estimate: null, note: 'May still be running' }
    case 'scheduled':
      return { time, badge: 'Scheduled', estimate: null, note: null }
  }
  const badge = arrival.state === 'live' ? 'Live' : 'Predicted'
  if (arrival.earliest && arrival.latest) {
    const estimate = `Likely ${formatRange(arrival.earliest, arrival.latest)}`
    return { time, badge, estimate, note: arrival.estimated ? 'from nearby stops' : null }
  }
  // Long delays in the feed are mostly wrong, so no figure is given.
  const passed = Date.parse(arrival.scheduled_at) < Date.parse(now)
  return { time, badge, estimate: null, note: passed ? 'Time uncertain' : 'Estimate when closer' }
}

export function isStopping(arrival: BusArrival): boolean {
  return arrival.state !== 'cancelled' && arrival.state !== 'skipped'
}

/** Cancelled trips and skipped stops on the direction shown. */
export function serviceChanges(live: BusLive): { cancelledTrips: number; skippedStopIds: string[] } {
  const cancelled = new Set<string>()
  const skippedStopIds: string[] = []
  for (const { stop_id, arrivals } of live.stops) {
    for (const a of arrivals) if (a.state === 'cancelled') cancelled.add(`${a.service_date}:${a.trip_id}`)
    if (arrivals.some((a) => a.state === 'skipped')) skippedStopIds.push(stop_id)
  }
  return { cancelledTrips: cancelled.size, skippedStopIds }
}

/** Arrivals at one row of the stop list. A loop can visit a stop twice, and
 * each visit has its own row. */
export function arrivalsAt(live: BusLive | undefined, variation: BusVariation, index: number): BusArrival[] {
  const stop = live?.stops.find((s) => s.stop_id === variation.stopIds[index])
  return (stop?.arrivals ?? []).filter((a) => !variation.patternIds.has(a.pattern_id) || a.stop_index === index)
}
