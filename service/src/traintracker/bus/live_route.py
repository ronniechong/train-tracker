"""One route and direction, right now: its buses and the next arrivals at
each stop. Reads memory and the local index only."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from functools import lru_cache
from zoneinfo import ZoneInfo

from ..gtfs.gtfstime import MELBOURNE_TZ, service_day_start_utc
from .arrival_range import arrival_range
from .catalogue import Catalogue, Route, RouteTimetable, TimetableTrip, route_code
from .feed import LivePosition, StopPrediction
from .index import BusIndex, Shape, StaticTrip, line_of
from .matcher import LiveTripRef, trip_in, unwrap
from .state import BusState, BusView

ARRIVALS_PER_STOP = 3
LOOKAHEAD_S = 90 * 60
FEED_STALE_S = 300
# How long after its predicted time a stop is still expected, when the bus's
# position shows it hasn't got there.
OVERDUE_S = 300
NOT_TRACKED_AFTER_S = 300
AT_STOP_M = 30.0
TIMETABLE_CACHE = 32
SHAPE_CACHE = 64
# Either side of the bus, so one short kink in the line can't turn the arrow.
HEADING_SPAN_M = 20.0

TripKey = tuple[str, str]  # timetable trip_id, YYYYMMDD


class ArrivalState(str, Enum):
    LIVE = "live"
    PREDICTED = "predicted"
    SCHEDULED = "scheduled"
    NOT_TRACKED = "not_tracked"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


NOT_STOPPING = frozenset({ArrivalState.CANCELLED, ArrivalState.SKIPPED})


@dataclass(frozen=True, slots=True)
class Arrival:
    trip_id: str
    service_date: str
    destination: str
    pattern_id: str
    stop_index: int
    last_stop: bool
    state: ArrivalState
    # The feed left this stop out; its time comes from the delay at the stops it does list.
    estimated: bool
    scheduled_at: int
    earliest: int | None
    latest: int | None


@dataclass(frozen=True, slots=True)
class LiveBus:
    trip_id: str
    service_date: str
    destination: str
    pattern_id: str
    position: LivePosition
    off_route: bool | None
    next_stop_index: int | None
    # Compass direction of the route line at the bus. The feed's own bearing is
    # missing for some buses and backwards for others.
    heading: float | None


@dataclass(frozen=True, slots=True)
class LiveRoute:
    buses: list[LiveBus]
    arrivals: dict[str, list[Arrival]]
    # Buses on this route, either direction, whose trip isn't in the timetable.
    unlisted: int


class RouteView:
    """Answers route queries for whichever timetable index is current."""

    def __init__(self, state: BusState):
        self._state = state
        # Index and catalogue swap as one: a request never mixes generations.
        self._current: tuple[BusIndex | None, Catalogue | None] = (None, None)
        self.timetable = lru_cache(maxsize=TIMETABLE_CACHE)(self._load_timetable)
        self.shape = lru_cache(maxsize=SHAPE_CACHE)(self._load_shape)
        self._by_trip_header: int | None = None
        self._predictions: dict[TripKey, tuple[StopPrediction, ...]] = {}
        self._cancelled: set[TripKey] = set()

    @property
    def catalogue(self) -> Catalogue | None:
        return self._current[1]

    def set_index(self, index: BusIndex | None) -> None:
        self._current = (index, Catalogue(index) if index else None)
        self.timetable.cache_clear()
        self.shape.cache_clear()
        self._by_trip_header = None

    @property
    def timetable_version(self) -> str:
        index = self._current[0]
        return index.path.stem.removeprefix("bus-index-") if index else ""

    def _load_shape(self, shape_id: str) -> Shape | None:
        index = self._current[0]
        return index.shape(shape_id) if index else None

    def _load_timetable(self, route: Route, direction: int) -> RouteTimetable:
        assert self.catalogue is not None
        return self.catalogue.timetable(route, direction)

    def refresh(self) -> None:
        """Re-keys predictions by timetable trip: positions and predictions
        can spell the same trip's id differently."""
        if self._by_trip_header == self._state.trip_header:
            return
        self._by_trip_header = self._state.trip_header
        self._predictions = {
            key: stops for ref, stops in self._state.predictions.items() if (key := self._key(ref)) is not None
        }
        self._cancelled = {key for ref in self._state.cancelled if (key := self._key(ref)) is not None}

    def _key(self, ref: LiveTripRef) -> TripKey | None:
        trip = self._trip(ref)
        return (trip.trip_id, ref.start_date) if trip else None

    def _trip(self, ref: LiveTripRef) -> StaticTrip | None:
        index = self._current[0]
        return trip_in(index, self._state.match(ref), ref) if index else None

    def predictions_fresh(self, now: datetime) -> bool:
        return now.timestamp() - self._state.trip_header <= FEED_STALE_S

    def positions_fresh(self, now: datetime) -> bool:
        return now.timestamp() - self._state.vehicle_header <= FEED_STALE_S

    def live(self, route: Route, direction: int, now: datetime) -> LiveRoute:
        self.refresh()
        timetable = self.timetable(route, direction)
        predictions = self._predictions if self.predictions_fresh(now) else {}
        buses = self._buses_on(timetable)

        found: dict[str, list[tuple[float, Arrival]]] = defaultdict(list)
        # Buses past midnight still belong to the day before.
        today = now.astimezone(ZoneInfo(MELBOURNE_TZ)).date()
        for day in (today - timedelta(days=1), today):
            day_start, stamp = _day_start(day), day.strftime("%Y%m%d")
            for trip in timetable.trips_on(day):
                key = (trip.trip_id, stamp)
                for expected, arrival in _arrivals(
                    trip, stamp, day_start, buses.get(key), predictions.get(key), key in self._cancelled,
                    now.timestamp(),
                ):
                    found[trip.pattern.stops[arrival.stop_index].stop_id].append((expected, arrival))

        return LiveRoute(
            [
                LiveBus(
                    trip_id, stamp, trip.headsign, trip.pattern.id, bus.position, bus.off_route,
                    _next_stop(
                        trip, _stamp_start(stamp), bus, predictions.get((trip_id, stamp)), now.timestamp()
                    ),
                    heading_at(self.shape(trip.pattern.shape_id), _along(bus)),
                )
                for (trip_id, stamp), bus in sorted(buses.items())
                if (trip := timetable.by_id.get(trip_id)) is not None
            ],
            {
                stop_id: _next_few([a for _, a in sorted(rows, key=lambda row: (row[0], row[1].trip_id))])
                for stop_id, rows in found.items()
            },
            self._unlisted_on(route),
        )

    def _unlisted_on(self, route: Route) -> int:
        assert self.catalogue is not None
        count = 0
        for bus in self._state.buses.values():
            ref = bus.position.ref
            if self._trip(ref) is None and (line := line_of(unwrap(ref.trip_id)[0])) is not None:
                count += self.catalogue.find(route_code(line)) is route
        return count

    def _buses_on(self, timetable: RouteTimetable) -> dict[TripKey, BusView]:
        buses: dict[TripKey, BusView] = {}
        for bus in self._state.buses.values():
            trip = self._trip(bus.position.ref)
            if trip is None or trip.trip_id not in timetable.by_id:
                continue
            key = (trip.trip_id, bus.position.ref.start_date)
            held = buses.get(key)
            if held is None or bus.position.reported_at > held.position.reported_at:
                buses[key] = bus
        return buses


