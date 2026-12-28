import { geometry, routesByStationId, routesById, type Station } from '../../geometry'
import { trackStationSelect } from '../../lib/analytics'
import { SearchBox } from './SearchBox'
import styles from './Search.module.css'

const MAX_RESULTS = 8

function matchingStations(query: string): Station[] {
  const needle = query.trim().toLowerCase()
  if (!needle) return []
  return geometry.stations.filter((station) => station.name.toLowerCase().includes(needle)).slice(0, MAX_RESULTS)
}

interface SearchProps {
  onSelect: (station: Station) => void
}

/** Typeahead against the bundled station list (added
 * 2026-07-31). Selecting a result flies the map there (App.tsx's
 * flyToRequest) and re-enables any of the station's lines currently hidden
 * in the Legend, so a result on a toggled-off line doesn't land on what
 * looks like empty map. */
export function Search({ onSelect }: SearchProps) {
  return (
    <SearchBox
      title="Search"
      placeholder="Jump to a station…"
      emptyText="No matching station"
      search={matchingStations}
      keyOf={(station) => station.id}
      onSelect={(station) => {
        trackStationSelect(station.name, 'search')
        onSelect(station)
      }}
      renderResult={(station) => (
        <>
          <span className={styles.stationName}>{station.name}</span>
          <span className={styles.lineList}>
            {[...(routesByStationId.get(station.id) ?? [])].map((routeId) => {
              const route = routesById.get(routeId)
              if (!route) return null
              return (
                <span key={routeId} className={styles.lineTag}>
                  <span className={styles.swatch} style={{ backgroundColor: route.color }} />
                  {route.name}
                </span>
              )
            })}
          </span>
        </>
      )}
    />
  )
}
