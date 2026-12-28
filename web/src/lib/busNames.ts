/** PTV cuts some destinations short, as in "Deakin University (". */
export function placeName(destination: string): string {
  return destination.replace(/\s*\([^)]*$/, '')
}

export interface RouteNameParts {
  main: string
  via: string | null
  labels: string[]
}

// Other brackets are part of a place, as in "City (Queen St)", and stay put.
const LABEL = /\s*\(((?:smartbus|link bus|special|clockwise|anti[- ]?clockwise|from|until)\b[^)]*)\)/gi

/** The feed gives a route's name as one string: "A - B via C (label)". */
export function routeNameParts(name: string): RouteNameParts {
  const labels = [...name.matchAll(LABEL)].map(([, label]) =>
    /^smartbus/i.test(label) ? 'SmartBus' : label[0].toUpperCase() + label.slice(1),
  )
  const [main, ...via] = name.replace(LABEL, '').trim().split(/\s+via\s+/i)
  return { main, via: via.length > 0 ? via.join(' via ') : null, labels }
}

/** "Somerville Rd/Market Rd" is a stop on or near the first, at the second. */
export function stopNameParts(name: string): { main: string; at: string | null } {
  const slash = name.indexOf('/')
  if (slash < 1 || slash === name.length - 1) return { main: name, at: null }
  return { main: name.slice(0, slash).trim(), at: name.slice(slash + 1).trim() }
}
