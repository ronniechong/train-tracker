# Public API reference: metro buses

`GET` only, unauthenticated, rate-limited, CORS-scoped to the configured
origins. Served by the bus poller from what it has already collected: a request
never causes a call to the upstream feed. All times are UTC.

"Metro" is the upstream's name for the feed. It also covers town routes in
Geelong, Ballarat, Bendigo and the Latrobe Valley. Regional coaches and SkyBus
are not in it.

## `GET /api/bus/routes`

Every route in the timetable: `id`, `number`, `name`, `directions` (each with
`id` 0 or 1 and `destinations`, commonest first) and `last_seen_at`.

- Use `id`, not `number`, in URLs. Several towns reuse a number, and a few
  routes have none (show `name`).
- Some routes have only one direction.
- `name` is one string from the timetable, usually `A - B via C (label)`. A few
  destinations arrive cut short, such as `Deakin University (`.
- `last_seen_at` is `null` when no bus on the route has ever reported a
  position since tracking began. Some routes never do.

## `GET /api/bus/routes/{id}/{direction}`

`patterns`: each distinct list of stops buses follow in this direction, the
commonest today first, with `trips_today`, `destinations`, ordered `stop_ids` and
the map `line` as `[lon, lat]` pairs. Covers the current and previous service
day, so fetch it again each day.

Two patterns can have the same `stop_ids` and differ only in `line`. Merge them
before offering a choice: about 3 in 10 patterns repeat another's stops.

`stops`: every stop in those patterns, once.

| Field | Source |
|---|---|
| `stop_id`, `name`, `lat`, `lon` | Timetable |
| `bay` | Timetable; given for few stops, mostly at interchanges |
| `url` | Timetable: the operator's page for the stop |
| `routes` | Worked out: routes using this stop in the coming days |
| `place_route_count` | Worked out: routes across all stops of the same name within 250 m, so an interchange's bays count together |
| `near_station` | Worked out: closest Metro or V/Line station within 250 m in a straight line, not walking distance |

There is no address, suburb or accessibility information in the timetable that
is complete enough to use.

## `GET /api/bus/routes/{id}/{direction}/live`

Refreshes about every 30 seconds.

- `buses`: position, `reported_at`, `off_route` (over 100 m from the line),
  `heading` (the route line's compass direction at the bus, `null` when off
  route), `bearing` (the feed's own, sometimes missing or backwards),
  `pattern_id` and `next_stop_index` into that pattern's stops.
- `unlisted_buses`: how many more buses are reporting a position on this route,
  in either direction, on a trip we can't find in the timetable. Mostly extra
  services that were never published. They are not in `buses` or `stops`.
- `stops`: the next 3 arrivals per stop within 90 minutes, plus any `cancelled` or
  `skipped` ones before the third. A stop with none is left out. `last_stop` marks a trip that ends there.
- `positions`, `predictions`: when each feed last updated, and whether it is
  `stale` (over 5 minutes). The positions feed is usually empty overnight.

| `state` | Meaning |
|---|---|
| `live` | The bus is reporting its position and has a predicted time |
| `predicted` | Predicted time, no current position |
| `scheduled` | Timetable only |
| `not_tracked` | Should have started, but there is no data. It may still be running |
| `cancelled` | The feed says the trip is cancelled |
| `skipped` | The feed says the bus runs but won't stop here |

Predictions come from the upstream feed. They are often off by a few minutes,
so they are given as `earliest` to `latest` rather than one time. The range
covers the middle 80% of errors measured over the dates in `range_basis`. It is
`null` for `scheduled`, `not_tracked`, `cancelled` and `skipped`, and more than 20 minutes
ahead, where predictions were no better than the timetable. `scheduled_at` is
always given.

A `live` or `predicted` arrival can have no range and a `scheduled_at` that has
already passed. The feed then expects the bus much later, but delays that long
are usually wrong when checked against where buses went, so no figure is given.
Show it as "time uncertain", not as due or as a number of minutes late.

`estimated: true` means the feed left that stop out, and its time was worked
out from how late the bus is at the stops the feed does list.

The feed sometimes marks a trip's last stop as skipped. That is ignored: in a check
of 39 such trips, 38 buses went there anyway.

## Errors

`404` unknown route or direction, `429` rate limited (see `Retry-After`), `503`
no timetable loaded yet.
