"""Live bus state, in memory only: the newest position per vehicle, and the
latest predictions per trip."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache

from ..gtfs.gtfstime import service_day_start_utc
from .feed import LivePosition, StopPrediction, TripFeed, VehicleFeed
from .geometry import project
from .index import BusIndex, Shape
from .matcher import LiveTripRef, Match, TripMatcher

# The feed keeps listing a trip for ~13 minutes after it ends, with the
# position frozen. During a trip only 0.1% of positions are over 2 min old.
MAX_POSITION_AGE_S = 300
MAX_POSITION_AGE_AFTER_END_S = 120
OFF_ROUTE_M = 100.0
MAX_CLOCK_SKEW_S = 120
SHAPE_CACHE_SIZE = 1000


@dataclass(frozen=True, slots=True)
class BusView:
    position: LivePosition
    match: Match
    off_route: bool | None
    # Metres travelled along the route line. None when unmatched.
    along_m: float | None


class BusState:
    def __init__(self, matcher: TripMatcher):
        self._matcher = matcher
        self._vehicle_header = 0
        self._trip_header = 0
        self._buses: dict[str, BusView] = {}
        self._predictions: dict[LiveTripRef, tuple[StopPrediction, ...]] = {}
        self._cancelled: frozenset[LiveTripRef] = frozenset()
        self._shape = lru_cache(maxsize=SHAPE_CACHE_SIZE)(self._load_shape)

    @property
    def buses(self) -> dict[str, BusView]:
        return self._buses

    @property
    def predictions(self) -> dict[LiveTripRef, tuple[StopPrediction, ...]]:
        return self._predictions

    @property
    def cancelled(self) -> frozenset[LiveTripRef]:
        return self._cancelled

    @property
    def vehicle_header(self) -> int:
        return self._vehicle_header

    @property
    def trip_header(self) -> int:
        return self._trip_header

    def match(self, ref: LiveTripRef) -> Match:
        return self._matcher.match(ref)

    def set_indexes(self, current: BusIndex | None, previous: BusIndex | None) -> None:
        self._matcher.set_indexes(current, previous)
        self._shape.cache_clear()
        # Rebuilt from scratch: existing matches point at an index about to close.
        self._buses = {vehicle: self._view(bus.position, None) for vehicle, bus in self._buses.items()}

    def apply_trip_updates(self, feed: TripFeed, now: datetime) -> bool:
        if not self._accept(feed.header_ts, self._trip_header, now):
            return False
        self._trip_header = feed.header_ts
        self._predictions = feed.predictions
        self._cancelled = feed.cancelled
        return True

    def apply_vehicle_positions(self, feed: VehicleFeed, now: datetime) -> bool:
        """False when the poll was ignored for being older than the last one
        (the upstream serves from more than one cache)."""
        if not self._accept(feed.header_ts, self._vehicle_header, now):
            return False
        self._vehicle_header = feed.header_ts
        newest: dict[str, LivePosition] = {}
        for position in feed.positions:
            held = newest.get(position.vehicle_id)
            if held is None or _recency(position) > _recency(held):
                newest[position.vehicle_id] = position
        self._buses = {
            vehicle: self._view(position, self._buses.get(vehicle))
            for vehicle, position in newest.items()
            if self._is_running(position, now)
        }
        return True

    def expire(self, now: datetime) -> None:
        """Drops stale buses even when the feed has stopped updating."""
        self._buses = {v: b for v, b in self._buses.items() if self._is_running(b.position, now)}

    @staticmethod
    def _accept(header_ts: int, last_ts: int, now: datetime) -> bool:
        return last_ts < header_ts <= now.timestamp() + MAX_CLOCK_SKEW_S

    def _is_running(self, position: LivePosition, now: datetime) -> bool:
        age = now.timestamp() - position.reported_at
        if age <= MAX_POSITION_AGE_AFTER_END_S:
            return True
        if age > MAX_POSITION_AGE_S:
            return False
        end = self._trip_end(position.ref)
        return end is None or now.timestamp() <= end

    def _trip_end(self, ref: LiveTripRef) -> float | None:
        predicted = self._predictions.get(ref)
        if predicted:
            last = predicted[-1]
            return last.arrival or last.departure
        trip = self._matcher.match(ref).trip
        if trip is None:
            return None
        return _service_day_start(ref.start_date) + trip.end_s

    def _view(self, position: LivePosition, held: BusView | None) -> BusView:
        match = self._matcher.match(position.ref)
        if match.trip is None or match.index is None:
            return BusView(position, match, None, None)
        same_trip = held is not None and held.position.ref == position.ref
        if same_trip and held.position == position and held.along_m is not None:
            return held
        shape = self._shape(match.index, match.trip.shape_id)
        if shape is None:
            return BusView(position, match, None, None)
        off, along = project(shape, position.lat, position.lon, held.along_m if same_trip else None)
        return BusView(position, match, off > OFF_ROUTE_M, along)

    @staticmethod
    def _load_shape(index: BusIndex, shape_id: str) -> Shape | None:
        return index.shape(shape_id)


def _recency(position: LivePosition) -> tuple[int, str, str]:
    # A vehicle can be listed on its finished trip and its next one at once.
    return position.reported_at, position.ref.start_date, position.ref.start_time


@lru_cache(maxsize=8)
def _service_day_start(start_date: str) -> float:
    day = date(int(start_date[:4]), int(start_date[4:6]), int(start_date[6:8]))
    return service_day_start_utc(day).timestamp()
