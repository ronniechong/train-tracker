"""Pairs a live bus trip with its timetable trip.

The live feed sometimes wraps the timetable's trip_id in extra text, and
sometimes sends an id the current timetable doesn't have (each publish
regenerates some ids and drops past days). Steps, in order:

1. exact id
2. id unwrapped from its prefix and date suffix
3. steps 1-2 against the previous index
4. same operator and route, trip number (the id's last part), service date and
   exact start time, plus direction where the id carries one. Some publishes
   change only the middle of the id. Start time alone is not enough: on
   frequent routes it pairs a bus with its neighbour, and a plausible bus on
   the wrong trip is worse than an unmatched one.

route_id is never used: positions, trip updates and the timetable each use a
different format for it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum

from .index import BusIndex, StaticTrip, line_of

CACHE_DAYS = 2

_WRAPPED = re.compile(r"^vic[^_]*_:(?P<way>[A-Z]):.*_(?P<id>\d+-[^_]+--[^_]+)_\d{8}$")
_DIRECTION_BY_WAY = {"H": 0, "R": 1}


class MatchMethod(str, Enum):
    EXACT = "exact"
    UNWRAPPED = "unwrapped"
    PREVIOUS_INDEX = "previous_index"
    TRIP_NUMBER = "trip_number"
    UNMATCHED = "unmatched"


@dataclass(frozen=True, slots=True)
class LiveTripRef:
    trip_id: str
    start_date: str
    start_time: str


@dataclass(frozen=True, slots=True)
class Match:
    method: MatchMethod
    trip: StaticTrip | None = None
    index: BusIndex | None = None


def unwrap(trip_id: str) -> tuple[str, int | None]:
    """The timetable-style id and the direction, where the wrapper has one."""
    found = _WRAPPED.match(trip_id)
    if found is None:
        return trip_id, None
    return found["id"], _DIRECTION_BY_WAY.get(found["way"])


def _trip_number(trip_id: str) -> str:
    return trip_id.rpartition("-")[2]


def _parse_date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None


def _parse_seconds(value: str) -> int | None:
    parts = value.split(":")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    h, m, s = map(int, parts)
    return h * 3600 + m * 60 + s


def match_trip(ref: LiveTripRef, current: BusIndex | None, previous: BusIndex | None) -> Match:
    bare_id, direction = unwrap(ref.trip_id)
    for index in (current, previous):
        if index is None:
            continue
        for candidate_id in dict.fromkeys((ref.trip_id, bare_id)):
            trip = index.trip(candidate_id)
            if trip is None:
                continue
            if index is not current:
                return Match(MatchMethod.PREVIOUS_INDEX, trip, index)
            exact = candidate_id == ref.trip_id
            return Match(MatchMethod.EXACT if exact else MatchMethod.UNWRAPPED, trip, index)

    for index in (current, previous):
        if index is None:
            continue
        trip = _same_number(index, bare_id, direction, ref)
        if trip is not None:
            return Match(MatchMethod.TRIP_NUMBER, trip, index)
    return Match(MatchMethod.UNMATCHED)


def _same_number(index: BusIndex, bare_id: str, direction: int | None, ref: LiveTripRef) -> StaticTrip | None:
    line, service_date, start_s = line_of(bare_id), _parse_date(ref.start_date), _parse_seconds(ref.start_time)
    if line is None or service_date is None or start_s is None:
        return None
    candidates = [
        t for t in index.trips_starting_at(line, service_date, start_s)
        if _trip_number(t.trip_id) == _trip_number(bare_id) and direction in (None, t.direction)
    ]
    return candidates[0] if len(candidates) == 1 else None


def trip_in(index: BusIndex, match: Match, ref: LiveTripRef) -> StaticTrip | None:
    """The matched trip as `index` lists it. A trip matched in the previous
    index can be in the current one under a regenerated id."""
    if match.trip is None or match.index is index:
        return match.trip
    return index.trip(match.trip.trip_id) or _same_number(index, match.trip.trip_id, match.trip.direction, ref)


class TripMatcher:
    """Remembers decisions, so a trip is looked up once rather than on every
    poll. Unmatched trips are retried when a new index arrives."""

    def __init__(self) -> None:
        # One tuple: readers on the API's event loop never see a half-updated pair.
        self._indexes: tuple[BusIndex | None, BusIndex | None] = (None, None)
        self._cache: dict[LiveTripRef, Match] = {}

    def set_indexes(self, current: BusIndex | None, previous: BusIndex | None) -> None:
        self._indexes = (current, previous)
        # Matches hold a reference to the index they came from, which the
        # caller may be about to close.
        self._cache.clear()

    def match(self, ref: LiveTripRef) -> Match:
        found = self._cache.get(ref)
        if found is not None and found.index is not None and found.index not in self._indexes:
            # A request could cache a match on the retiring index mid-swap.
            found = None
        if found is None:
            found = self._cache[ref] = match_trip(ref, *self._indexes)
        return found

    def prune(self, today: date) -> None:
        oldest = (today - timedelta(days=CACHE_DAYS)).strftime("%Y%m%d")
        for ref in [r for r in self._cache if r.start_date < oldest]:
            del self._cache[ref]
