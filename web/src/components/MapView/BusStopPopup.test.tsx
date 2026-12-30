import { expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import type { BusArrival, BusLive, BusRoute, BusStop } from '../../api-types'
import { BusStopPopup } from './BusStopPopup'

const ROUTE: BusRoute = { id: '7', number: '7', name: 'A - B', directions: [], last_seen_at: null }
const STOP: BusStop = {
  stop_id: 's', name: 'High St/Low Rd', lat: 0, lon: 0, bay: 'Bay 3', url: null, near_station: 'Town',
  routes: Array.from({ length: 11 }, (_, i) => ({ id: String(i + 1), number: String(i + 1) })), place_route_count: 11,
}

function arrival(trip: string, destination: string): BusArrival {
  return {
    trip_id: trip, service_date: '20260105', destination, pattern_id: 'p', stop_index: 0, last_stop: false,
    state: 'scheduled', estimated: false, scheduled_at: '2026-01-05T01:10:00Z', earliest: null, latest: null,
  }
}

function show(arrivals: BusArrival[], live?: Map<number, BusLive>) {
  const body = live ?? new Map([[0, { generated_at: '2026-01-05T01:00:00Z', stops: [{ stop_id: 's', arrivals }] } as unknown as BusLive]])
  render(<BusStopPopup stop={STOP} route={ROUTE} live={body} direction={0} />)
}

it('says when a bus skips the stop', () => {
  show([{ ...arrival('a', 'Mall'), state: 'skipped' }, arrival('b', 'Mall')])
  expect(screen.getByText('Not stopping')).toBeInTheDocument()
  expect(screen.getByText('PTV says this bus skips this stop')).toBeInTheDocument()
})

it('names a shared destination once, and lists the other routes', () => {
  show([arrival('a', 'Mall'), arrival('b', 'Mall')])
  expect(screen.getByRole('heading')).toHaveTextContent('7 to Mall')
  expect(screen.getAllByText(/Mall/)).toHaveLength(1)
  expect(screen.getAllByRole('listitem')).toHaveLength(2)
  expect(screen.getByText('Also here: 1, 2, 3, 4, 5, 6, 8, 9 and 2 more')).toBeInTheDocument()
  expect(screen.getByText('Near Town station')).toBeInTheDocument()
})

it('names each destination when they differ', () => {
  show([arrival('a', 'Mall'), arrival('b', 'Depot')])
  expect(screen.getByText('Mall')).toBeInTheDocument()
  expect(screen.getByText('Depot')).toBeInTheDocument()
})

it('says when nothing is due', () => {
  show([])
  expect(screen.getByText('No buses in the next 90 minutes.')).toBeInTheDocument()
})

it('groups arrivals under each direction heading', () => {
  const body = new Map([
    [0, { generated_at: '2026-01-05T01:00:00Z', stops: [{ stop_id: 's', arrivals: [arrival('a', 'Mall')] }] } as unknown as BusLive],
    [1, { generated_at: '2026-01-05T01:00:00Z', stops: [{ stop_id: 's', arrivals: [arrival('b', 'Depot')] }] } as unknown as BusLive],
  ])
  show([], body)
  expect(screen.getByText('7 to Mall')).toBeInTheDocument()
  expect(screen.getByText('7 to Depot')).toBeInTheDocument()
  expect(screen.queryByText('No buses in the next 90 minutes.')).not.toBeInTheDocument()
})
