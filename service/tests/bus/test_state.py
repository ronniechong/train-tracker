from array import array
from datetime import datetime, timedelta, timezone

import pytest
from google.transit import gtfs_realtime_pb2

from traintracker.bus.feed import (
    LivePosition,
    StopPrediction,
    TripFeed,
    VehicleFeed,
    parse_trip_updates,
    parse_vehicle_positions,
)
from traintracker.bus.geometry import project
from traintracker.bus.index import BusIndex, Shape
from traintracker.bus.matcher import LiveTripRef, TripMatcher
from traintracker.bus.state import BusState

NOW = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)
T = int(NOW.timestamp())
REF = LiveTripRef("x--1", "20261221", "08:00:00")
NEXT_REF = LiveTripRef("x--2", "20261221", "08:30:00")


def _position(ref=REF, reported_at=T - 30, vehicle="BUS1"):
    return LivePosition(ref, vehicle, -37.8, 145.0, None, reported_at)


@pytest.fixture
def state():
    return BusState(TripMatcher())


def _ends(at):
    return TripFeed(T, {REF: (StopPrediction(9, "s", at, None),)})


def test_a_bus_on_its_finished_and_next_trip_is_shown_once(state):
    old, new = _position(reported_at=T - 100), _position(NEXT_REF, T - 20)
    state.apply_vehicle_positions(VehicleFeed(T, [new, old]), NOW)
    assert [b.position for b in state.buses.values()] == [new]


def test_equal_timestamps_prefer_the_later_trip(state):
    state.apply_vehicle_positions(VehicleFeed(T, [_position(NEXT_REF), _position()]), NOW)
    assert state.buses["BUS1"].position.ref == NEXT_REF


def test_older_headers_are_ignored(state):
    assert state.apply_vehicle_positions(VehicleFeed(T, [_position()]), NOW)
    assert not state.apply_vehicle_positions(VehicleFeed(T - 1, []), NOW)
    assert not state.apply_vehicle_positions(VehicleFeed(T, []), NOW)
    assert len(state.buses) == 1


def test_a_header_from_the_future_cannot_block_later_polls(state):
    assert not state.apply_vehicle_positions(VehicleFeed(T + 9999, []), NOW)
    assert state.apply_vehicle_positions(VehicleFeed(T, [_position()]), NOW)


def test_finished_trips_are_dropped_but_late_ones_kept(state):
    quiet = _position(reported_at=T - 200)
    state.apply_trip_updates(_ends(T - 60), NOW)
    state.apply_vehicle_positions(VehicleFeed(T, [quiet]), NOW)
    assert not state.buses

    late = BusState(TripMatcher())
    late.apply_trip_updates(_ends(T + 60), NOW)
    late.apply_vehicle_positions(VehicleFeed(T, [quiet]), NOW)
    assert late.buses


def test_buses_expire_when_the_feed_stops(state):
    state.apply_vehicle_positions(VehicleFeed(T, [_position()]), NOW)
    state.expire(NOW + timedelta(seconds=240))
    assert state.buses
    state.expire(NOW + timedelta(seconds=300))
    assert not state.buses


def test_real_polls_resolve_to_routes(index, polls):
    matcher = TripMatcher()
    state = BusState(matcher)
    state.set_indexes(index, None)
    for feed, at, payload in polls:
        if feed == "trip-updates":
            state.apply_trip_updates(parse_trip_updates(payload), at)
        else:
            state.apply_vehicle_positions(parse_vehicle_positions(payload), at)
    buses = list(state.buses.values())
    assert buses and state.predictions
    assert all(b.match.trip for b in buses)
    assert {b.match.trip.route_name for b in buses} <= {"200", "305", "580"}
    on_route = [b for b in buses if not b.off_route]
    assert len(on_route) >= len(buses) / 2
    assert all(b.along_m >= 0 for b in buses)


def test_swapping_indexes_leaves_no_reference_to_the_closed_one(index_path, polls):
    old, new = BusIndex(index_path), BusIndex(index_path)
    state = BusState(TripMatcher())
    state.set_indexes(old, None)
    _, at, payload = next(p for p in polls if p[0] == "vehicle-positions")
    state.apply_vehicle_positions(parse_vehicle_positions(payload), at)
    state.set_indexes(new, None)
    old.close()
    assert state.buses
    assert all(b.match.index is new for b in state.buses.values())
    new.close()


def test_missing_predictions_are_none_not_zero(polls):
    feeds = [parse_trip_updates(p) for f, _, p in polls if f == "trip-updates"]
    stops = [s for feed in feeds for trip in feed.predictions.values() for s in trip]
    assert stops
    assert all(s.arrival is None or s.arrival > 1_700_000_000 for s in stops)


def _out_and_back():
    # 1km east along a road, then back the same way.
    step = 0.01135
    return Shape(array("d", [-37.8] * 3), array("d", [145.0, 145.0 + step, 145.0]), array("d", [0, 1000, 2000]))


def test_project_measures_distance_off_and_along():
    off, along = project(_out_and_back(), -37.801, 145.005675)
    assert off == pytest.approx(111, abs=2)
    assert along == pytest.approx(500, abs=5)


def test_project_uses_the_previous_distance_where_a_route_doubles_back():
    assert project(_out_and_back(), -37.8, 145.005675, near_m=400)[1] == pytest.approx(500, abs=5)
    assert project(_out_and_back(), -37.8, 145.005675, near_m=1400)[1] == pytest.approx(1500, abs=5)


def test_positions_without_a_timestamp_or_vehicle_are_skipped():
    message = gtfs_realtime_pb2.FeedMessage()
    message.header.gtfs_realtime_version = "2.0"
    entity = message.entity.add(id="1")
    entity.vehicle.trip.trip_id = "x"
    entity.vehicle.position.latitude = 1
    entity.vehicle.position.longitude = 1
    assert parse_vehicle_positions(message.SerializeToString()).positions == []

