import hashlib
import lzma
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

    def upload_file(self, *, path_or_fileobj, path_in_repo, **_):
        if any(part in path_in_repo for part in self.fail):
            raise ConnectionError("down")
        self.files[path_in_repo] = path_or_fileobj.read_bytes()

    def get_paths_info(self, repo_id, paths, **_):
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


def test_refuses_to_run_without_credentials(monkeypatch):
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HF_DATASET_REPO", raising=False)
    assert archive.main() == 1
