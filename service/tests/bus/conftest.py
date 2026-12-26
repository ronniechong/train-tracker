"""Real feed and timetable data for three lines, Monday 2026-12-21
08:00-08:12 Melbourne time, cut from a capture of the live API."""

import gzip
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from google.protobuf.json_format import ParseDict
from google.transit import gtfs_realtime_pb2

from traintracker.bus.index import BusIndex
from traintracker.bus.index_build import build_index

FIXTURES = Path(__file__).parent.parent / "fixtures" / "bus"
STATIC_ZIP = FIXTURES / "bus_static.zip"
MONDAY = date(2026, 12, 21)


@pytest.fixture(scope="session")
def index_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("bus") / "bus-index-20261221T000000Z.db"
    build_index(STATIC_ZIP, path, [MONDAY], "etag")
    return path


@pytest.fixture
def index(index_path):
    opened = BusIndex(index_path)
    yield opened
    opened.close()


@pytest.fixture(scope="session")
def polls():
    """(feed, fetched_at, payload) in fetch order."""
    with gzip.open(FIXTURES / "bus_feeds.json.gz") as fh:
        records = json.load(fh)
    return [
        (
            r["feed"],
            datetime.fromisoformat(r["fetched_at"]),
            ParseDict(r["message"], gtfs_realtime_pb2.FeedMessage()).SerializeToString(),
        )
        for r in records
    ]
