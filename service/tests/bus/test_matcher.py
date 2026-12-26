import dataclasses

import pytest

from traintracker.bus.matcher import LiveTripRef, MatchMethod, TripMatcher, match_trip, unwrap

DATE = "20261221"


def _clock(seconds):
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


@pytest.fixture
def trip(index):
    return index.trip("14-305--1-MF25-305029")


@pytest.mark.parametrize(
    ("live", "bare", "direction"),
    [
        ("42-580--1-Sat6-118", "42-580--1-Sat6-118", None),
        ("vic:14200:_:H:aus._200_14-200--1-MF37-200004_20261221", "14-200--1-MF37-200004", 0),
        ("vic279:_:R:aus._279_14-279--1-MF25-279077_20261221", "14-279--1-MF25-279077", 1),
        ("vic:garbage", "vic:garbage", None),
    ],
)
def test_unwrap(live, bare, direction):
    assert unwrap(live) == (bare, direction)


def test_exact(index, trip):
    match = match_trip(LiveTripRef(trip.trip_id, DATE, _clock(trip.start_s)), index, None)
    assert (match.method, match.trip) == (MatchMethod.EXACT, trip)


def test_unwrapped(index, trip):
    ref = LiveTripRef(f"vic:42580:_:H:aus._580_{trip.trip_id}_{DATE}", DATE, _clock(trip.start_s))
    assert match_trip(ref, index, None).method is MatchMethod.UNWRAPPED


def test_previous_index_covers_ids_the_new_publish_dropped(index, trip):
    match = match_trip(LiveTripRef(trip.trip_id, DATE, _clock(trip.start_s)), None, index)
    assert (match.method, match.trip) == (MatchMethod.PREVIOUS_INDEX, trip)


def test_trip_number_survives_a_changed_timetable_part(index, trip):
    ref = LiveTripRef("vic:14305:_:R:aus._305_14-305--1-MF37-305029_20261221", DATE, _clock(trip.start_s))
    match = match_trip(ref, index, None)
    assert (match.method, match.trip) == (MatchMethod.TRIP_NUMBER, trip)


def test_a_missing_trip_is_not_paired_with_its_neighbour(index, trip):
    # Seen live: 305027 isn't in the timetable, 305029 leaves within minutes.
    ref = LiveTripRef("vic:14305:_:R:aus._305_14-305--1-MF37-305027_20261221", DATE, "08:46:00")
    assert abs(trip.start_s - (8 * 3600 + 46 * 60)) <= 300
    assert match_trip(ref, index, None).method is MatchMethod.UNMATCHED


@pytest.mark.parametrize(
    ("number", "way", "offset"), [("305031", "R", 0), ("305029", "H", 0), ("305029", "R", 60)]
)
def test_trip_number_needs_number_direction_and_start_to_agree(index, trip, number, way, offset):
    ref = LiveTripRef(
        f"vic:14305:_:{way}:aus._305_14-305--1-MF37-{number}_{DATE}", DATE, _clock(trip.start_s + offset)
    )
    assert match_trip(ref, index, None).method is MatchMethod.UNMATCHED


@pytest.mark.parametrize("field", ["start_date", "start_time"])
def test_malformed_descriptors_are_unmatched(index, trip, field):
    ref = LiveTripRef("14-305--1-MF37-305029", DATE, _clock(trip.start_s))
    assert match_trip(ref, index, None).method is MatchMethod.TRIP_NUMBER
    assert match_trip(dataclasses.replace(ref, **{field: "bad"}), index, None).method is MatchMethod.UNMATCHED


def test_unmatched_trips_are_retried_with_a_new_index(index, trip):
    matcher = TripMatcher()
    ref = LiveTripRef(trip.trip_id, DATE, _clock(trip.start_s))
    assert matcher.match(ref).method is MatchMethod.UNMATCHED
    matcher.set_indexes(index, None)
    assert matcher.match(ref).method is MatchMethod.EXACT
