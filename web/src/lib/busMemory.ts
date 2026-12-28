export interface BusSelection {
  routeId: string
  direction: number
  stopId: string | null
}

// Kept in this browser only.
const STORAGE_KEY = 'traintracker-bus'

export function rememberBus(selection: BusSelection): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(selection))
  } catch {
    // Storage can be full or blocked; remembering is optional.
  }
}

export function forgetBus(): void {
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    // Nothing was stored.
  }
}

export function rememberedBus(): BusSelection | null {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null')
    if (typeof saved?.routeId !== 'string' || typeof saved.direction !== 'number') return null
    return { routeId: saved.routeId, direction: saved.direction, stopId: typeof saved.stopId === 'string' ? saved.stopId : null }
  } catch {
    return null
  }
}
