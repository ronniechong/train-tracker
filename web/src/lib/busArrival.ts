import type { BusArrival, BusLive, BusPattern } from '../api-types'
import { formatTime } from './formatTime'

export interface ArrivalText {
  /** Always the published timetable time, whatever else is known. */
  time: string
  /** Our estimate, kept apart from the published time. */
  estimate: string | null
  note: string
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
      return { time, estimate: null, note: 'PTV says cancelled' }
    case 'not_tracked':
      return { time, estimate: null, note: 'No live data, may still be running' }
    case 'scheduled':
      return { time, estimate: null, note: 'Timetable only' }
  }
  const tracking = arrival.state === 'live' ? 'Tracking this bus' : 'Bus not visible yet'
  if (arrival.earliest && arrival.latest) {
    const estimate = `Likely ${formatRange(arrival.earliest, arrival.latest)}`
    return { time, estimate, note: arrival.estimated ? `${tracking}, estimated from nearby stops` : tracking }
  }
  // Long delays in the feed are mostly wrong, so no figure is given.
  if (Date.parse(arrival.scheduled_at) < Date.parse(now)) return { time, estimate: null, note: `${tracking}, time uncertain` }
  return { time, estimate: null, note: `${tracking}, estimate when closer` }
}

/** Arrivals at one row of the stop list. A loop can visit a stop twice, and
 * each visit has its own row. */
export function arrivalsAt(live: BusLive | undefined, pattern: BusPattern, index: number): BusArrival[] {
  const stop = live?.stops.find((s) => s.stop_id === pattern.stop_ids[index])
  return (stop?.arrivals ?? []).filter((a) => a.pattern_id !== pattern.id || a.stop_index === index)
}
