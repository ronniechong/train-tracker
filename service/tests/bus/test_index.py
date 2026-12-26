import json
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest

from traintracker.bus import index_build
from traintracker.bus.index import BusIndex, index_files, line_of
from traintracker.bus.index_build import IndexBuildError, build_index, check_index, refresh

from .conftest import MONDAY, STATIC_ZIP

NOW = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)  # Monday 08:00 local


def _any_trip(index, line="42-580"):
    (trip_id,) = index._db.execute("SELECT trip_id FROM trip WHERE line = ? ORDER BY start_s", (line,)).fetchone()
    return index.trip(trip_id)


def test_line_of():
    assert line_of("42-580--1-Sat6-118") == "42-580"
    assert line_of("nonsense") is None


def test_trip_lookup_has_direction_destination_and_ordered_stops(index):
    trip = _any_trip(index)
    assert index.trip(trip.trip_id) == trip
    assert trip.route_name == "580"
    assert trip.direction in (0, 1)
    assert trip.headsign
    stops = index.stop_times(trip.trip_id)
    assert [s.seq for s in stops] == sorted(s.seq for s in stops)
    assert (stops[0].dep_s, stops[-1].arr_s) == (trip.start_s, trip.end_s)
    assert index.shape(trip.shape_id) is not None


def test_unknown_ids_return_nothing(index):
    assert index.trip("nope") is None
    assert index.stop_times("nope") == []
    assert index.shape("nope") is None


def test_departures_are_only_found_on_days_they_run(index):
    trip = _any_trip(index)
    assert trip in index.trips_starting_at(trip.line, MONDAY, trip.start_s)
    assert index.trips_starting_at(trip.line, MONDAY + timedelta(days=1), trip.start_s) == []


def test_feed_ids_cannot_inject_sql(index):
    assert index.trip("x' OR '1'='1") is None


def test_index_only_holds_services_in_the_window(tmp_path):
    path = tmp_path / "empty.db"
    build_index(STATIC_ZIP, path, [date(2020, 1, 1)])
    with pytest.raises(IndexBuildError):
        check_index(path, date(2020, 1, 1), min_trips=0)


def _fake_portal(monkeypatch, tmp_path, etag="v1", source=STATIC_ZIP):
    downloads = []

    def download(url, dest):
        downloads.append(url)
        with zipfile.ZipFile(dest, "w") as outer:
            outer.write(source, "4/google_transit.zip")

    monkeypatch.setattr(index_build, "static_gtfs_url", lambda: "https://portal.example/gtfs.zip")
    monkeypatch.setattr(index_build, "fetch_etag", lambda url: etag)
    monkeypatch.setattr(index_build, "_download", download)
    return downloads


def test_refresh_downloads_once_but_rebuilds_as_the_window_moves(monkeypatch, tmp_path):
    downloads = _fake_portal(monkeypatch, tmp_path)
    first = refresh(tmp_path, NOW, min_trips=1)
    second = refresh(tmp_path, NOW + timedelta(hours=1), min_trips=1)
    assert len(downloads) == 1
    assert index_files(tmp_path / "index") == [second, first]
    assert not (tmp_path / "work").exists()


def test_refresh_keeps_two_indexes_and_one_source(monkeypatch, tmp_path):
    for hour in range(4):
        _fake_portal(monkeypatch, tmp_path, etag=f"v{hour}")
        refresh(tmp_path, NOW + timedelta(hours=hour), min_trips=1)
    assert len(index_files(tmp_path / "index")) == 2
    assert len(list((tmp_path / "gtfs").glob("metro-bus-*.zip"))) == 1


def test_a_bad_publish_leaves_the_working_index_in_place(monkeypatch, tmp_path):
    _fake_portal(monkeypatch, tmp_path)
    good = refresh(tmp_path, NOW, min_trips=1)
    _fake_portal(monkeypatch, tmp_path, etag="v2")
    with pytest.raises(IndexBuildError):
        refresh(tmp_path, NOW + timedelta(hours=1), min_trips=10_000_000)
    assert index_files(tmp_path / "index") == [good]
    # The bad version isn't recorded, so the next run fetches again.
    assert json.loads((tmp_path / "gtfs" / "source.json").read_text())["etag"] == "v1"
    BusIndex(good).close()
