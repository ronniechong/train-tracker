"""Fallback trip_id resolution for live trips the pinned snapshot doesn't know.

The operator can roll the realtime feed onto a new trip_id version without
republishing the static zip. For V/Line the trip_id is
`<route>--<version>-<timetable>-<trip number>`, where the timetable part is
`T<n>` on regular days and `U<letter>` on special ones such as public
holidays. Only the version segment changes, so a live trip can be paired with
the static trip that has the same route, timetable part and trip number,
among trips active on its service date.

A pairing is only accepted when it is unambiguous and the live data agrees
with the static schedule: every live stop's station is on the candidate's
stop list at the same stop_sequence, and at least one stop's implied
scheduled time (live time minus PTV's own delay) lands within
`MAX_TIME_DIFF_S` of the static time. The stop_sequence check matters
because delay observations derive `stops_remaining` from it. A wrong pairing
would record plausible-looking but false punctuality, which is worse than
recording nothing, so anything short of that is rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Mapping

from ..state.merge import StopTimeUpdate
from .gtfstime import gtfs_time_to_utc

VLINE_TRIP_ID_PATTERN = re.compile(r"^(?P<prefix>.+--)(?P<version>\d+)(?P<suffix>-(?:T\d+|U[A-Z])-\d+)$")

MAX_TIME_DIFF_S = 120

AliasKey = tuple[str, str]


def alias_key(trip_id: str, pattern: re.Pattern[str]) -> AliasKey | None:
    match = pattern.match(trip_id)
    if match is None:
        return None
    return match.group("prefix"), match.group("suffix")


@dataclass(frozen=True)
class StaticStop:
    stop_sequence: int
    arrival_time: str | None
    departure_time: str | None


@dataclass(frozen=True)
class StaticTripStops:
    route_id: str
    # Keyed by station (parent stop where there is one).
    stops: Mapping[str, StaticStop]


@dataclass(frozen=True)
class AliasDecision:
    live_trip_id: str
    service_date: date
    static_trip_id: str | None
    # accepted | no_candidate | ambiguous | route_mismatch | stop_mismatch
    # | sequence_mismatch | time_mismatch | no_time_evidence
    outcome: str
    stops_checked: int = 0
    times_checked: int = 0
    max_time_diff_s: int | None = None

    @property
    def accepted(self) -> bool:
        return self.outcome == "accepted"


def index_by_alias_key(
    trip_ids: Iterable[str], pattern: re.Pattern[str]
) -> dict[AliasKey, tuple[str, ...]]:
    grouped: dict[AliasKey, list[str]] = {}
    for trip_id in trip_ids:
        key = alias_key(trip_id, pattern)
        if key is not None:
            grouped.setdefault(key, []).append(trip_id)
    return {key: tuple(sorted(ids)) for key, ids in grouped.items()}


def _implied_scheduled_epoch(stu: StopTimeUpdate) -> tuple[int, str] | None:
    """(scheduled epoch seconds, which side) from a live stop update, when
    PTV gave both the time and its own delay for that side."""
    if stu.arrival_time is not None and stu.arrival_delay is not None:
        return int(stu.arrival_time) - int(stu.arrival_delay), "arrival"
    if stu.departure_time is not None and stu.departure_delay is not None:
        return int(stu.departure_time) - int(stu.departure_delay), "departure"
    return None


def decide(
    live_trip_id: str,
    live_route_id: str | None,
    stop_time_updates: tuple[StopTimeUpdate, ...],
    service_date: date,
    candidates: tuple[str, ...],
    static_trips: Mapping[str, StaticTripStops],
) -> AliasDecision:
    def reject(outcome: str, static_trip_id: str | None = None, **counts: int | None) -> AliasDecision:
        return AliasDecision(live_trip_id, service_date, static_trip_id, outcome, **counts)

    if not candidates:
        return reject("no_candidate")
    if len(candidates) > 1:
        return reject("ambiguous")
    static_trip_id = candidates[0]
    static = static_trips[static_trip_id]
    if live_route_id is not None and live_route_id != static.route_id:
        return reject("route_mismatch", static_trip_id)

    live_stops = [stu for stu in stop_time_updates if stu.stop_id]
    stops_checked = len(live_stops)
    if any(stu.stop_id not in static.stops for stu in live_stops):
        return reject("stop_mismatch", static_trip_id, stops_checked=stops_checked)
    if any(static.stops[stu.stop_id].stop_sequence != stu.stop_sequence for stu in live_stops):
        return reject("sequence_mismatch", static_trip_id, stops_checked=stops_checked)

    times_checked = 0
    max_diff: int | None = None
    for stu in live_stops:
        implied = _implied_scheduled_epoch(stu)
        if implied is None:
            continue
        epoch, side = implied
        stop = static.stops[stu.stop_id]
        arrival, departure = stop.arrival_time, stop.departure_time
        static_time = (arrival or departure) if side == "arrival" else (departure or arrival)
        if static_time is None:
            continue
        static_epoch = int(gtfs_time_to_utc(service_date, static_time).timestamp())
        diff = abs(epoch - static_epoch)
        times_checked += 1
        max_diff = diff if max_diff is None else max(max_diff, diff)

    counts = {"stops_checked": stops_checked, "times_checked": times_checked, "max_time_diff_s": max_diff}
    if times_checked == 0:
        return reject("no_time_evidence", static_trip_id, **counts)
    if max_diff is not None and max_diff > MAX_TIME_DIFF_S:
        return reject("time_mismatch", static_trip_id, **counts)
    return AliasDecision(live_trip_id, service_date, static_trip_id, "accepted", **counts)


@dataclass(frozen=True)
class TripAliasEvent:
    """One alias outcome worth persisting: an accepted pairing, a revoked
    one, or the first rejection seen for a live trip."""

    observed_at: datetime
    decision: AliasDecision
    static_snapshot_digest: str
    # accepted | revoked | rejected
    event: str