def _next_few(arrivals: list[Arrival]) -> list[Arrival]:
    """Buses that won't stop are listed, but don't use up a place."""
    kept, stopping = [], 0
    for arrival in arrivals:
        kept.append(arrival)
        stopping += arrival.state not in NOT_STOPPING
        if stopping == ARRIVALS_PER_STOP:
            break
    return kept


def _arrivals(
    trip: TimetableTrip,
    stamp: str,
    day_start: float,
    bus: BusView | None,
    predicted: tuple[StopPrediction, ...] | None,
    cancelled: bool,
    now: float,
) -> list[tuple[float, Arrival]]:
    if day_start + trip.arr_s[0] > now + LOOKAHEAD_S and not predicted:
        return []
    if day_start + trip.arr_s[-1] < now and bus is None and not predicted:
        return []
    along = _along(bus)
    by_seq = {p.seq: p for p in predicted or ()}
    first_listed = min(by_seq, default=None)
    delays = delays_by_stop(trip, by_seq, day_start)
    overdue = not cancelled and bus is None and not predicted and now > day_start + trip.dep_s[0] + NOT_TRACKED_AFTER_S

    rows = []
    last = len(trip.seqs) - 1
    for i, seq in enumerate(trip.seqs):
        if along is not None and trip.pattern.stops[i].dist_m < along - AT_STOP_M:
            continue
        scheduled = day_start + trip.arr_s[i]
        prediction = by_seq.get(seq)
        if first_listed is not None and seq < first_listed:
            continue
        # Buses marked as skipping their last stop go there all the same.
        skipped = prediction is not None and prediction.skipped and i != last
        if prediction is not None and prediction.skipped:
            prediction = None
        at = (prediction.arrival or prediction.departure) if prediction is not None else None
        estimated = at is None and delays[i] is not None
        if estimated:
            at = scheduled + delays[i]
        expected = at if at is not None else scheduled
        if expected < now - (OVERDUE_S if along is not None else 0) or expected > now + LOOKAHEAD_S:
            continue

        window = None
        if cancelled:
            state = ArrivalState.CANCELLED
        elif skipped:
            state = ArrivalState.SKIPPED
        elif at is not None:
            state = ArrivalState.LIVE if bus is not None else ArrivalState.PREDICTED
            window = arrival_range(at, now)
        else:
            state = ArrivalState.NOT_TRACKED if overdue else ArrivalState.SCHEDULED
        earliest, latest = window or (None, None)
        rows.append(
            (
                expected,
                Arrival(
                    trip.trip_id, stamp, trip.headsign, trip.pattern.id, i, i == last, state,
                    estimated and state not in NOT_STOPPING, int(scheduled), earliest, latest,
                ),
            )
        )
    return rows


