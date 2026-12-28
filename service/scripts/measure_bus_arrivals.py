"""Measures how wrong bus arrival predictions are, and whether the ranges we
show hold up on days they were not fitted to.

    uv run python scripts/measure_bus_arrivals.py DATA \\
        --fit 2026-12-27 2026-12-28 2026-12-29 --test 2026-12-30 2026-12-31

DATA holds `index/` (timetable files covering the days) and `raw/`, either as
the poller writes it or as downloaded from the archive. Days are service
dates. Without --test it scores the ranges now in use. One trip in ten is
used; writes nothing but its report.
"""

from __future__ import annotations

import argparse
import heapq
import zlib
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from traintracker.bus.archive import remote_path, unpack_day
from traintracker.bus.arrival_range import ERRORS_S
from traintracker.bus.catalogue import Catalogue, TimetableTrip, route_code
from traintracker.bus.feed import parse_trip_updates, parse_vehicle_positions
from traintracker.bus.index import BusIndex, index_files
from traintracker.bus.live_route import delays_by_stop
from traintracker.bus.matcher import LiveTripRef, match_trip, trip_in
from traintracker.bus.range_check import (
    BANDS,
    HORIZONS_MIN,
    Sample,
    band_of,
    fit,
    gates,
    groups,
    observed_arrivals,
    score,
)
from traintracker.bus.state import MAX_POSITION_AGE_S
from traintracker.gtfs.gtfstime import MELBOURNE_TZ, service_day_start_utc
from traintracker.poller.raw_buffer import RawFrame, read_frames

SAMPLE_ONE_IN = 10
# Half the poll interval, so each stop is caught about once per horizon.
HALF_WINDOW_S = 17
FEEDS = ("trip-updates", "vehicle-positions")


def frames(raw: Path, feed: str, day: date) -> Iterator[RawFrame]:
    packed = raw.parent / remote_path(feed, day)
    if packed.exists():
        yield from unpack_day(packed)
        return
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
    yield from read_frames(raw, feed, start, start + timedelta(days=1))


class Trips:
    """The timetable trip for a live one, for the sampled trips only."""

    def __init__(self, indexes: list[BusIndex], days: set[date]):
        self._indexes = indexes
        self._catalogues = [Catalogue(i) for i in indexes]
        self._stamps = {d.strftime("%Y%m%d"): d for d in days}
        self._timetables: dict[tuple, dict[str, TimetableTrip]] = {}
        self._found: dict[LiveTripRef, tuple[int, TimetableTrip, date] | None] = {}

    def find(self, ref: LiveTripRef) -> tuple[int, TimetableTrip, date] | None:
        if ref not in self._found:
            self._found[ref] = self._look_up(ref)
        return self._found[ref]

    def _look_up(self, ref: LiveTripRef) -> tuple[int, TimetableTrip, date] | None:
        day = self._stamps.get(ref.start_date)
        if day is None:
            return None
        for i, index in enumerate(self._indexes):
            trip = trip_in(index, match_trip(ref, index, None), ref)
            if trip is None:
                continue
            if zlib.crc32(trip.trip_id.encode()) % SAMPLE_ONE_IN:
                return None
            route = self._catalogues[i].find(route_code(trip.route_id))
            if route is None:
                return None
            key = (i, route.id, trip.direction or 0)
            if key not in self._timetables:
                self._timetables[key] = self._catalogues[i].timetable(route, key[2]).by_id
            row = self._timetables[key].get(trip.trip_id)
            return (i, row, day) if row else None
        return None

    def shape(self, i: int, shape_id: str):
        return self._indexes[i].shape(shape_id)


