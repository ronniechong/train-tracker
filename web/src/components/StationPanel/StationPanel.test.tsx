import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { StationPanel } from './StationPanel'

vi.mock('../../geometry', () => ({
  stationsById: new Map([
    ['s1', { id: 's1', name: 'Flinders Street', lat: -37.8183, lon: 144.967 }],
  ]),
  routesById: new Map([
    ['r1', { id: 'r1', name: 'Belgrave', color: '#0072CE' }],
  ]),
}))

vi.mock('../../map/trainMarkers', () => ({
  lineNameForTrain: () => 'Belgrave',
  markerColor: () => '#0072CE',
  STATUS_LABEL: { live: 'Live', coasting: 'Coasting', ghost: 'Ghost' },
}))

vi.mock('../../lib/relativeTime', () => ({
  relativeTime: () => '2 min ago',
}))

vi.mock('../../lib/formatTime', () => ({
  formatTime: () => '10:30 AM',
}))

vi.mock('../../lib/geo', () => ({
  haversineM: () => 500,
}))

// Use real Section component since it's simple
vi.mock('../Section/Section', () => ({
  Section: ({ children, title, ...props }: { children: React.ReactNode; title?: string; [key: string]: unknown }) => (
    <section {...props}>
      {title && <p>{title}</p>}
      {children}
    </section>
  ),
  Placeholder: ({ children }: { children: React.ReactNode }) => <p>{children}</p>,
}))

