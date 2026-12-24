"""Loads and caches the pieces `gtfs/schedule.py` needs (stops, trips,
stop_times) from whichever static snapshot is pinned for "today" -- the one
stateful/impure piece of the station-schedule feature. Everything it hands
to `schedule.py` stays pure and testable; this class only owns file I/O and
an in-memory cache.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Mapping

from ..state.merge import StopTimeUpdate, TrainSnapshot
from .gtfstime import gtfs_time_to_utc, service_date_for_instant
from .joinrate import compute_join_rate
from .next_service import SingleTransferService, find_next_service_single_transfer
from .pinning import PinManifest
from .repin import live_trip_refs
from .routes import Route, find_routes_by_name, routes_from_zip_bytes
from .schedule import (
    NextServiceLeg,
    ScheduledDeparture,
    added_departures,
    next_departures,
    next_service_same_line,
    platforms_for_station,
)
from .skip_pattern import compute_skip_stop_counts
from .snapshot import StaticSnapshot, TripRecord
from .station_lookup import StationMatch, canonical_stations, find_stations_by_name, narrow_by_route
from .stop_times import StopTimeRecord, stop_times_from_zip_bytes
from .stops import Stop, stops_from_zip_bytes
from .trip_alias import (
    AliasKey,
    StaticStop,
    StaticTripStops,
    TripAliasEvent,
    alias_key,
    decide,
    index_by_alias_key,
)

ALIAS_RETENTION = timedelta(days=2)


class NoPinnedSnapshotError(Exception):
    """No static snapshot is pinned yet for today's resolved service_date --
    e.g. before the nightly fetch job's first run has ever completed. A
    distinct failure mode from "unknown station_id", not conflated with it
    (project convention: honest, distinguishable failures)."""


@dataclass(frozen=True)
class TripTerminus:
    """A trip's scheduled final stop -- the trip-completion tracker's anchor
    for "did this trip arrive on time", per the official Victorian
    definition (arrival AT THE TERMINUS, not mid-journey delay).

    `stop_sequence` supports the delay/ETA-prediction observation logger's
    `stops_remaining` feature (terminus's stop_sequence minus the current
    stop's) -- purely additive, `state/completion.py`'s own separate
    `TripTerminus` (duck-typed against this one via `.stop_id`/
    `.scheduled_arrival` only) is unaffected by the field."""

    stop_id: str
    scheduled_arrival: datetime  # absolute UTC
    stop_sequence: int


@dataclass(frozen=True)
class NextServiceResult:
    """The public next-service lookup result. `reason` distinguishes the
    two failure cases that still need the resolved station context
    (`no_service_today`, `no_route_found`) from `unknown_station`, which
    never reaches this type at all -- `find_next_service` returns `None`
    for that case instead, since it's an input-resolution failure, not a
    query outcome (the API route treats it as a 404 before this object
    would ever exist)."""

    from_station: StationMatch
    to_station: StationMatch
    reason: str | None  # "no_service_today" | "no_route_found" | None (found)
    legs: list[NextServiceLeg]  # 0 (a reason is set), 1 (same-line), or 2 (single-transfer)


@dataclass(frozen=True)
class StationListing:
    station_id: str
    name: str
    routes: list[Route]


@dataclass(frozen=True)
class _ParsedSchedule:
    snapshot: StaticSnapshot
    stops: dict[str, Stop]
    stop_times: list[StopTimeRecord]
    routes: dict[str, Route]
    # Lazily built, memoized alongside the rest of this digest's parse --
    # trip_id -> its highest-stop_sequence StopTimeRecord. Built once per
    # digest (content is immutable per digest, same reasoning `_by_digest`
    # already relies on) rather than scanning the full stop_times list on
    # every terminus_for() call.
    termini_by_trip: dict[str, StopTimeRecord]
    # stop_id -> every route_id with a trip calling at that stop. Service
    # Alerts for a single cancelled trip carry the trip's whole stop list
    # but no route_id at all -- this is what `routes_serving_all_stops`
    # intersects against to infer the line.
    stop_routes: dict[str, frozenset[str]]
    # trip_id -> its static TripRecord (headsign, direction_id) -- the
    # per-train tooltip join, same trip_id-keyed lookup shape as
    # termini_by_trip above.
    trips_by_id: dict[str, TripRecord]
    # trip_id -> stops skipped relative to the most common pattern among
    # comparable trips, None when no comparable group exists yet.
    # Computed once per digest -- same reasoning as termini_by_trip.
    skip_stop_counts: dict[str, int | None]


class PinnedScheduleCache:
    def __init__(
        self,
        gtfs_dir: Path,
        pin_manifest: PinManifest,
        trip_alias_pattern: re.Pattern[str] | None = None,
    ):
        self._gtfs_dir = gtfs_dir
        self._pin_manifest = pin_manifest
        self._alias_pattern = trip_alias_pattern
        self._aliases: dict[tuple[date, str], tuple[str, str]] = {}
        self._alias_settled: set[tuple[date, str]] = set()
        self._alias_rejected: set[tuple[date, str]] = set()
        self._alias_index: dict[tuple[str, date], dict[AliasKey, tuple[str, ...]]] = {}
        self._alias_static_stops: dict[str, dict[str, StaticTripStops]] = {}
        # Keyed by snapshot digest, not service_date -- content is
        # immutable per digest (the portal only republishes ~weekly, and
        # the fetch job reuses the same digest across unchanged days), so
        # entries never need invalidating. History retention bounds how
        # many distinct digests can ever accumulate here.
        self._by_digest: dict[str, _ParsedSchedule] = {}

    def _load(self, digest: str) -> _ParsedSchedule:
        cached = self._by_digest.get(digest)
        if cached is not None:
            return cached
        data = (self._gtfs_dir / f"{digest}.zip").read_bytes()
        stop_times = stop_times_from_zip_bytes(data)
        snapshot = StaticSnapshot.from_zip_bytes(data)
        termini_by_trip: dict[str, StopTimeRecord] = {}
        for record in stop_times:
            current = termini_by_trip.get(record.trip_id)
            if current is None or record.stop_sequence > current.stop_sequence:
                termini_by_trip[record.trip_id] = record
        route_by_trip = {t.trip_id: t.route_id for t in snapshot.trips}
        stops = stops_from_zip_bytes(data)
        stop_routes: dict[str, set[str]] = {}
        for record in stop_times:
            route_id = route_by_trip.get(record.trip_id)
            if route_id is None:
                continue
            stop_routes.setdefault(record.stop_id, set()).add(route_id)
            # stop_times.txt keys on the platform-level child stop_id, but
            # Service Alerts' informed_entity carries the PARENT STATION id
            # instead (e.g. `vic:rail:UFD`) -- index the route under the
            # parent too, same platform->station grouping gtfs/schedule.py
            # already relies on, or a cancellation alert would never
            # resolve to anything.
            parent = stops.get(record.stop_id)
            if parent is not None and parent.parent_station:
                stop_routes.setdefault(parent.parent_station, set()).add(route_id)
        routes = routes_from_zip_bytes(data)
        parsed = _ParsedSchedule(
            snapshot=snapshot,
            stops=stops,
            stop_times=stop_times,
            routes=routes,
            termini_by_trip=termini_by_trip,
            stop_routes={sid: frozenset(rids) for sid, rids in stop_routes.items()},
            trips_by_id={t.trip_id: t for t in snapshot.trips},
            skip_stop_counts=compute_skip_stop_counts(
                snapshot.trips, stop_times, stops, routes
            ),
        )
        self._by_digest[digest] = parsed
        return parsed

    def _load_for(self, now: datetime) -> _ParsedSchedule:
        """Resolves "today"'s pin and loads its parsed snapshot -- the
        shared pin-resolution step `next_departures_for` and `routes_for`
        both need."""
        service_date = service_date_for_instant(now)
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            raise NoPinnedSnapshotError(
                f"no static snapshot pinned for service_date {service_date.isoformat()}"
            )
        return self._load(pin.digest)

    def _resolve(self, parsed: _ParsedSchedule, trip_id: str, service_date: date) -> str:
        if trip_id in parsed.trips_by_id:
            return trip_id
        alias = self._aliases.get((service_date, trip_id))
        if alias is None or alias[0] != parsed.snapshot.digest:
            return trip_id
        return alias[1]

    @property
    def active_alias_count(self) -> int:
        return len(self._aliases)

    def resolved_join_pct(
        self, snapshots: Mapping[str, TrainSnapshot], service_date: date
    ) -> float | None:
        """Share of the date's scheduled live trips that resolve to a static
        trip, exactly or through an accepted fallback pairing. None if the
        date has no pin."""
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            return None
        parsed = self._load(pin.digest)
        refs = live_trip_refs(snapshots, service_date)
        resolved = frozenset(
            ref.trip_id
            for ref in refs
            if self._resolve(parsed, ref.trip_id, service_date) in parsed.trips_by_id
        )
        return compute_join_rate(refs, resolved).join_pct_scheduled_only

    def _station_of(self, parsed: _ParsedSchedule, stop_id: str) -> str:
        stop = parsed.stops.get(stop_id)
        return stop.parent_station if stop is not None and stop.parent_station else stop_id

    def _static_stops_for(self, digest: str, parsed: _ParsedSchedule) -> dict[str, StaticTripStops]:
        cached = self._alias_static_stops.get(digest)
        if cached is not None:
            return cached
        by_trip: dict[str, dict[str, StaticStop]] = {}
        for record in parsed.stop_times:
            station = self._station_of(parsed, record.stop_id)
            by_trip.setdefault(record.trip_id, {})[station] = StaticStop(
                record.stop_sequence, record.arrival_time, record.departure_time
            )
        result = {
            trip_id: StaticTripStops(route_id=parsed.trips_by_id[trip_id].route_id, stops=stops)
            for trip_id, stops in by_trip.items()
            if trip_id in parsed.trips_by_id
        }
        self._alias_static_stops[digest] = result
        return result

    def _candidates_index(
        self, digest: str, parsed: _ParsedSchedule, service_date: date
    ) -> dict[AliasKey, tuple[str, ...]]:
        assert self._alias_pattern is not None
        cache_key = (digest, service_date)
        cached = self._alias_index.get(cache_key)
        if cached is None:
            active = parsed.snapshot.trip_ids_for_service_date(service_date)
            cached = index_by_alias_key(active, self._alias_pattern)
            self._alias_index[cache_key] = cached
        return cached

    def resolve_aliases(
        self, snapshots: Mapping[str, TrainSnapshot], now: datetime
    ) -> list[TripAliasEvent]:
        """Pairs live trips missing from their pinned snapshot with a
        static trip (see `gtfs/trip_alias.py`). Returns the events worth
        persisting: each new acceptance, each revocation, and the first
        rejection per live trip. A revoked trip is never re-accepted for
        that service date."""
        if self._alias_pattern is None:
            return []
        self._prune_aliases(now)
        events: list[TripAliasEvent] = []
        for snapshot in snapshots.values():
            if not snapshot.has_schedule or not snapshot.start_date:
                continue
            try:
                service_date = datetime.strptime(snapshot.start_date, "%Y%m%d").date()
            except ValueError:
                continue
            key = (service_date, snapshot.trip_id)
            if key in self._alias_settled:
                continue
            pin = self._pin_manifest.get(service_date)
            if pin is None:
                continue
            parsed = self._load(pin.digest)
            if snapshot.trip_id in parsed.trips_by_id:
                continue

            akey = alias_key(snapshot.trip_id, self._alias_pattern)
            candidates = (
                self._candidates_index(pin.digest, parsed, service_date).get(akey, ())
                if akey is not None
                else ()
            )
            stus = tuple(
                stu if not stu.stop_id else _with_stop_id(stu, self._station_of(parsed, stu.stop_id))
                for stu in snapshot.stop_time_updates
            )
            static = self._static_stops_for(pin.digest, parsed) if candidates else {}
            decision = decide(
                snapshot.trip_id, snapshot.route_id, stus, service_date, candidates, static
            )

            current = self._aliases.get(key)
            if decision.accepted:
                assert decision.static_trip_id is not None
                accepted = (pin.digest, decision.static_trip_id)
                if current != accepted:
                    self._aliases[key] = accepted
                    events.append(TripAliasEvent(now, decision, pin.digest, "accepted"))
                self._alias_rejected.discard(key)
            elif current is not None:
                del self._aliases[key]
                self._alias_settled.add(key)
                events.append(TripAliasEvent(now, decision, pin.digest, "revoked"))
            elif key not in self._alias_rejected:
                self._alias_rejected.add(key)
                events.append(TripAliasEvent(now, decision, pin.digest, "rejected"))
        return events

    def _prune_aliases(self, now: datetime) -> None:
        cutoff = (now - ALIAS_RETENTION).date()
        for store in (self._alias_settled, self._alias_rejected):
            for key in [k for k in store if k[0] < cutoff]:
                store.discard(key)
        for key in [k for k in self._aliases if k[0] < cutoff]:
            del self._aliases[key]
        for key in [k for k in self._alias_index if k[1] < cutoff]:
            del self._alias_index[key]

    def terminus_for(self, trip_id: str, service_date: date) -> TripTerminus | None:
        """The trip's scheduled final stop + absolute UTC arrival, resolved
        against whichever static snapshot is pinned to `service_date` --
        the trip's OWN service_date (Trip Updates' `trip.start_date`), not
        "today", since a post-midnight trip's schedule can span the day
        boundary this cache resolves "now" against.

        Returns `None`, not an error, when: no snapshot is pinned for that
        service_date yet, the trip_id has no static stop_times row at all
        (a real-time-only ADDED trip -- has no static schedule to compare
        against by construction), or its terminus row carries neither an
        arrival nor departure time (malformed row; state/completion.py
        treats an unresolvable terminus as "can't track this trip's
        completion", not a crash)."""
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            return None
        parsed = self._load(pin.digest)
        terminus = parsed.termini_by_trip.get(self._resolve(parsed, trip_id, service_date))
        if terminus is None:
            return None
        time_str = terminus.arrival_time or terminus.departure_time
        if time_str is None:
            return None
        return TripTerminus(
            stop_id=terminus.stop_id,
            scheduled_arrival=gtfs_time_to_utc(service_date, time_str),
            stop_sequence=terminus.stop_sequence,
        )

    def trip_for(self, trip_id: str, service_date: date) -> TripRecord | None:
        """The trip's static headsign/direction_id, resolved against
        whichever snapshot is pinned to `service_date` -- same
        None-not-error convention as `terminus_for` (no pin yet, or a
        real-time-only ADDED trip with no static row at all)."""
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            return None
        parsed = self._load(pin.digest)
        return parsed.trips_by_id.get(self._resolve(parsed, trip_id, service_date))

    def route_for(self, trip_id: str, service_date: date) -> Route | None:
        """The trip's route (short/long name), resolved against whichever
        snapshot is pinned to `service_date` -- same None-not-error
        convention as `terminus_for`/`trip_for`."""
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            return None
        parsed = self._load(pin.digest)
        trip = parsed.trips_by_id.get(self._resolve(parsed, trip_id, service_date))
        if trip is None:
            return None
        return parsed.routes.get(trip.route_id)

    def skip_stop_count_for(self, trip_id: str, service_date: date) -> int | None:
        """Stops this trip skips relative to the most common static
        pattern among trips sharing its route, direction, via-Loop-ness,
        and start/end stops -- see `gtfs/skip_pattern.py`. `None`
        under the same "no pin yet, or real-time-only ADDED trip" cases as
        `terminus_for`/`trip_for`, or when too few comparable trips exist
        to judge a "normal" pattern against."""
        pin = self._pin_manifest.get(service_date)
        if pin is None:
            return None
        parsed = self._load(pin.digest)
        return parsed.skip_stop_counts.get(self._resolve(parsed, trip_id, service_date))

    def stops_for(self, now: datetime) -> dict[str, Stop]:
        """stop_id -> Stop for whichever static snapshot is pinned for
        "today" - the per-train "next stop" tooltip resolves a
        `next_stop_id` into a human-readable name via this. Raises
        `NoPinnedSnapshotError` under the same condition as
        `next_departures_for`."""
        return self._load_for(now).stops

    def routes_for(self, now: datetime) -> dict[str, Route]:
        """route_id -> Route (short/long name) for whichever static
        snapshot is pinned for "today" -- the AI layer's tools (get_line_
        status, get_active_alerts) use this to resolve a line NAME a user
        or the LLM typed ("Belgrave") into the route_id(s) the realtime
        feeds actually key on. Raises `NoPinnedSnapshotError` under the
        same condition as `next_departures_for`."""
        return self._load_for(now).routes

    def routes_most_likely_for_stops(self, now: datetime, stop_ids: list[str]) -> list[Route]:
        """Best-effort line inference from a Service Alert's raw stop list,
        used when the feed carries no route_id at all (the single-trip
        cancellation case: `informed_entity` is the trip's full stop
        sequence, route_id null throughout).

        Requiring EVERY stop to agree (a strict intersection) is too
        fragile against real data, since shared corridors and stale/
        incomplete platform mappings can blank out an otherwise-obvious
        match. Instead this counts, per stop, which line(s) call there
        (collapsing a route and its `-R` bus-replacement twin into one
        vote via `long_name`, so they don't split what's really a single
        line's count) and returns the winner only when it's an outright
        majority of the stops AND strictly ahead of the runner-up.
        Genuinely shared corridors still return `[]` rather than guess
        when no line clears that bar."""
        parsed = self._load_for(now)
        ids = [s for s in stop_ids if s]
        if not ids:
            return []
        votes: dict[str, int] = {}
        route_by_name: dict[str, Route] = {}
        for stop_id in ids:
            names_here: set[str] = set()
            for route_id in parsed.stop_routes.get(stop_id, frozenset()):
                route = parsed.routes.get(route_id)
                if route is None or not route.long_name:
                    continue
                names_here.add(route.long_name)
                route_by_name.setdefault(route.long_name, route)
            for name in names_here:
                votes[name] = votes.get(name, 0) + 1
        if not votes:
            return []
        ranked = sorted(votes.items(), key=lambda kv: kv[1], reverse=True)
        winner_name, winner_votes = ranked[0]
        runner_up_votes = ranked[1][1] if len(ranked) > 1 else 0
        if winner_votes <= len(ids) / 2 or winner_votes <= runner_up_votes:
            return []
        return [route_by_name[winner_name]]

    def lines_no_service_today(self, station_id: str, now: datetime) -> list[Route] | None:
        """Lines that normally call at `station_id` (per this static
        snapshot's own `stop_times.txt`, regardless of calendar) but have
        ZERO calendar-active trips anywhere today (distinguishes
        "this line doesn't run today" from `next_departures_for` silently
        returning an empty/short list, which is indistinguishable from
        "no more departures today" or "check back later").

        System-wide activity, not station-specific: a route with any
        active trip today counts as "has service" even on the rare chance
        none of today's trips happen to call at this exact station -- the
        cheap, common case this exists for is a whole line suspended for
        the day (e.g. weekend-only closures), not a single stop's pattern
        variation. Returns `None` under the same "unknown station_id"
        condition as `next_departures_for`."""
        parsed = self._load_for(now)
        platform_ids = platforms_for_station(parsed.stops, station_id)
        if not platform_ids:
            return None

        ever_serving: set[str] = set()
        for platform_id in platform_ids:
            ever_serving |= parsed.stop_routes.get(platform_id, frozenset())

        service_date = service_date_for_instant(now)
        active_trip_ids = parsed.snapshot.trip_ids_for_service_date(service_date)
        active_route_ids = {
            t.route_id for t in parsed.snapshot.trips if t.trip_id in active_trip_ids
        }

        return sorted(
            (parsed.routes[rid] for rid in ever_serving - active_route_ids if rid in parsed.routes),
            key=lambda r: r.long_name,
        )

    def next_departures_for(
        self,
        station_id: str,
        now: datetime,
        limit_per_direction: int = 3,
        live_snapshots: dict[str, TrainSnapshot] | None = None,
    ) -> list[ScheduledDeparture] | None:
        """Returns `None` if `station_id` has no known platforms (caller
        should treat as 404). Raises `NoPinnedSnapshotError` if no snapshot
        is pinned yet for today (caller should treat as a distinct
        service-not-ready condition, not a client error).

        `live_snapshots` (optional) is the caller's
        `StateStore.latest_snapshots` -- when given, ADDED (real-time-only,
        no static row) trips calling at this station are folded in and the
        combined list re-sorted by time. Omitting it (the default) keeps
        this method's original static-only behaviour, e.g. for tests that
        don't care about the live overlay."""
        parsed = self._load_for(now)
        service_date = service_date_for_instant(now)
        platform_ids = platforms_for_station(parsed.stops, station_id)
        if not platform_ids:
            return None

        active_trip_ids = parsed.snapshot.trip_ids_for_service_date(service_date)
        active_trips = [t for t in parsed.snapshot.trips if t.trip_id in active_trip_ids]
        departures = next_departures(
            active_trips,
            parsed.stop_times,
            platform_ids,
            service_date,
            now,
            limit_per_direction=limit_per_direction,
        )
        if live_snapshots:
            extra = added_departures(
                live_snapshots, parsed.stops, platform_ids, now, limit_per_direction=limit_per_direction
            )
            departures = sorted(departures + extra, key=lambda d: d.scheduled_time)
        return departures

    def _resolve_station(
        self, parsed: _ParsedSchedule, name: str, route: str | None
    ) -> StationMatch | None:
        """A single unambiguous station match, or `None` -- deliberately
        collapsing "no match" and "still ambiguous after route narrowing"
        into the same outcome (`from`/`to`
        "didn't resolve, ambiguous or not found" are one failure case,
        `unknown_station`, not three)."""
        matches = find_stations_by_name(parsed.stops, name)
        if not matches:
            return None
        if len(matches) > 1 and route:
            route_ids = {r.route_id for r in find_routes_by_name(parsed.routes, route)}
            if route_ids:
                matches = narrow_by_route(matches, route_ids, parsed.stop_routes)
        if len(matches) != 1:
            return None
        return matches[0]

    def find_next_service(
        self, from_name: str, to_name: str, now: datetime, route: str | None = None
    ) -> NextServiceResult | None:
        """Resolves `from_name`/`to_name` (station names, optionally
        narrowed by `route`) and finds the soonest same-line or
        single-transfer service between them. Returns `None` only for
        `unknown_station` (see `_resolve_station`) -- the caller (API
        route) treats that as a 404, distinct from `no_service_today`/
        `no_route_found`, which are valid outcomes carried in the returned
        result's `reason` field."""
        parsed = self._load_for(now)
        from_match = self._resolve_station(parsed, from_name, route)
        to_match = self._resolve_station(parsed, to_name, route)
        if from_match is None or to_match is None:
            return None

        service_date = service_date_for_instant(now)
        from_platform_ids = platforms_for_station(parsed.stops, from_match.station_id)
        to_platform_ids = platforms_for_station(parsed.stops, to_match.station_id)

        # `no_service_today` only applies when `route` unambiguously
        # resolved AND that line is suspended network-wide today -- with
        # no `route` given there's no single line to check against yet,
        # so a suspended line just falls through to `no_route_found` below
        # once no same-line/transfer trip can be found for it either.
        if route:
            route_ids = {r.route_id for r in find_routes_by_name(parsed.routes, route)}
            if route_ids:
                suspended = self.lines_no_service_today(from_match.station_id, now) or []
                if any(r.route_id in route_ids for r in suspended):
                    return NextServiceResult(
                        from_station=from_match, to_station=to_match, reason="no_service_today", legs=[]
                    )

        active_trip_ids = parsed.snapshot.trip_ids_for_service_date(service_date)
        active_trips = [t for t in parsed.snapshot.trips if t.trip_id in active_trip_ids]

        same_line = next_service_same_line(
            active_trips, parsed.stop_times, from_platform_ids, to_platform_ids, service_date, now
        )
        if same_line is not None:
            return NextServiceResult(from_station=from_match, to_station=to_match, reason=None, legs=[same_line])

        transfer = find_next_service_single_transfer(
            active_trips, parsed.stop_times, parsed.stops, from_platform_ids, to_platform_ids, service_date, now
        )
        if transfer is not None:
            return NextServiceResult(
                from_station=from_match,
                to_station=to_match,
                reason=None,
                legs=[transfer.first_leg, transfer.second_leg],
            )

        return NextServiceResult(from_station=from_match, to_station=to_match, reason="no_route_found", legs=[])

    def stations_for(self, now: datetime) -> list[StationListing]:
        """Every station (name + the lines that call there), for the
        `GET /api/stations` -- reference/display use by train-tracker-
        query-web, not required for its own resolution since this project
        resolves names itself (`find_next_service` above)."""
        parsed = self._load_for(now)
        stations = canonical_stations(parsed.stops)
        listings = [
            StationListing(
                station_id=sid,
                name=name,
                routes=sorted(
                    (parsed.routes[rid] for rid in parsed.stop_routes.get(sid, frozenset()) if rid in parsed.routes),
                    key=lambda r: r.long_name,
                ),
            )
            for sid, name in stations.items()
        ]
        return sorted(listings, key=lambda s: s.name)


def _with_stop_id(stu: StopTimeUpdate, stop_id: str) -> StopTimeUpdate:
    return dataclasses.replace(stu, stop_id=stop_id)
