import { describe, expect, it } from 'vitest'
import type { BusRouteDetail } from '../api-types'
import { busVariations } from './busVariations'

const NAMES: Record<string, string> = { a: 'Airport/X St', b: 'Bank', c: 'Church', d: 'Depot/Y St', e: 'Depot/Z St' }

function detail(...patterns: [stops: string, trips: number][]): BusRouteDetail {
  return {
    stops: Object.entries(NAMES).map(([stop_id, name]) => ({ stop_id, name })),
    patterns: patterns.map(([stops, trips_today], i) => ({ id: `p${i}`, stop_ids: [...stops], trips_today })),
  } as unknown as BusRouteDetail
}
const labelsOf = (...patterns: [string, number][]) => busVariations(detail(...patterns)).map((v) => v.label)

describe('busVariations', () => {
  it('merges patterns with the same stops, adding up their trips', () => {
    const [only, ...rest] = busVariations(detail(['abd', 3], ['abd', 2]))
    expect(rest).toEqual([])
    expect(only).toMatchObject({ id: 'p0', tripsToday: 5, patternIds: new Set(['p0', 'p1']) })
  })

  it('puts the commonest first after merging', () => {
    expect(busVariations(detail(['abd', 4], ['bd', 3], ['bd', 3])).map((v) => v.id)).toEqual(['p1', 'p0'])
  })

  it('names only what differs', () => {
    expect(labelsOf(['abc', 2], ['abd', 1])).toEqual(['To Church', 'To Depot'])
    expect(labelsOf(['abd', 2], ['bd', 1])).toEqual(['To Depot', 'From Bank'])
    expect(labelsOf(['abd', 2], ['bc', 1])).toEqual(['To Depot', 'Bank to Church'])
    expect(labelsOf(['abcd', 3], ['ad', 2])).toEqual(['To Depot', 'To Depot, skips Bank and 1 more'])
    expect(labelsOf(['ad', 3], ['abd', 2])).toEqual(['To Depot', 'To Depot, also Bank'])
  })

  it('uses full stop names when the short ones match', () => {
    expect(labelsOf(['ad', 2], ['ae', 1])).toEqual(['To Depot/Y St', 'To Depot/Z St'])
  })

  it('leaves out patterns not running today, unless none are', () => {
    expect(labelsOf(['abc', 2], ['abd', 0])).toEqual(['To Church'])
    expect(labelsOf(['abc', 0], ['abd', 0])).toHaveLength(2)
  })
})
