"""What we can say about a stop beyond its name. The timetable gives a bay and
a link; how busy a stop is and which station it is near are worked out here,
because the timetable has no usable label for either."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .index import StopRow

STATIONS_PATH = Path(__file__).with_name("rail_stations.json")

NEAR_STATION_M = 250.0
# Bays of one interchange are separate stops with the same name. The same name
# further away is another place.
SAME_PLACE_M = 250.0
_M_PER_DEGREE = 111_320.0
_CELL = 0.01  # degrees: comfortably over both distances at this latitude


@dataclass(frozen=True, slots=True)
class StopInfo:
    bay: str | None
    url: str | None
    near_station: str | None
    # Route codes, at this stop and at every same-named stop around it.
    routes: tuple[str, ...]
    place_routes: tuple[str, ...]


def _metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return math.hypot((lat1 - lat2) * _M_PER_DEGREE, (lon1 - lon2) * _M_PER_DEGREE * math.cos(math.radians(lat1)))


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return math.floor(lat / _CELL), math.floor(lon / _CELL)


@lru_cache(maxsize=1)
def _stations() -> dict[tuple[int, int], list[tuple[str, float, float]]]:
    cells = defaultdict(list)
    for name, lat, lon in json.loads(STATIONS_PATH.read_text()):
        cells[_cell(lat, lon)].append((name, lat, lon))
    return dict(cells)


def near_station(lat: float, lon: float) -> str | None:
    row, column = _cell(lat, lon)
    around = (
        (_metres(lat, lon, s_lat, s_lon), name)
        for r in (row - 1, row, row + 1)
        for c in (column - 1, column, column + 1)
        for name, s_lat, s_lon in _stations().get((r, c), ())
    )
    distance, name = min(around, default=(math.inf, None))
    return name if distance <= NEAR_STATION_M else None


def describe(rows: list[StopRow], codes: dict[str, str]) -> dict[str, StopInfo]:
    """`codes` maps a timetable route_id to the route code to show."""
    named: dict[str, list[StopRow]] = defaultdict(list)
    for row in rows:
        named[row.name].append(row)
    routes = {row.stop_id: {codes[r] for r in row.route_ids if r in codes} for row in rows}
    return {
        row.stop_id: StopInfo(
            row.bay or None, row.url or None, near_station(row.lat, row.lon),
            tuple(sorted(routes[row.stop_id])),
            tuple(sorted(set().union(*(
                routes[other.stop_id] for other in named[row.name]
                if _metres(row.lat, row.lon, other.lat, other.lon) <= SAME_PLACE_M
            )))),
        )
        for row in rows
    }
