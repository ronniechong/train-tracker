from collections import Counter

from traintracker.bus.catalogue import Catalogue, _group, route_code
from traintracker.bus.index import PatternSample

from .conftest import MONDAY


def _sample(route_id, stops, trips=1):
    return PatternSample(route_id, 0, trips, {"Town": trips}, tuple(stops))


def _grouped(records):
    names = {route_id: (number, "") for route_id, number, _ in records}
    samples = {route_id: [_sample(route_id, stops)] for route_id, _, stops in records}
    return Counter(frozenset(g) for g in _group(names, samples))


def test_one_number_in_two_towns_is_two_routes():
    assert _grouped([("58-G22-aus-1", "22", [1, 2]), ("59-22B-aus-1", "22", [8, 9])]) == Counter(
        [frozenset({"58-G22-aus-1"}), frozenset({"59-22B-aus-1"})]
    )


def test_records_sharing_a_number_and_a_stop_are_one_route():
    assert _grouped([("1-677-a", "677", [1, 2]), ("2-67A-a", "677", [2, 3])]) == Counter(
        [frozenset({"1-677-a", "2-67A-a"})]
    )


def test_a_record_can_join_two_groups_already_formed():
    assert _grouped([("1-A-a", "7", [1]), ("1-B-a", "7", [9]), ("1-C-a", "7", [1, 9])]) == Counter(
        [frozenset({"1-A-a", "1-B-a", "1-C-a"})]
    )


def test_different_numbers_stay_apart_at_a_shared_stop_and_unnumbered_routes_never_merge():
    records = [("1-10-a", "10", [1]), ("1-11-a", "11", [1]), ("1-W1-a", "", [1]), ("1-W2-a", "", [1])]
    assert len(_grouped(records)) == 4


def test_route_code():
    assert route_code("58-G22-aus-1") == "G22"
    assert route_code("odd") == "odd"


def test_real_routes_and_directions(index):
    catalogue = Catalogue(index)
    assert [r.id for r in catalogue.routes] == ["200", "305", "580"]
    assert all([d.id for d in r.directions] == [0, 1] for r in catalogue.routes)
    assert catalogue.find("999") is None


def test_patterns_cover_every_trip_and_are_ordered_by_todays_trips(index):
    catalogue = Catalogue(index)
    route = catalogue.find("305")
    timetable = catalogue.timetable(route, 1)
    patterns = timetable.patterns(MONDAY)
    counts = [trips for _, trips, _ in patterns]
    assert counts == sorted(counts, reverse=True)
    assert sum(counts) == len(timetable.trips_on(MONDAY)) == 56
    for trip in timetable.by_id.values():
        assert len(trip.seqs) == len(trip.pattern.stops)
        assert [s.stop_id for s in trip.pattern.stops] == [s.stop_id for s in index.stop_times(trip.trip_id)]
