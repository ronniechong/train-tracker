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
- `last_seen_at` is `null` when no bus on the route has ever reported a
  position since tracking began. Some routes never do.

## `GET /api/bus/routes/{id}/{direction}`

`patterns`: each distinct list of stops buses follow in this direction, the
commonest today first, with `trips_today`, `destinations`, ordered `stops` and
the map `line` as `[lon, lat]` pairs. Covers the current and previous service
day, so fetch it again each day.

## `GET /api/bus/routes/{id}/{direction}/live`

Refreshes about every 30 seconds.

- `buses`: position, `reported_at`, `off_route` (over 100 m from the line),
  `pattern_id` and `next_stop_index` into that pattern's stops.
- `stops`: up to 3 arrivals per stop within 90 minutes. A stop with none is
  left out. `last_stop` marks a trip that ends there.
- `positions`, `predictions`: when each feed last updated, and whether it is
  `stale` (over 5 minutes). The positions feed is usually empty overnight.

| `state` | Meaning |
|---|---|
| `live` | The bus is reporting its position and has a predicted time |
| `predicted` | Predicted time, no current position |
| `scheduled` | Timetable only |
| `not_tracked` | Should have started, but there is no data. It may still be running |
| `cancelled` | The feed says the trip is cancelled |

Predictions come from the upstream feed. They are often off by a few minutes,
so they are given as `earliest` to `latest` rather than one time. The range
covers the middle 80% of errors measured over the dates in `range_basis`. It is
`null` for `scheduled`, `not_tracked` and `cancelled`, and more than 20 minutes
ahead, where predictions were no better than the timetable. `scheduled_at` is
always given.

`estimated: true` means the feed left that stop out, and its time was worked
out from how late the bus is at the stops the feed does list.

## Errors

`404` unknown route or direction, `429` rate limited (see `Retry-After`), `503`
no timetable loaded yet.
