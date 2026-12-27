import hashlib
import json
import lzma
import os
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from traintracker.archive import upload
from traintracker.bus import archive
from traintracker.poller.raw_buffer import RawFeedBuffer

DAY = date(2026, 12, 20)
START = datetime(2026, 12, 20, tzinfo=timezone.utc)
NIGHTLY = START + timedelta(days=1, hours=17)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch):
    monkeypatch.setattr(upload, "_HF_BACKOFF_SECONDS", 0)


class FakeHub:
    def __init__(self, corrupt=False, fail=()):
        self.files = {}
        self.corrupt = corrupt
        self.fail = fail
        self.uploads = 0

    def upload_file(self, *, path_or_fileobj, path_in_repo, **_):
        if any(part in path_in_repo for part in self.fail):
            raise ConnectionError("down")
        self.files[path_in_repo] = path_or_fileobj.read_bytes()
        self.uploads += 1

    def get_paths_info(self, repo_id, paths, **_):
        if paths[0] not in self.files:
            return []
        data = self.files[paths[0]] + (b"!" if self.corrupt else b"")
        return [SimpleNamespace(lfs=SimpleNamespace(sha256=hashlib.sha256(data).hexdigest()))]


@pytest.fixture
def data_dir(tmp_path):
    buffer = RawFeedBuffer(tmp_path / "raw", timedelta(days=30), frozenset({"trip-updates", "vehicle-positions"}))
    for feed in ("trip-updates", "vehicle-positions"):
        for hour in (0, 12, 23, 25):
            buffer.record(feed, START + timedelta(hours=hour), f"{feed}-{hour}".encode() * 50)
    return tmp_path


def _raw_days(data_dir):
    return sorted(str(p.relative_to(data_dir / "raw")) for p in (data_dir / "raw").glob("*/*"))


def test_uploads_closed_days_then_deletes_them(data_dir):
    hub = FakeHub()
    result = archive.run(data_dir, "me/raw", hub, NIGHTLY)
    assert result.archived == (DAY,)
    assert set(hub.files) == {
        f"raw/{feed}/year=2026/month=12/2026-12-20.bin.xz" for feed in ("trip-updates", "vehicle-positions")
    }
    # The day still being written stays.
    assert _raw_days(data_dir) == ["trip-updates/2026-12-21", "vehicle-positions/2026-12-21"]
    assert not (data_dir / "archive-work").exists()


def test_the_archive_round_trips(data_dir):
    hub = FakeHub()
    archive.run(data_dir, "me/raw", hub, NIGHTLY)
    raw = lzma.decompress(hub.files["raw/trip-updates/year=2026/month=12/2026-12-20.bin.xz"])
    expected = b"".join(
        archive.pack_frame(START + timedelta(hours=h), f"trip-updates-{h}".encode() * 50) for h in (0, 12, 23)
    )
    assert raw == expected


def test_a_corrupted_upload_never_deletes_local_data(data_dir):
    before = _raw_days(data_dir)
    result = archive.run(data_dir, "me/raw", FakeHub(corrupt=True), NIGHTLY)
    assert (result.archived, result.failed) == ((), (DAY,))
    assert _raw_days(data_dir) == before


def test_one_feed_failing_does_not_block_the_other(data_dir):
    result = archive.run(data_dir, "me/raw", FakeHub(fail=("trip-updates",)), NIGHTLY)
    assert result.failed == (DAY,)
    assert "trip-updates/2026-12-20" in _raw_days(data_dir)
    assert "vehicle-positions/2026-12-20" not in _raw_days(data_dir)


def test_unreadable_files_are_kept_and_reported(data_dir):
    for path in (data_dir / "raw" / "trip-updates" / "2026-12-20").iterdir():
        path.write_bytes(b"garbage")
    result = archive.run(data_dir, "me/raw", FakeHub(), NIGHTLY)
    assert result.capture_failed == (DAY,)
    assert "trip-updates/2026-12-20" in _raw_days(data_dir)


def test_a_day_is_not_closed_until_after_midnight_utc(data_dir):
    raw = data_dir / "raw"
    assert archive.closed_days(raw, START + timedelta(days=1, minutes=5)) == []
    assert len(archive.closed_days(raw, START + timedelta(days=1, minutes=10))) == 2


def _use_timetable(data_dir, name, content, downloaded):
    gtfs = data_dir / "gtfs"
    gtfs.mkdir(exist_ok=True)
    (gtfs / name).write_bytes(content)
    os.utime(gtfs / name, (downloaded.timestamp(),) * 2)
    (gtfs / "source.json").write_text(json.dumps({"etag": "x", "file": name}))


def test_a_timetable_is_uploaded_once_per_version(tmp_path):
    hub = FakeHub()
    # 16:10 UTC is already the next day in Melbourne.
    _use_timetable(tmp_path, "metro-bus-aa.zip", b"one", datetime(2026, 12, 20, 16, 10, tzinfo=timezone.utc))
    assert archive.archive_timetable(tmp_path, "me/raw", hub)
    assert not archive.archive_timetable(tmp_path, "me/raw", hub)
    _use_timetable(tmp_path, "metro-bus-bb.zip", b"two", datetime(2026, 12, 27, 16, 10, tzinfo=timezone.utc))
    assert archive.archive_timetable(tmp_path, "me/raw", hub)
    assert hub.uploads == 2
    assert hub.files == {
        "timetable/2026-12-21-metro-bus-aa.zip": b"one",
        "timetable/2026-12-28-metro-bus-bb.zip": b"two",
    }
    assert (tmp_path / "gtfs" / "metro-bus-bb.zip").exists()


def test_a_corrupted_timetable_upload_is_an_error(tmp_path):
    _use_timetable(tmp_path, "metro-bus-aa.zip", b"one", START)
    with pytest.raises(archive.UploadMismatchError):
        archive.archive_timetable(tmp_path, "me/raw", FakeHub(corrupt=True))


@pytest.mark.parametrize("broken", [False, True])
def test_no_success_ping_when_the_timetable_is_not_archived(data_dir, monkeypatch, broken):
    if not broken:
        _use_timetable(data_dir, "metro-bus-aa.zip", b"one", START)
    pings = []

    async def ping(url):
        pings.append(url)

    monkeypatch.setenv("HF_TOKEN", "t")
    monkeypatch.setenv("HF_DATASET_REPO", "me/raw")
    monkeypatch.setenv("TT_BUS_ARCHIVE_DEADMAN_PING_URL", "http://ping")
    monkeypatch.setattr(archive, "DATA_DIR", data_dir)
    monkeypatch.setattr(archive, "METRICS_PATH", data_dir / "archiver_bus.prom")
    monkeypatch.setattr(archive, "HfApi", lambda token: FakeHub())
    monkeypatch.setattr(archive, "_ping", ping)
    assert archive.main() == 0
    assert pings == ([] if broken else ["http://ping"])
    # The raw days don't depend on the timetable.
    assert _raw_days(data_dir) == []


def test_refuses_to_run_without_credentials(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HF_DATASET_REPO", raising=False)
    assert archive.main() == 1