describe('StationPanel', () => {
  it('renders station name', () => {
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={{ data: null, loading: false, error: false }}
        onClear={() => {}}
      />
    )
    expect(screen.getByText('Flinders Street')).toBeInTheDocument()
  })

  it('renders close button', () => {
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={{ data: null, loading: false, error: false }}
        onClear={() => {}}
      />
    )
    expect(screen.getByRole('button', { name: /clear selected station/i })).toBeInTheDocument()
  })

  it('calls onClear when close button clicked', async () => {
    const { userEvent } = await import('@testing-library/user-event')
    const user = userEvent.setup()
    const onClear = vi.fn()
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={{ data: null, loading: false, error: false }}
        onClear={onClear}
      />
    )
    // Click the close button - use the × text content
    const closeButton = screen.getByText('×')
    await user.click(closeButton)
    expect(onClear).toHaveBeenCalledTimes(1)
  })

  it('renders nearby trains', () => {
    const trains = new Map([
      ['t1', {
        trip_id: 't1',
        route_id: 'r1',
        status: 'live' as const,
        latitude: -37.818,
        longitude: 144.967,
        bearing: 90,
        position_updated_at: new Date().toISOString(),
        schedule_updated_at: null,
        last_seen_at: new Date().toISOString(),
        start_time: null,
        trip_headsign: null,
        direction_id: null,
        next_stop_id: null,
        next_stop_name: null,
        next_stop_delay_seconds: null,
        progress_stop_sequence: null,
        progress_total_stops: null,
        skipped_stop_count: null,
      }],
    ])
    render(
      <StationPanel
        stationId="s1"
        trains={trains}
        hideGhosts={false}
        schedule={{ data: null, loading: false, error: false }}
        onClear={() => {}}
      />
    )
    expect(screen.getByText(/Belgrave/)).toBeInTheDocument()
  })

  it('renders schedule departures', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [
          {
            trip_id: 't1',
            route_id: 'r1',
            direction_id: 0,
            headsign: 'Belgrave',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: null,
            headway_sample_size: 0,
            seconds_since_last_arrival: null,
            gap_detected: false,
          },
        ],
        lines_no_service_today: [],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.getByText('Belgrave')).toBeInTheDocument()
  })

  it('shows lines with no service today', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [],
        lines_no_service_today: [{ route_id: 'r1', short_name: 'BEG', long_name: 'Belgrave' }],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.getByText(/No service today on Belgrave/)).toBeInTheDocument()
  })

  it('shows a headway caption when average headway data is present', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [
          {
            trip_id: 't1',
            route_id: 'r1',
            direction_id: 0,
            headsign: 'Belgrave',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: 480,
            headway_sample_size: 4,
            seconds_since_last_arrival: 120,
            gap_detected: false,
          },
        ],
        lines_no_service_today: [],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.getByText('~8 min apart')).toBeInTheDocument()
  })

  it('falls through to a later departure in the group for the headway caption, labelling its line', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [
          {
            trip_id: 't1',
            route_id: 'r1',
            direction_id: 0,
            headsign: 'Belgrave',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: null,
            headway_sample_size: 1,
            seconds_since_last_arrival: 30,
            gap_detected: false,
          },
          {
            trip_id: 't2',
            route_id: 'r2',
            direction_id: 0,
            headsign: 'Glen Waverley',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: 720,
            headway_sample_size: 3,
            seconds_since_last_arrival: 60,
            gap_detected: false,
          },
        ],
        lines_no_service_today: [],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.getByText('Glen Waverley: ~12 min apart')).toBeInTheDocument()
  })

  it('renders no headway caption when sample size is insufficient', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [
          {
            trip_id: 't1',
            route_id: 'r1',
            direction_id: 0,
            headsign: 'Belgrave',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: null,
            headway_sample_size: 1,
            seconds_since_last_arrival: 30,
            gap_detected: false,
          },
        ],
        lines_no_service_today: [],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.queryByText(/apart/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Gap/)).not.toBeInTheDocument()
  })

  it('shows a gap warning when gap_detected is true', () => {
    const schedule = {
      data: {
        station_id: 's1',
        generated_at: new Date().toISOString(),
        wheelchair_boarding: null,
        departures: [
          {
            trip_id: 't1',
            route_id: 'r1',
            direction_id: 0,
            headsign: 'Belgrave',
            scheduled_time: new Date().toISOString(),
            predicted_time: null,
            delay_seconds: null,
            is_live: false,
            is_cancelled: false,
            is_added: false,
            platform_code: null,
            average_headway_seconds: 480,
            headway_sample_size: 4,
            seconds_since_last_arrival: 1200,
            gap_detected: true,
          },
        ],
        lines_no_service_today: [],
      },
      loading: false,
      error: false,
    }
    render(
      <StationPanel
        stationId="s1"
        trains={new Map()}
        hideGhosts={false}
        schedule={schedule}
        onClear={() => {}}
      />
    )
    expect(screen.getByText('Gap — last seen 20 min ago (usually ~8 min)')).toBeInTheDocument()
  })

  it('labels replacement buses, and only reports real lines as having no service', () => {
    const line = (route_id: string, long_name: string) => ({ route_id, short_name: '', long_name })
    const schedule = {
      data: {
        station_id: 's1', generated_at: new Date().toISOString(), wheelchair_boarding: null,
        departures: [{
          trip_id: 't1', route_id: 'aus:vic:vic-02-GWY-R:', direction_id: 1, headsign: 'Parliament',
          scheduled_time: new Date().toISOString(), predicted_time: null, delay_seconds: null,
          is_live: false, is_cancelled: false, is_added: false, platform_code: 'Replacement bus',
          average_headway_seconds: null, headway_sample_size: 0, seconds_since_last_arrival: null, gap_detected: false,
        }],
        lines_no_service_today: [line('aus:vic:vic-02-LIL-R:', 'Lilydale Line'), line('aus:vic:vic-02-RCE:', 'Racecourse Line')],
      },
      loading: false, error: false,
    }
    render(<StationPanel stationId="s1" trains={new Map()} hideGhosts={false} schedule={schedule} onClear={() => {}} />)
    expect(screen.getByText('Replacement bus')).toBeInTheDocument()
    expect(screen.queryByText(/Plat/)).not.toBeInTheDocument()
    expect(screen.getByText('No service today on Racecourse Line.')).toBeInTheDocument()
  })
})
