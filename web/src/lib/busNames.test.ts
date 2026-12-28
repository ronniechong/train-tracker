import { describe, expect, it } from 'vitest'
import { placeName, routeNameParts, stopNameParts } from './busNames'

it('drops an unfinished bracket from a destination', () => {
  expect(placeName('Deakin University (')).toBe('Deakin University')
  expect(placeName('Mall (via Hospital) (vi')).toBe('Mall (via Hospital)')
  expect(placeName('Station (via Mall)')).toBe('Station (via Mall)')
})

describe('routeNameParts', () => {
  it.each([
    ['Altona - Mordialloc (SMARTBUS Service)', 'Altona - Mordialloc', null, ['SmartBus']],
    ['Traralgon - Churchill (Special) via Federation University', 'Traralgon - Churchill', 'Federation University', ['Special']],
    ['Thomastown via West Lalor (anti clockwise loop)', 'Thomastown', 'West Lalor', ['Anti clockwise loop']],
    ['Berwick Station - Clyde via Bells Road (until 14 November 2026)', 'Berwick Station - Clyde', 'Bells Road', ['Until 14 November 2026']],
    ['City (Queen St) - La Trobe University via Clifton Hill', 'City (Queen St) - La Trobe University', 'Clifton Hill', []],
    ['Moe West', 'Moe West', null, []],
  ])('splits %s', (name, main, via, labels) => {
    expect(routeNameParts(name)).toEqual({ main, via, labels })
  })
})

describe('stopNameParts', () => {
  it('splits at the first slash, if there is one', () => {
    expect(stopNameParts('Somerville Rd/Market Rd')).toEqual({ main: 'Somerville Rd', at: 'Market Rd' })
    expect(stopNameParts('A/B/C')).toEqual({ main: 'A', at: 'B/C' })
    expect(stopNameParts('463 Maroondah Hwy')).toEqual({ main: '463 Maroondah Hwy', at: null })
  })
})