def collect(data: Path, days: list[date]) -> dict[date, list[Sample]]:
    indexes = [BusIndex(p) for p in index_files(data / "index")]
    if not indexes:
        raise SystemExit("no timetable files in index/")
    trips = Trips(indexes, set(days))
    tracks: dict[tuple[str, str], dict[int, tuple[float, float]]] = defaultdict(dict)
    known: dict[tuple[str, str], tuple[int, TimetableTrip, date]] = {}
    shown: dict[tuple[str, str, int, int], tuple[float, float, bool, float]] = {}

    # A service day runs from late the previous UTC day into the next one.
    utc_days = sorted({d + timedelta(days=k) for d in days for k in (-1, 0, 1)})
    for utc_day in utc_days:
        polls = 0
        for at, payload, is_trips in _merged(data / "raw", utc_day):
            polls += 1
            now = at.timestamp()
            if not is_trips:
                for p in parse_vehicle_positions(payload).positions:
                    found = trips.find(p.ref)
                    if found:
                        key = (found[1].trip_id, p.ref.start_date)
                        known[key] = found
                        tracks[key][p.reported_at] = (p.lat, p.lon)
                continue
            for ref, stops in parse_trip_updates(payload).predictions.items():
                found = trips.find(ref)
                if found is None:
                    continue
                _, trip, day = found
                day_start = service_day_start_utc(day).timestamp()
                by_seq = {s.seq: s for s in stops}
                delays = delays_by_stop(trip, by_seq, day_start)
                for i, seq in enumerate(trip.seqs):
                    if delays[i] is None:
                        continue
                    listed = by_seq.get(seq)
                    at_stop = (listed.arrival or listed.departure) if listed else None
                    predicted = at_stop or day_start + trip.arr_s[i] + delays[i]
                    ahead = predicted - now
                    for minutes in HORIZONS_MIN:
                        if abs(ahead - minutes * 60) <= HALF_WINDOW_S:
                            shown.setdefault(
                                (trip.trip_id, ref.start_date, i, minutes),
                                (predicted, now, at_stop is None, predicted - day_start - trip.arr_s[i]),
                            )
        print(f"{utc_day}: {polls} polls", flush=True)

    actual = {
        key: observed_arrivals(track, shape, [s.dist_m for s in known[key][1].pattern.stops])
        for key, track in tracks.items()
        if (shape := trips.shape(known[key][0], known[key][1].pattern.shape_id)) is not None
    }
    samples: dict[date, list[Sample]] = defaultdict(list)
    reported = {key: sorted(track) for key, track in tracks.items()}
    unseen = 0
    for (trip_id, stamp, i, minutes), (predicted, now, estimated, late) in shown.items():
        reached = actual.get((trip_id, stamp), {}).get(i)
        if reached is None:
            unseen += 1
            continue
        times = reported[(trip_id, stamp)]
        before = bisect_right(times, now)
        tracked = before > 0 and now - times[before - 1] <= MAX_POSITION_AGE_S
        hour = datetime.fromtimestamp(now, ZoneInfo(MELBOURNE_TZ)).hour
        samples[datetime.strptime(stamp, "%Y%m%d").date()].append(
            Sample(
                minutes, predicted, now, reached, estimated, band_of(hour), f"{stamp}/{trip_id}", late, tracked
            )
        )
    print(f"trips {len(tracks)}, predictions {len(shown)}, no arrival observed for {unseen}")
    return samples


def _merged(raw: Path, day: date) -> Iterator[tuple[datetime, bytes, bool]]:
    def labelled(feed: str) -> Iterator[tuple[datetime, bytes, bool]]:
        return ((f.fetched_at, f.payload, feed == "trip-updates") for f in frames(raw, feed, day))

    return heapq.merge(*(labelled(feed) for feed in FEEDS), key=lambda row: row[0])


def report(samples: list[Sample], table) -> None:
    print("  overall          ", score(samples, table))
    for minutes in HORIZONS_MIN:
        print(f"  {minutes:>2} min ahead     ", score([s for s in samples if s.minutes == minutes], table))
    for band in BANDS:
        print(f"  {band:<17}", score([s for s in samples if s.band == band], table))
    for name, group in groups(samples).items():
        print(f"  {name:<18}", score(group, table))
    for gate, passed in gates(samples, table).items():
        print(f"  {'too few' if passed is None else 'PASS' if passed else 'FAIL':<8}{gate}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data", type=Path)
    parser.add_argument("--fit", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--test", nargs="+", type=date.fromisoformat, default=[])
    args = parser.parse_args()
    if set(args.fit) & set(args.test):
        parser.error("a day can't be used for both fitting and testing")

    samples = collect(args.data, [*args.fit, *args.test])
    fitting = [s for d in args.fit for s in samples.get(d, [])]
    if not fitting:
        raise SystemExit("no usable predictions on the fitting days")
    print("\nranges in use now, on the fitting days")
    report(fitting, ERRORS_S)
    table = fit(fitting)
    print(f"\nfitted: ERRORS_S = {table}")
    if args.test:
        testing = [s for d in args.test for s in samples.get(d, [])]
        print("\nfitted ranges, on the test days")
        report(testing, table)


if __name__ == "__main__":
    main()
