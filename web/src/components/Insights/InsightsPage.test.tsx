import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { InsightsPage } from './InsightsPage'
import { useInsights } from '../../hooks/useInsights'
import type { InsightsLineStat, InsightsResponse } from '../../api-types'

vi.mock('../../hooks/useInsights', () => ({ useInsights: vi.fn() }))
vi.mock('recharts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('recharts')>()),
  ResponsiveContainer: () => null,
}))

const DAY = '2026-08-01'

function renderWith(lines: InsightsLineStat[]) {
  const data: InsightsResponse = {
    range_name: 'today',
    days_covered: lines.length ? [DAY] : [],
    expected_days: 1,
    requested_dates: [DAY],
    line_stats: lines,
    hourly_stats: [],
    generated_at_by_date: {},
    daily_line_stats: lines.length ? { [DAY]: lines } : {},
    histogram_stats: { on_time_count: 0, late_5_10_count: 0, late_10_plus_count: 0, cancelled_count: 0, gap_count: 0 },
  }
  vi.mocked(useInsights).mockReturnValue({ data, loading: false, error: false })
  render(
    <MemoryRouter>
      <InsightsPage />
    </MemoryRouter>,
  )
  return screen.getByRole('region', { name: 'Network summary' })
}

function line(onTime: number, late: number, cancelled: number): InsightsLineStat {
  return { route_id: 'R1', on_time_count: onTime, late_count: late, cancelled_count: cancelled, gap_count: 0, replacement_bus_count: 0 }
}

describe('InsightsPage summary', () => {
  it('shows no data, not zeros, when no day is covered', () => {
    const summary = renderWith([])
    expect(summary.textContent?.match(/No data/g)).toHaveLength(4)
    expect(summary).not.toHaveTextContent('0.0%')
  })

  it('has no on-time rate when every recorded trip was cancelled', () => {
    const summary = renderWith([line(0, 0, 3)])
    expect(summary.textContent?.match(/No data/g)).toHaveLength(1)
    expect(summary).toHaveTextContent('Cancelled3')
  })

  it('still shows a genuine 0.0% when every trip ran late', () => {
    expect(renderWith([line(0, 5, 0)])).toHaveTextContent('0.0%')
  })
})
