import { describe, expect, it } from 'vitest'
import type { BusRoute } from '../api-types'
import { placeName, searchBusRoutes } from './busSearch'

function route(id: string, number: string, name: string): BusRoute {
  return { id, number, name, directions: [{ id: 0, destinations: ['Hospital'] }], last_seen_at: null }
}

const ROUTES = [
  route('901', '901', 'Frankston - Melbourne Airport'), route('10B', '10', 'Ballarat Station - Lucas'),
  route('L01', '1', 'Moe - Traralgon'), route('G01', '1', 'North Shore - Geelong'), route('KM1', '', 'Kilmore Town Service'),
]
const ids = (query: string) => searchBusRoutes(ROUTES, query).map((r) => r.id)

it('drops an unfinished bracket from a destination', () => {
  expect(placeName('Deakin University (')).toBe('Deakin University')
  expect(placeName('Mall (via Hospital) (vi')).toBe('Mall (via Hospital)')
  expect(placeName('Station (via Mall)')).toBe('Station (via Mall)')
})

describe('searchBusRoutes', () => {
  it('puts exact numbers first, then numbers starting with it', () => {
    expect(ids('1')).toEqual(['L01', 'G01', '10B', '901'])
  })

  it('finds places, towns, destinations and unnumbered routes', () => {
    expect(ids('geelong')).toEqual(['G01'])
    expect(ids('1 moe')).toEqual(['L01'])
    expect(ids('kilmore')).toEqual(['KM1'])
    expect(ids('hospital')).toHaveLength(5)
    expect(ids('  ')).toHaveLength(5)
  })
})
