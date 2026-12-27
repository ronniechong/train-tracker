import sqlite3

from traintracker.bus.catalogue import Catalogue
from traintracker.bus.index import BusIndex, StopRow
from traintracker.bus.stops import describe, near_station

BOX_HILL = (-37.8193, 145.1215)


def _row(stop_id, name="Interchange/Main St", lat=-37.0, routes=("1-10-a",), bay=""):
    return StopRow(stop_id, name, lat, 143.0, bay, "", routes)


def test_bays_of_one_interchange_count_together_but_distant_namesakes_do_not():
    codes = {"1-10-a": "10", "1-11-a": "11", "1-12-a": "12"}
    rows = [_row("a", bay="Bay A"), _row("b", lat=-37.001, routes=("1-11-a",)), _row("far", lat=-37.1, routes=("1-12-a",))]
    found = describe(rows, codes)
    assert found["a"].routes == ("10",)
    assert found["a"].place_routes == ("10", "11")
    assert found["far"].place_routes == ("12",)
    assert (found["a"].bay, found["b"].bay) == ("Bay A", None)


def test_near_station_uses_distance_not_the_name():
    assert near_station(*BOX_HILL) == "Box Hill"
    assert near_station(BOX_HILL[0] + 0.01, BOX_HILL[1]) is None
    assert near_station(0, 0) is None


def test_every_stop_on_a_real_route_is_described(index):
    catalogue = Catalogue(index)
    stops = {s.stop_id for t in catalogue.timetable(catalogue.find("200"), 0).by_id.values() for s in t.pattern.stops}
    assert stops and all("200" in catalogue.stops[s].routes for s in stops)
    assert all(info.url is None or "?" not in info.url for info in catalogue.stops.values())


def test_an_index_without_the_stop_tables_still_works(index_path, tmp_path):
    old = tmp_path / "bus-index-old.db"
    old.write_bytes(index_path.read_bytes())
    db = sqlite3.connect(old)
    db.executescript("DROP TABLE stop_info; DROP TABLE stop_route;")
    db.close()
    index = BusIndex(old)
    catalogue = Catalogue(index)
    assert catalogue.stops == {} and catalogue.find("580")
    index.close()
