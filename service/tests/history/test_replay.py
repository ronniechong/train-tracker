import hashlib
import io
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from google.transit import gtfs_realtime_pb2

from traintracker.gtfs.gtfstime import gtfs_time_to_utc
from traintracker.gtfs.pinning import PinManifest
from traintracker.history.replay import main, replay
from traintracker.history.store import HistoryStore
from traintracker.poller.raw_buffer import RawFeedBuffer

from ..gtfs.test_trip_alias import LIVE_ID, ROUTE, SERVICE_DATE, STATIC_ID, _files

START = datetime(2026, 11, 25, 20, 0, tzinfo=timezone.utc)
END = START + timedelta(hours=5)


def _epoch(time_str: str) -> int:
    return int(gtfs_time_to_utc(SERVICE_DATE, time_str).timestamp())


def _tu(header_ts: int, trip_id: str) -> bytes:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = header_ts
    entity = feed.entity.add()
    entity.id = "e1"
    trip = entity.trip_update.trip
    trip.trip_id = trip_id
    trip.route_id = ROUTE
    trip.start_date = "20261126"
    origin = entity.trip_update.stop_time_update.add()
    origin.stop_sequence = 1
    origin.stop_id = "PLAT_A1"
    origin.departure.time = _epoch("08:00:00") + 60
    origin.departure.delay = 60
    terminus = entity.trip_update.stop_time_update.add()
    terminus.stop_sequence = 2
    terminus.stop_id = "PLAT_B1"
    terminus.arrival.time = _epoch("11:00:00") + 90
    terminus.arrival.delay = 90
    return feed.SerializeToString()


def _data_dir(tmp_path, trip_id=LIVE_ID):
    data_dir = tmp_path / "data"
    gtfs_dir = data_dir / "gtfs"
    gtfs_dir.mkdir(parents=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in _files().items():
            zf.writestr(name, content)
    digest = hashlib.sha256(buf.getvalue()).hexdigest()
    (gtfs_dir / f"{digest}.zip").write_bytes(buf.getvalue())
    PinManifest(gtfs_dir / "pin_manifest.json").pin_digest(SERVICE_DATE, digest)
    raw = RawFeedBuffer(data_dir / "raw", timedelta(days=7), frozenset({"trip-updates"}))
    # Two frames with the arrival still a prediction, one just after it.
    arrival = datetime.fromtimestamp(_epoch("11:00:00") + 90, tz=timezone.utc)
    for at in (START, START + timedelta(seconds=10), arrival + timedelta(seconds=10)):
        raw.record("trip-updates", at, _tu(int(at.timestamp()), trip_id))
    return data_dir


def test_replay_recovers_completions_through_fallback_aliases(tmp_path):
    data_dir = _data_dir(tmp_path)
    out = tmp_path / "out"

    result = replay(mode="vline", data_dir=data_dir, out_dir=out, start=START, end=END)

    assert result == {"frames": 3, "alias_events": 1}
    completions = HistoryStore(out).read_completion_events([SERVICE_DATE]).events
    assert [(c.trip_id, c.delay_seconds, c.status) for c in completions] == [(LIVE_ID, 90, "on_time")]
    assert HistoryStore(out).read_fallback_matched_trips([SERVICE_DATE]) == {(LIVE_ID, "2026-11-26")}
    conn = sqlite3.connect(out / "2026-11-26.db")
    assert conn.execute("SELECT static_trip_id, event FROM trip_alias_events").fetchall() == [(STATIC_ID, "accepted")]
    assert not (data_dir / "history").exists()


def test_metro_mode_never_aliases(tmp_path):
    data_dir = _data_dir(tmp_path)
    out = tmp_path / "out"

    result = replay(mode="metro", data_dir=data_dir, out_dir=out, start=START, end=END)

    assert result["alias_events"] == 0
    assert HistoryStore(out).read_completion_events([SERVICE_DATE]).events == ()


def test_exact_matches_replay_without_aliases(tmp_path):
    data_dir = _data_dir(tmp_path, trip_id=STATIC_ID)
    out = tmp_path / "out"

    replay(mode="vline", data_dir=data_dir, out_dir=out, start=START, end=END)

    completions = HistoryStore(out).read_completion_events([SERVICE_DATE]).events
    assert [c.trip_id for c in completions] == [STATIC_ID]
    assert HistoryStore(out).read_fallback_matched_trips([SERVICE_DATE]) == frozenset()


def test_refuses_to_write_into_live_history(tmp_path):
    data_dir = _data_dir(tmp_path)

    with pytest.raises(ValueError):
        replay(mode="vline", data_dir=data_dir, out_dir=data_dir / "history", start=START, end=START)


def test_cli_fails_on_an_empty_window(tmp_path, capsys):
    data_dir = _data_dir(tmp_path)

    code = main([
        "--mode", "vline", "--data-dir", str(data_dir), "--out", str(tmp_path / "out"),
        "--start", "2026-01-01T00:00:00+00:00", "--end", "2026-01-01T01:00:00+00:00",
    ])

    assert code == 1
