from datetime import datetime, timedelta, timezone

from traintracker.poller.raw_buffer import RawFeedBuffer, prune, raw_buffer_from_env, read_frames

T0 = datetime(2026, 11, 26, 0, 59, 50, tzinfo=timezone.utc)


def _buffer(tmp_path, on_write=None) -> RawFeedBuffer:
    return RawFeedBuffer(tmp_path, timedelta(days=7), frozenset({"trip-updates"}), on_write)


def test_frames_round_trip_across_hour_files_in_order(tmp_path):
    buf = _buffer(tmp_path)
    times = [T0 + timedelta(seconds=10 * i) for i in range(4)]
    for i, at in enumerate(times):
        buf.record("trip-updates", at, f"payload-{i}".encode())

    frames = list(read_frames(tmp_path, "trip-updates", T0, T0 + timedelta(hours=1)))

    assert [f.payload for f in frames] == [b"payload-0", b"payload-1", b"payload-2", b"payload-3"]
    assert frames[0].fetched_at == T0
    assert (tmp_path / "trip-updates" / "2026-11-26" / "00.bin.gz").exists()
    assert (tmp_path / "trip-updates" / "2026-11-26" / "01.bin.gz").exists()


def test_read_window_is_half_open(tmp_path):
    buf = _buffer(tmp_path)
    for i in range(3):
        buf.record("trip-updates", T0 + timedelta(seconds=10 * i), bytes([i]))

    frames = list(read_frames(tmp_path, "trip-updates", T0 + timedelta(seconds=10), T0 + timedelta(seconds=20)))

    assert [f.payload for f in frames] == [b"\x01"]


def test_unbuffered_feeds_are_skipped(tmp_path):
    writes = []
    buf = _buffer(tmp_path, on_write=lambda feed, n: writes.append((feed, n)))

    buf.record("vehicle-positions", T0, b"x")
    buf.record("trip-updates", T0, b"abc")

    assert not (tmp_path / "vehicle-positions").exists()
    assert writes == [("trip-updates", 3)]


def test_truncated_trailing_frame_keeps_earlier_frames(tmp_path):
    buf = _buffer(tmp_path)
    buf.record("trip-updates", T0, b"good")
    path = tmp_path / "trip-updates" / "2026-11-26" / "00.bin.gz"
    with open(path, "ab") as fh:
        fh.write(b"\x1f\x8b\x08\x00garbage")

    frames = list(read_frames(tmp_path, "trip-updates", T0, T0 + timedelta(minutes=1)))

    assert [f.payload for f in frames] == [b"good"]


def test_write_failure_is_counted_not_raised(tmp_path):
    blocker = tmp_path / "trip-updates"
    blocker.write_text("not a directory")
    writes = []
    buf = _buffer(tmp_path, on_write=lambda feed, n: writes.append(n))

    buf.record("trip-updates", T0, b"x")

    assert writes == [None]


def test_prune_removes_hours_that_ended_before_the_cutoff(tmp_path):
    buf = _buffer(tmp_path)
    buf.record("trip-updates", T0, b"old")
    buf.record("trip-updates", T0 + timedelta(days=2), b"new")

    removed = prune(tmp_path, T0 + timedelta(days=1))

    assert removed == 1
    assert not (tmp_path / "trip-updates" / "2026-11-26").exists()
    assert (tmp_path / "trip-updates" / "2026-11-28" / "00.bin.gz").exists()


def test_record_prunes_past_retention(tmp_path):
    buf = RawFeedBuffer(tmp_path, timedelta(days=1), frozenset({"trip-updates"}))
    buf.record("trip-updates", T0, b"old")

    buf.record("trip-updates", T0 + timedelta(days=3), b"new")

    assert not (tmp_path / "trip-updates" / "2026-11-26").exists()


def test_env_controls_retention_and_disabling(tmp_path):
    assert raw_buffer_from_env(tmp_path, environ={"TT_RAW_FEED_RETENTION_DAYS": "0"}) is None
    default = raw_buffer_from_env(tmp_path, environ={})
    assert default is not None and default._retention == timedelta(days=7)
    assert default._root == tmp_path / "raw"
