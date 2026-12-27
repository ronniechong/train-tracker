"""Routes as a passenger knows them, built from the timetable index.

The timetable splits one route across several records (one per operator or
contract) and reuses a number for unrelated routes in different towns.
"""

from __future__ import annotations

import hashlib
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from .index import BusIndex, PatternSample
from .stops import StopInfo, describe


def route_code(route_id: str) -> str:
    """`58-G22-aus-1` -> `G22`. Unlike the number, never shared by unrelated routes."""
    parts = route_id.split("-")
    return parts[1] if len(parts) > 1 else route_id


@dataclass(frozen=True, slots=True)
class Direction:
    id: int
    # Commonest first: destinations vary within one direction.
    destinations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Route:
    id: str
    number: str
    name: str
    codes: tuple[str, ...]
    directions: tuple[Direction, ...]
    # Timetable route_ids, busiest first.
    records: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PatternStop:
    stop_id: str
    name: str
    lat: float
    lon: float
    dist_m: float


@dataclass(frozen=True, slots=True)
class Pattern:
    id: str
    stops: tuple[PatternStop, ...]
    shape_id: str


@dataclass(frozen=True, slots=True)
class TimetableTrip:
    trip_id: str
    service_id: str
    headsign: str
    pattern: Pattern
    seqs: array
    arr_s: array
    dep_s: array


class RouteTimetable:
    """Every trip of one route in one direction, over the index's window."""

    def __init__(self, trips: list[TimetableTrip], services: dict[date, frozenset[str]]):
        self._services = services
        self.by_id = {trip.trip_id: trip for trip in trips}

    def trips_on(self, day: date) -> list[TimetableTrip]:
        active = self._services.get(day, frozenset())
        return [trip for trip in self.by_id.values() if trip.service_id in active]

    def patterns(self, today: date) -> list[tuple[Pattern, int, list[str]]]:
        """(pattern, trips today, destinations), the commonest today first.
        Covers yesterday too, whose last buses run past midnight; the whole
        window only when neither day has a service."""
        running = self.trips_on(today) + self.trips_on(today - timedelta(days=1))
        found: dict[str, Pattern] = {}
        window: Counter[str] = Counter()
        headsigns: dict[str, Counter[str]] = defaultdict(Counter)
        for trip in running or self.by_id.values():
            found[trip.pattern.id] = trip.pattern
            window[trip.pattern.id] += 1
            headsigns[trip.pattern.id][trip.headsign] += 1
        now = Counter(trip.pattern.id for trip in self.trips_on(today))
        ordered = sorted(found, key=lambda p: (-now[p], -window[p], p))
        return [(found[p], now[p], [h for h, _ in headsigns[p].most_common()]) for p in ordered]


class Catalogue:
    def __init__(self, index: BusIndex):
        self._index = index
        self.routes = _build_routes(index)
        self._by_code = {code.lower(): route for route in self.routes for code in route.codes}
        self._services = index.services_by_day()
        self.stops: dict[str, StopInfo] = describe(
            index.served_stops(), {record: route.id for route in self.routes for record in route.records}
        )

    def find(self, code: str) -> Route | None:
        return self._by_code.get(code.lower())

    def timetable(self, route: Route, direction: int) -> RouteTimetable:
        patterns: dict[tuple, Pattern] = {}
        trips = []
        for route_id in route.records:
            for row, stops in self._index.trips_with_stops(route_id, direction):
                key = (row.shape_id, tuple(s.stop_id for s in stops))
                pattern = patterns.get(key)
                if pattern is None:
                    digest = hashlib.sha1("|".join((key[0], *key[1])).encode()).hexdigest()[:10]
                    pattern = patterns[key] = Pattern(
                        digest,
                        tuple(PatternStop(s.stop_id, s.name, s.lat, s.lon, s.dist_m) for s in stops),
                        row.shape_id,
                    )
                trips.append(
                    TimetableTrip(
                        row.trip_id, row.service_id, row.headsign, pattern,
                        array("i", (s.seq for s in stops)),
                        array("i", (s.arr_s for s in stops)),
                        array("i", (s.dep_s for s in stops)),
                    )
                )
        return RouteTimetable(trips, self._services)


def _build_routes(index: BusIndex) -> list[Route]:
    samples: dict[str, list[PatternSample]] = defaultdict(list)
    for sample in index.pattern_samples():
        samples[sample.route_id].append(sample)
    names = {route_id: (number, name) for route_id, number, name in index.route_records() if route_id in samples}

    routes = []
    for group in _group(names, samples):
        busiest = sorted(group, key=lambda r: (-sum(s.trips for s in samples[r]), r))
        number, name = names[busiest[0]]
        codes = sorted({route_code(r) for r in group}, key=lambda c: (c.lower() != number.lower(), c))
        headsigns: dict[int, Counter[str]] = defaultdict(Counter)
        for route_id in busiest:
            for sample in samples[route_id]:
                for headsign, trips in sample.headsigns.items():
                    headsigns[sample.direction][headsign] += trips
        routes.append(
            Route(
                codes[0], number, name, tuple(codes),
                tuple(Direction(d, tuple(h for h, _ in headsigns[d].most_common())) for d in sorted(headsigns)),
                tuple(busiest),
            )
        )
    return sorted(routes, key=_display_order)


def _group(names: dict[str, tuple[str, str]], samples: dict[str, list[PatternSample]]) -> list[list[str]]:
    """Records are one route if they share a code, or a number and a stop."""
    groups: list[tuple[set[str], set[tuple[str, int]], list[str]]] = []
    for route_id, (number, _) in names.items():
        codes = {route_code(route_id).lower()}
        stops = {(number, stop) for s in samples[route_id] for stop in s.stops} if number else set()
        members = [route_id]
        apart = []
        for group in groups:
            if codes & group[0] or stops & group[1]:
                codes, stops, members = codes | group[0], stops | group[1], group[2] + members
            else:
                apart.append(group)
        groups = [*apart, (codes, stops, members)]
    return [members for _, _, members in groups]


def _display_order(route: Route) -> tuple:
    digits = "".join(c for c in route.number if c.isdigit())
    return (not route.number, not route.number.isdigit(), int(digits or 0), route.number, route.name, route.id)
