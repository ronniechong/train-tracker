import math
from array import array
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from traintracker.bus.arrival_range import ERRORS_S, arrival_range
from traintracker.bus.feed import (
    LivePosition,
    StopPrediction,
    TripFeed,
    VehicleFeed,
    parse_trip_updates,
    parse_vehicle_positions,
)
from traintracker.bus.index import Shape
from traintracker.bus.live_route import ArrivalState, RouteView, _next_few, heading_at
from traintracker.bus.matcher import LiveTripRef, TripMatcher
from traintracker.bus.state import BusState
from traintracker.gtfs.gtfstime import service_day_start_utc

from .conftest import MONDAY

STAMP = "20261221"
DAY_START = service_day_start_utc(MONDAY)


class World:
    """One 580 trip, placed and predicted however a test needs."""

    def __init__(self, index):
        self.state = BusState(TripMatcher())
        self.state.set_indexes(index, None)
        self.view = RouteView(self.state)
        self.view.set_index(index)
        self.route = self.view.catalogue.find("580")
        trips = self.view.timetable(self.route, 0).trips_on(MONDAY)
        self.trip = sorted(trips, key=lambda t: t.arr_s[0])[10]
        self.ref = LiveTripRef(self.trip.trip_id, STAMP, _clock(self.trip.dep_s[0]))

    def at_stop(self, i, late_s=0):
        return DAY_START + timedelta(seconds=self.trip.arr_s[i] + late_s)

    def place(self, i, now):
        stop = self.trip.pattern.stops[i]
        ts = int(now.timestamp())
        position = LivePosition(self.ref, "BUS", stop.lat, stop.lon, None, ts - 20)
        assert self.state.apply_vehicle_positions(VehicleFeed(ts, [position]), now)

    def predict(self, now, late_s=0, ref=None, skip=(), start=0, only=None):
        stops = tuple(
            StopPrediction(
                seq, self.trip.pattern.stops[i].stop_id, int(self.at_stop(i, late_s if only is None else only[i]).timestamp()), None, i in skip
            )
            for i, seq in enumerate(self.trip.seqs) if i >= start and (only is None or i in only)
        )
        assert self.state.apply_trip_updates(TripFeed(int(now.timestamp()), {ref or self.ref: stops}), now)

    def live(self, now):
        return self.view.live(self.route, 0, now)

    def arrivals(self, now):
        found = self.live(now).arrivals
        return {a.stop_index: a for rows in found.values() for a in rows if a.trip_id == self.trip.trip_id}


def _clock(s):
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


@pytest.fixture
def world(index):
    return World(index)


def test_a_tracked_bus_gives_live_ranges_for_stops_ahead_only(world):
    now = world.at_stop(5, late_s=60)
    world.predict(now, late_s=120)
    world.place(5, now)
    arrivals = world.arrivals(now)
    assert min(arrivals) == 5
    assert arrivals[6].state is ArrivalState.LIVE
    assert arrivals[6].earliest < arrivals[6].latest
    (bus,) = world.live(now).buses
    assert bus.next_stop_index == 5
    here, ahead = world.trip.pattern.stops[5], world.trip.pattern.stops[6]
    toward = math.degrees(math.atan2((ahead.lon - here.lon) * math.cos(math.radians(here.lat)), ahead.lat - here.lat))
    assert abs((bus.heading - toward + 180) % 360 - 180) < 90


def test_heading_follows_the_line_out_and_back():
    # 1 km north, then back the same way.
    line = Shape(array("d", [-38.0, -37.991, -38.0]), array("d", [145.0] * 3), array("d", [0, 1000, 2000]))
    assert heading_at(line, 500) == 0
    assert heading_at(line, 1500) == 180
    assert heading_at(line, 0) == 0 and heading_at(line, 2000) == 180
    assert heading_at(line, None) is None and heading_at(None, 5) is None


def test_a_late_bus_is_still_expected_after_its_predicted_time(world):
    now = world.at_stop(6, late_s=120)
    world.predict(now)
    world.place(3, now)
    overdue = world.arrivals(now)[6]
    assert overdue.state is ArrivalState.LIVE
    assert overdue.earliest >= int(now.timestamp()) // 60 * 60
    assert overdue.latest > now.timestamp()


def test_without_a_position_predictions_in_the_past_are_dropped(world):
    now = world.at_stop(6, late_s=30)
    world.predict(now)
    arrivals = world.arrivals(now)
    assert min(arrivals) == 7
    assert {a.state for a in arrivals.values()} == {ArrivalState.PREDICTED}


def test_a_trip_with_no_data_is_scheduled_then_not_tracked(world):
    before = world.at_stop(0, late_s=-600)
    assert {a.state for a in world.arrivals(before).values()} == {ArrivalState.SCHEDULED}
    after = world.at_stop(0, late_s=400)
    late = world.arrivals(after)
    assert late and {a.state for a in late.values()} == {ArrivalState.NOT_TRACKED}
    assert all(a.earliest is None for a in late.values())


def test_old_predictions_are_not_used_once_the_feed_stops(world):
    now = world.at_stop(0, late_s=-900)
    world.predict(now)
    assert world.arrivals(now)[0].state is ArrivalState.PREDICTED
    assert world.arrivals(now + timedelta(seconds=301))[0].state is ArrivalState.SCHEDULED


