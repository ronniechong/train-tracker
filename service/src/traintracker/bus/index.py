"""On-disk bus timetable: read side.

The bus timetable is several times the size of a rail one, so unlike
`PinnedScheduleCache` it is never loaded into memory. `index_build.py` writes
a SQLite file covering a short window of service days; this module answers
lookups against it.
"""

from __future__ import annotations

import sqlite3
from array import array
from dataclasses import dataclass
from datetime import date
from pathlib import Path

INDEX_GLOB = "bus-index-*.db"
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE service_day (date TEXT, service_id TEXT, PRIMARY KEY (date, service_id)) WITHOUT ROWID;
CREATE TABLE route (route_id TEXT PRIMARY KEY, short_name TEXT, long_name TEXT) WITHOUT ROWID;
CREATE TABLE stop (n INTEGER PRIMARY KEY, stop_id TEXT UNIQUE, name TEXT, lat REAL, lon REAL);
CREATE TABLE trip (
    n INTEGER PRIMARY KEY, trip_id TEXT UNIQUE, line TEXT, service_id TEXT, route_id TEXT,
    direction INTEGER, headsign TEXT, shape_id TEXT, start_s INTEGER, end_s INTEGER
);
CREATE TABLE stop_time (
    trip INTEGER, seq INTEGER, stop INTEGER, arr_s INTEGER, dep_s INTEGER, dist REAL,
    PRIMARY KEY (trip, seq)
) WITHOUT ROWID;
CREATE TABLE shape (
    shape_id TEXT, seq INTEGER, lat REAL, lon REAL, dist REAL, PRIMARY KEY (shape_id, seq)
) WITHOUT ROWID;
"""

_TRIP_SELECT = (
    "SELECT t.trip_id, t.line, t.route_id, r.short_name, t.direction, t.headsign, t.shape_id,"
    " t.start_s, t.end_s FROM trip t JOIN route r ON r.route_id = t.route_id"
)


def line_of(trip_id: str) -> str | None:
    """`42-580--1-Sat6-118` -> `42-580`: the operator and route, which stay
    stable when the rest of the id is regenerated."""
    line, sep, _ = trip_id.partition("--")
    return line if sep and line else None


@dataclass(frozen=True, slots=True)
class StaticTrip:
    trip_id: str
    line: str
    route_id: str
    route_name: str
    direction: int | None
    headsign: str
    shape_id: str
    # Seconds since noon minus 12h on the service date (GTFS convention).
    start_s: int
    end_s: int


@dataclass(frozen=True, slots=True)
class StaticStopTime:
    seq: int
    stop_id: str
    name: str
    lat: float
    lon: float
    arr_s: int
    dep_s: int
    dist_m: float


@dataclass(frozen=True, slots=True)
class Shape:
    lat: array
    lon: array
    dist: array


class BusIndex:
    def __init__(self, path: Path):
        self.path = path
        # immutable: the builder only ever renames finished files into place.
        self._db = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        self._db.execute("PRAGMA cache_size = -8000")
        self._meta = dict(self._db.execute("SELECT key, value FROM meta"))
        if self._meta.get("schema_version") != str(SCHEMA_VERSION):
            self._db.close()
            raise ValueError(f"{path.name}: unsupported index schema")

    def close(self) -> None:
        self._db.close()

    @property
    def last_service_date(self) -> date:
        return date.fromisoformat(self._meta["last_service_date"])

    def trip(self, trip_id: str) -> StaticTrip | None:
        row = self._db.execute(f"{_TRIP_SELECT} WHERE t.trip_id = ?", (trip_id,)).fetchone()
        return StaticTrip(*row) if row else None

    def trips_starting_at(self, line: str, service_date: date, start_s: int) -> list[StaticTrip]:
        rows = self._db.execute(
            f"{_TRIP_SELECT} JOIN service_day d ON d.service_id = t.service_id AND d.date = ?"
            " WHERE t.line = ? AND t.start_s = ?",
            (service_date.isoformat(), line, start_s),
        )
        return [StaticTrip(*row) for row in rows]

    def stop_times(self, trip_id: str) -> list[StaticStopTime]:
        rows = self._db.execute(
            "SELECT st.seq, s.stop_id, s.name, s.lat, s.lon, st.arr_s, st.dep_s, st.dist"
            " FROM trip t JOIN stop_time st ON st.trip = t.n JOIN stop s ON s.n = st.stop"
            " WHERE t.trip_id = ? ORDER BY st.seq",
            (trip_id,),
        )
        return [StaticStopTime(*row) for row in rows]

    def shape(self, shape_id: str) -> Shape | None:
        lat, lon, dist = array("d"), array("d"), array("d")
        for a, o, d in self._db.execute(
            "SELECT lat, lon, dist FROM shape WHERE shape_id = ? ORDER BY seq", (shape_id,)
        ):
            lat.append(a)
            lon.append(o)
            dist.append(d)
        return Shape(lat, lon, dist) if len(lat) > 1 else None


def index_files(index_dir: Path) -> list[Path]:
    """Finished index files, newest first (names sort by build time)."""
    return sorted(index_dir.glob(INDEX_GLOB), reverse=True)
