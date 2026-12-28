import { describe, expect, it } from 'vitest'
import type { BusArrival, BusArrivalState, BusLive } from '../api-types'
import type { BusVariation } from './busVariations'
import { arrivalsAt, describeArrival, serviceChanges } from './busArrival'
import { formatTime } from './formatTime'

const NOW = '2026-01-05T01:00:00Z'

function arrival(over: Partial<BusArrival> = {}): BusArrival {
  return {
    trip_id: 't1', service_date: '20260105', destination: 'Town', pattern_id: 'p1', stop_index: 0, last_stop: false,
    state: 'live', estimated: false, scheduled_at: '2026-01-05T01:10:00Z', earliest: null, latest: null, ...over,
  }
}

describe('describeArrival', () => {
  it.each<BusArrivalState>(['live', 'predicted', 'scheduled', 'not_tracked', 'cancelled', 'skipped'])(
    'shows the timetable time as the main time when %s', (state) => {
      const text = describeArrival(
        arrival({ state, earliest: '2026-01-05T01:20:00Z', latest: '2026-01-05T01:26:00Z' }), NOW,
      )
      expect(text.time).toBe(formatTime('2026-01-05T01:10:00Z'))
    },
  )

  it('gives an estimate only when there is a range', () => {
    const ranged = describeArrival(arrival({ earliest: '2026-01-05T01:09:00Z', latest: '2026-01-05T01:15:00Z' }), NOW)
    expect(ranged.estimate).toMatch(/^Likely \d+:09 – \d+:15/)
    expect(describeArrival(arrival(), NOW)).toMatchObject({ badge: 'Live', estimate: null, note: 'Estimate when closer' })
  })

  it('says the time is uncertain once the timetable time has passed with no range', () => {
    const text = describeArrival(arrival({ scheduled_at: '2026-01-05T00:50:00Z' }), NOW)
    expect(text).toMatchObject({ badge: 'Live', estimate: null, note: 'Time uncertain' })
  })

  it('does not call an untracked bus cancelled', () => {
    expect(describeArrival(arrival({ state: 'not_tracked' }), NOW)).toMatchObject({ badge: 'No live data', note: 'May still be running' })
  })
})

it('serviceChanges counts a cancelled trip once and names skipped stops', () => {
  const live = { stops: [
    { stop_id: 'a', arrivals: [arrival({ state: 'cancelled' }), arrival({ trip_id: 't2', state: 'skipped' })] },
    { stop_id: 'b', arrivals: [arrival({ state: 'cancelled' }), arrival({ trip_id: 't2' })] },
  ] } as BusLive
  expect(serviceChanges(live)).toEqual({ cancelledTrips: 1, skippedStopIds: ['a'] })
})

describe('arrivalsAt', () => {
  it('keeps the two visits of a loop apart', () => {
    const pattern = { patternIds: new Set(['p1']), stopIds: ['a', 'b', 'a'] } as unknown as BusVariation
    const live = {
      stops: [{ stop_id: 'a', arrivals: [
        arrival({ trip_id: 'start' }), arrival({ trip_id: 'end', stop_index: 2 }),
        arrival({ trip_id: 'other', pattern_id: 'p2', stop_index: 5 }),
      ] }],
    } as BusLive
    expect(arrivalsAt(live, pattern, 0).map((a) => a.trip_id)).toEqual(['start', 'other'])
    expect(arrivalsAt(live, pattern, 2).map((a) => a.trip_id)).toEqual(['end', 'other'])
    expect(arrivalsAt(live, pattern, 1)).toEqual([])
  })
})
