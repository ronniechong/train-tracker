"""Reads bus feed payloads straight from protobuf messages. A peak trip
updates payload is ~3.5MB, and `poller.decode` would expand all of it into
dicts on every poll."""

from __future__ import annotations

from dataclasses import dataclass

from google.transit import gtfs_realtime_pb2

from .matcher import LiveTripRef


@dataclass(frozen=True, slots=True)
class LivePosition:
    ref: LiveTripRef
    vehicle_id: str
    lat: float
    lon: float
    bearing: float | None
    reported_at: int


@dataclass(frozen=True, slots=True)
class StopPrediction:
    seq: int
    stop_id: str
    # Epoch seconds. None when the feed gives no arrival, as at a trip's origin.
    arrival: int | None
    departure: int | None
    skipped: bool = False


@dataclass(frozen=True, slots=True)
class VehicleFeed:
    header_ts: int
    positions: list[LivePosition]


@dataclass(frozen=True, slots=True)
class TripFeed:
    header_ts: int
    predictions: dict[LiveTripRef, tuple[StopPrediction, ...]]
    cancelled: frozenset[LiveTripRef] = frozenset()


_TRIP = gtfs_realtime_pb2.TripDescriptor
_CANCELLED = {_TRIP.CANCELED, _TRIP.DELETED}
_SKIPPED = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.SKIPPED


def _message(payload: bytes) -> gtfs_realtime_pb2.FeedMessage:
    message = gtfs_realtime_pb2.FeedMessage()
    message.ParseFromString(payload)
    return message


def _ref(trip) -> LiveTripRef:
    return LiveTripRef(trip.trip_id, trip.start_date, trip.start_time)


def parse_vehicle_positions(payload: bytes) -> VehicleFeed:
    message = _message(payload)
    positions = []
    for entity in message.entity:
        if not entity.HasField("vehicle"):
            continue
        vehicle = entity.vehicle
        if not (vehicle.trip.trip_id and vehicle.vehicle.id and vehicle.timestamp and vehicle.HasField("position")):
            continue
        position = vehicle.position
        positions.append(
            LivePosition(
                ref=_ref(vehicle.trip),
                vehicle_id=vehicle.vehicle.id,
                lat=position.latitude,
                lon=position.longitude,
                bearing=position.bearing if position.HasField("bearing") else None,
                reported_at=vehicle.timestamp,
            )
        )
    return VehicleFeed(message.header.timestamp, positions)


def parse_trip_updates(payload: bytes) -> TripFeed:
    message = _message(payload)
    predictions = {}
    cancelled = set()
    for entity in message.entity:
        if not entity.HasField("trip_update") or not entity.trip_update.trip.trip_id:
            continue
        if entity.trip_update.trip.schedule_relationship in _CANCELLED:
            cancelled.add(_ref(entity.trip_update.trip))
            continue
        predictions[_ref(entity.trip_update.trip)] = tuple(
            StopPrediction(
                seq=update.stop_sequence,
                stop_id=update.stop_id,
                arrival=update.arrival.time if update.HasField("arrival") and update.arrival.time else None,
                departure=update.departure.time if update.HasField("departure") and update.departure.time else None,
                skipped=update.schedule_relationship == _SKIPPED,
            )
            for update in entity.trip_update.stop_time_update
        )
    return TripFeed(message.header.timestamp, predictions, frozenset(cancelled))
