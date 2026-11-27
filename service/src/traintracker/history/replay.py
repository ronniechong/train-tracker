"""Re-derive trip completions, delay observations and trip aliases from the
raw trip-updates buffer: `python -m traintracker.history.replay`.

Writes day partitions to `--out`, never to the live history directory.
Merging recovered rows into live history is a separate, deliberate step.
Trips still in progress when the window ends are dropped rather than
recorded as `undetermined_gap`, since the window edge isn't a coverage gap.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from ..gtfs.pinning import PinManifest
from ..gtfs.schedule_cache import PinnedScheduleCache
from ..gtfs.trip_alias import VLINE_TRIP_ID_PATTERN
from ..poller.decode import decode_feed
from ..poller.raw_buffer import read_frames
from ..state.completion import TripCompletionTracker
from ..state.delay_observation import DelayObservationTracker
from ..state.eventlog import InMemoryEventLog
from ..state.store import StateStore
from .store import HistoryStore


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError(f"{value!r} needs an explicit UTC offset")
    return parsed


def replay(
    *, mode: str, data_dir: Path, out_dir: Path, start: datetime, end: datetime,
) -> dict[str, int]:
    if out_dir.resolve() == (data_dir / "history").resolve():
        raise ValueError("--out must not be the live history directory")
    gtfs_dir = data_dir / "gtfs"
    pin_manifest = PinManifest(gtfs_dir / "pin_manifest.json")
    schedule_cache = PinnedScheduleCache(
        gtfs_dir, pin_manifest,
        trip_alias_pattern=VLINE_TRIP_ID_PATTERN if mode == "vline" else None,
    )
    history = HistoryStore(history_dir=out_dir, pin_manifest=pin_manifest)

    if mode == "vline":
        from ..vline_poller.__main__ import distance_category_lookup

        completion_tracker = TripCompletionTracker(
            history.completion_log, schedule_cache.terminus_for,
            mode="vline", distance_category_lookup=distance_category_lookup(schedule_cache),
        )
    else:
        completion_tracker = TripCompletionTracker(history.completion_log, schedule_cache.terminus_for)
    delay_tracker = DelayObservationTracker(history.delay_observation_log, schedule_cache.terminus_for)
    store = StateStore(
        discrepancy_log=InMemoryEventLog(),
        ghost_log=InMemoryEventLog(),
        completion_tracker=completion_tracker,
        delay_observation_tracker=delay_tracker,
    )

    frames = 0
    aliases = 0
    try:
        for frame in read_frames(data_dir / "raw", "trip-updates", start, end):
            history.rotate(frame.fetched_at)
            store.ingest(tu_feed=decode_feed(frame.payload), vp_feed={}, cycle_time=frame.fetched_at)
            for event in schedule_cache.resolve_aliases(store.latest_snapshots, frame.fetched_at):
                history.trip_alias_log.record(event)
                aliases += 1
            frames += 1
    finally:
        history.close()
    return {"frames": frames, "alias_events": aliases}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("metro", "vline"), required=True)
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start", type=_parse_utc, required=True, help="ISO-8601 with offset")
    parser.add_argument("--end", type=_parse_utc, required=True, help="ISO-8601 with offset")
    args = parser.parse_args(argv)
    result = replay(
        mode=args.mode, data_dir=args.data_dir, out_dir=args.out, start=args.start, end=args.end,
    )
    print(f"replayed frames={result['frames']} alias_events={result['alias_events']} out={args.out}")
    if result["frames"] == 0:
        print("no buffered frames in that window", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