def test_positions_and_predictions_join_when_ids_are_spelled_differently(world):
    now = world.at_stop(5)
    wrapped = LiveTripRef(f"vic:42580:_:H:aus._580_{world.trip.trip_id}_{STAMP}", STAMP, world.ref.start_time)
    world.predict(now, ref=wrapped)
    world.place(4, now)
    assert world.arrivals(now)[8].state is ArrivalState.LIVE


def test_cancelled_trips_and_skipped_stops(world):
    now = world.at_stop(0, late_s=-300)
    world.predict(now, skip={4})
    arrivals = world.arrivals(now)
    assert arrivals[4].state is ArrivalState.SKIPPED and arrivals[4].earliest is None
    assert not arrivals[4].estimated and arrivals[5].state is ArrivalState.PREDICTED
    later = now + timedelta(seconds=30)
    feed = TripFeed(int(later.timestamp()), {}, frozenset({world.ref}))
    world.state.apply_trip_updates(feed, later)
    cancelled = world.arrivals(later)
    assert cancelled and {a.state for a in cancelled.values()} == {ArrivalState.CANCELLED}
    assert all(a.earliest is None for a in cancelled.values())


def test_a_skipped_last_stop_is_still_expected(world):
    last = len(world.trip.seqs) - 1
    now = world.at_stop(last, late_s=-600)
    world.predict(now, only={**{i: 120 for i in range(last)}, last: 0}, skip={last})
    end = world.arrivals(now)[last]
    assert end.state is ArrivalState.PREDICTED and end.estimated and end.last_stop
    expected = world.at_stop(last, 120).timestamp()
    assert (end.earliest, end.latest) == arrival_range(expected, now.timestamp())


def test_buses_that_do_not_stop_never_hide_ones_that_do(world):
    row = world.arrivals(world.at_stop(0, late_s=-300))[4]
    skipped, cancelled = (replace(row, state=s) for s in (ArrivalState.SKIPPED, ArrivalState.CANCELLED))
    assert _next_few([skipped, row, cancelled, row, row, row]) == [skipped, row, cancelled, row, row]


def test_stops_the_feed_leaves_out_use_the_delay_around_them(world):
    now = world.at_stop(0, late_s=-60)
    world.predict(now, only={2: 60, 4: 180})
    arrivals = world.arrivals(now)
    assert min(arrivals) == 2
    assert not arrivals[2].estimated and not arrivals[4].estimated
    for i, late in ((3, 120), (5, 180), (6, 180)):
        arrival = arrivals[i]
        assert arrival.estimated and arrival.state is ArrivalState.PREDICTED
        expected = world.at_stop(i, late).timestamp()
        assert (arrival.earliest, arrival.latest) == arrival_range(expected, now.timestamp())


def test_stops_get_the_next_three_within_the_window(world):
    now = DAY_START + timedelta(hours=12)
    limit = now.timestamp() + 90 * 60
    found = world.live(now).arrivals
    assert found
    for rows in found.values():
        times = [a.scheduled_at for a in rows]
        assert len(rows) <= 3 and times == sorted(times)
        assert all(now.timestamp() <= t <= limit for t in times)


def test_trips_past_midnight_come_from_the_day_before(world):
    timetable = world.view.timetable(world.route, 0)
    midnight = DAY_START + timedelta(hours=24)
    late = [t for t in timetable.trips_on(MONDAY) if t.arr_s[-1] > 24 * 3600]
    found = world.live(midnight + timedelta(minutes=1)).arrivals
    assert bool(late) == bool(found)
    assert all(a.service_date == STAMP for rows in found.values() for a in rows)


def test_real_polls_give_buses_on_their_own_direction(index, polls):
    state = BusState(TripMatcher())
    state.set_indexes(index, None)
    view = RouteView(state)
    view.set_index(index)
    for feed, at, payload in polls:
        if feed == "trip-updates":
            state.apply_trip_updates(parse_trip_updates(payload), at)
        else:
            state.apply_vehicle_positions(parse_vehicle_positions(payload), at)
    now = max(at for _, at, _ in polls)
    shown, states = 0, set()
    for route in view.catalogue.routes:
        for direction in route.directions:
            live = view.live(route, direction.id, now)
            shown += len(live.buses)
            states |= {a.state for rows in live.arrivals.values() for a in rows}
            assert all(index.trip(b.trip_id).direction == direction.id for b in live.buses)
    assert shown == len(state.buses)
    assert ArrivalState.LIVE in states


def test_range_is_rounded_outward_and_only_given_where_measured():
    now = 1_800_000_000.0
    for ahead, low, high in ERRORS_S:
        earliest, latest = arrival_range(now + ahead, now)
        assert earliest <= max(now + ahead + low, now) and latest >= now + ahead + high
        assert earliest % 60 == latest % 60 == 0
        assert latest - earliest <= high - low + 120
    assert arrival_range(now + 1201, now) is None


def test_range_never_starts_before_the_current_minute():
    now = datetime(2026, 12, 21, 1, 0, 30, tzinfo=timezone.utc).timestamp()
    earliest, latest = arrival_range(now - 250, now)
    assert earliest == now - 30 and latest > now