def delays_by_stop(trip: TimetableTrip, by_seq: dict[int, StopPrediction], day_start: float) -> list[float | None]:
    """Seconds late at each stop from the first one listed. The feed often
    leaves stops out, above all the later ones. Between two listed stops the
    delay moves evenly from one to the other; after the last it is carried on,
    as the GTFS-Realtime spec says to."""
    delays: list[float | None] = [None] * len(trip.seqs)
    known: int | None = None
    for i, seq in enumerate(trip.seqs):
        p = by_seq.get(seq)
        if p is None or p.skipped or p.arrival is None and p.departure is None:
            continue
        arriving = p.arrival - trip.arr_s[i] if p.arrival is not None else p.departure - trip.dep_s[i]
        leaving = p.departure - trip.dep_s[i] if p.departure is not None else arriving
        if known is not None:
            before = delays[known]
            for j in range(known + 1, i):
                delays[j] = before + (arriving - day_start - before) * (j - known) / (i - known)
        delays[i] = leaving - day_start
        known = i
    if known is not None:
        for j in range(known + 1, len(delays)):
            delays[j] = delays[known]
    return delays


def _along(bus: BusView | None) -> float | None:
    return None if bus is None or bus.off_route else bus.along_m


def heading_at(shape: Shape | None, along_m: float | None) -> float | None:
    if shape is None or along_m is None:
        return None
    last = len(shape.dist) - 1
    a = max(bisect_right(shape.dist, along_m - HEADING_SPAN_M) - 1, 0)
    b = min(bisect_left(shape.dist, along_m + HEADING_SPAN_M), last)
    north = shape.lat[b] - shape.lat[a]
    east = (shape.lon[b] - shape.lon[a]) * math.cos(math.radians(shape.lat[a]))
    return round(math.degrees(math.atan2(east, north)) % 360, 1) if north or east else None


def _next_stop(
    trip: TimetableTrip,
    day_start: float,
    bus: BusView,
    predicted: tuple[StopPrediction, ...] | None,
    now: float,
) -> int | None:
    along = _along(bus)
    if along is not None:
        return next((i for i, s in enumerate(trip.pattern.stops) if s.dist_m >= along - AT_STOP_M), None)
    delays = delays_by_stop(trip, {p.seq: p for p in predicted or ()}, day_start)
    return next((i for i, late in enumerate(delays) if late is not None and day_start + trip.dep_s[i] + late >= now), None)


@lru_cache(maxsize=8)
def _day_start(day: date) -> float:
    return service_day_start_utc(day).timestamp()


def _stamp_start(stamp: str) -> float:
    return _day_start(date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:])))
