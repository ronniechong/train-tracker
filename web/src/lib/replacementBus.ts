/** Buses standing in for trains have their own route in the train timetable:
 * the line's id with "-R" added. They never appear in the live feed. */
export function isReplacementBus(routeId: string): boolean {
  return /-R:?$/.test(routeId)
}
