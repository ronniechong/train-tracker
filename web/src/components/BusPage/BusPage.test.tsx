import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'

vi.mock('../../config', () => ({ API_BASE_URL: 'http://api', FLAGSMITH_ENV_ID: null }))
vi.mock('../MapView/BusMapView', () => ({ BusMapView: () => <main /> }))
vi.mock('../../lib/analytics', async (original) => ({ ...(await original<object>()), trackEvent: vi.fn() }))
const flags = { bus: true, vline: false, loading: false }
vi.mock('@flagsmith/flagsmith/react', () => ({
  useFlags: () => ({ 'bus-tracker': { enabled: flags.bus }, 'train-vline': { enabled: flags.vline } }),
  useFlagsmithLoading: () => ({ isLoading: flags.loading }),
}))

import { trackEvent } from '../../lib/analytics'
import { BusPage } from './BusPage'

const ROUTE = {
  id: 'G01', number: '1', name: 'North Shore - Geelong', last_seen_at: null,
  directions: [{ id: 0, destinations: ['Geelong'] }, { id: 1, destinations: ['North Shore'] }],
}
const STOP = { stop_id: 's1', name: 'High St', lat: -38, lon: 144, bay: null, url: 'https://ptv/s1', near_station: null, routes: [], place_route_count: 1 }
const DETAIL = { generated_at: '', route: ROUTE, direction: 0, stops: [STOP], patterns: [{ id: 'p', destinations: ['Geelong'], trips_today: 3, stop_ids: ['s1'], line: [] }] }
const LIVE = {
  generated_at: '2026-01-05T01:00:00Z', route_id: 'G01', direction: 0, timetable_version: '20260104T161000Z',
  positions: { updated_at: null, stale: false }, predictions: { updated_at: null, stale: true },
  range_basis: { measured_from: '2026-01-01', measured_to: '2026-01-02' }, buses: [], stops: [],
}

const fetchMock = vi.fn(async (url: string) => ({
  ok: true,
  json: async () => (url.endsWith('/routes') ? { routes: [ROUTE] } : url.endsWith('/live') ? LIVE : DETAIL),
}))

function Where() {
  const { pathname, search } = useLocation()
  return <output data-testid="url">{pathname + search}</output>
}

function open(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/" element={<p>Train page</p>} />
        <Route path="/bus/:routeId?/:direction?" element={<BusPage />} />
      </Routes>
      <Where />
    </MemoryRouter>,
  )
}

const url = () => screen.getByTestId('url').textContent
const busCalls = () => fetchMock.mock.calls.filter(([u]) => u.includes('/api/bus'))

beforeEach(() => {
  Object.assign(flags, { bus: true, vline: false, loading: false })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
  localStorage.clear()
  vi.clearAllMocks()
})
afterEach(() => vi.unstubAllGlobals())

describe('BusPage', () => {
  it('redirects and requests nothing when the flag is off', () => {
    flags.bus = false
    open('/bus/G01/0')
    expect(screen.getByText('Train page')).toBeInTheDocument()
    expect(busCalls()).toEqual([])
  })

  it('waits for the flags before deciding', () => {
    Object.assign(flags, { bus: false, loading: true })
    open('/bus/G01/0')
    expect(url()).toBe('/bus/G01/0')
    expect(busCalls()).toEqual([])
  })

  it('goes from a search to a stop, in the URL and in this browser', async () => {
    open('/bus')
    await screen.findByText(/Choose a route/)
    await vi.waitFor(() => expect(busCalls()).toHaveLength(1))
    await userEvent.type(screen.getByRole('combobox', { name: /search a route/ }), 'geelong{Enter}')
    expect(url()).toBe('/bus/G01/0')
    await userEvent.click(await screen.findByRole('button', { name: /High St/ }))
    expect(url()).toBe('/bus/G01/0?stop=s1')
    expect(await screen.findByRole('link', { name: /This stop on the PTV website/ })).toHaveAttribute('href', 'https://ptv/s1')
    expect(JSON.parse(localStorage.getItem('traintracker-bus')!)).toEqual({ routeId: 'G01', direction: 0, stopId: 's1' })
    expect(trackEvent).toHaveBeenCalledWith('select-bus-stop', 'via list')
  })

  it('lists every route as soon as the box is clicked, and closes on Escape', async () => {
    open('/bus')
    await userEvent.click(screen.getByRole('combobox', { name: /search a route/ }))
    expect(await screen.findByRole('option', { name: /1 · North Shore - Geelong/ })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('option')).not.toBeInTheDocument()
  })

  it('returns to the remembered stop, and forgets it when cleared', async () => {
    localStorage.setItem('traintracker-bus', JSON.stringify({ routeId: 'G01', direction: 1, stopId: 's1' }))
    open('/bus')
    await vi.waitFor(() => expect(url()).toBe('/bus/G01/1?stop=s1'))
    await userEvent.click(await screen.findByRole('button', { name: /Clear route/ }))
    expect(url()).toBe('/bus')
    expect(localStorage.getItem('traintracker-bus')).toBeNull()
  })

  it('says when predictions are stale and the route has never been tracked', async () => {
    open('/bus/G01/0')
    expect(await screen.findByText(/live predictions have stopped updating/)).toBeInTheDocument()
    expect(screen.getByText(/No bus on this route has reported its position/)).toBeInTheDocument()
  })

  it('shows only the tabs whose flags are on', async () => {
    open('/bus')
    expect((await screen.findAllByRole('tab')).map((t) => t.textContent)).toEqual(['Metro', 'Bus'])
  })
})
