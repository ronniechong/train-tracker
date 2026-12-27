"""`python -m traintracker.bus.archive`: nightly raw feed upload.

Repacks each closed UTC day of raw payloads as xz (polls are nearly
identical, so it is ~15x smaller than the per-payload gzip on disk), uploads
it to a private Hugging Face dataset, and deletes the local day only once the
repo reports the same SHA-256.

An archived day is the frames of `poller.raw_buffer`, concatenated and
compressed as one xz stream.

Also uploads the timetable zip in use whenever it changes: the raw days can't
be matched to trips without the timetable of the time, and only the current
one is kept on disk.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import lzma
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from huggingface_hub import HfApi

from ..archive.metrics import write_textfile_metrics
from ..archive.run import ArchiveRunResult
from ..archive.upload import REPO_TYPE, UploadStats, with_retry
from ..gtfs.gtfstime import MELBOURNE_TZ
from ..poller.healthcheck import ping
from ..poller.raw_buffer import _HEADER, RawFrame, pack_frame, read_frames
from ..redaction import configure_logging

logger = logging.getLogger("traintracker.bus.archive")

DATA_DIR = Path("/data")
METRICS_PATH = Path("/archive-state/metrics/archiver_bus.prom")
TOKEN_ENV = "HF_TOKEN"
REPO_ENV = "HF_DATASET_REPO"
PING_URL_ENV = "TT_BUS_ARCHIVE_DEADMAN_PING_URL"

# A poll that started just before midnight may still be writing.
CLOSE_GRACE = timedelta(minutes=10)
XZ_PRESET = 6


class UploadMismatchError(Exception):
    pass


@dataclass(frozen=True)
class PackedDay:
    path: Path
    sha256: str
    frames: int


def remote_path(feed: str, day: date) -> str:
    return f"raw/{feed}/year={day:%Y}/month={day:%m}/{day.isoformat()}.bin.xz"


def closed_days(raw_dir: Path, now: datetime) -> list[tuple[str, date]]:
    """Every (feed, UTC day) on disk that can no longer be written to."""
    found = []
    for day_dir in raw_dir.glob("*/*"):
        try:
            day = date.fromisoformat(day_dir.name)
        except ValueError:
            continue
        end = datetime.combine(day + timedelta(days=1), time(), timezone.utc)
        if day_dir.is_dir() and now >= end + CLOSE_GRACE:
            found.append((day_dir.parent.name, day))
    return sorted(found, key=lambda item: (item[1], item[0]))


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def pack_day(raw_dir: Path, feed: str, day: date, dest: Path) -> PackedDay:
    start = datetime.combine(day, time(), timezone.utc)
    frames = 0
    with lzma.open(dest, "wb", preset=XZ_PRESET) as out:
        for frame in read_frames(raw_dir, feed, start, start + timedelta(days=1)):
            out.write(pack_frame(frame.fetched_at, frame.payload))
            frames += 1
    return PackedDay(dest, _sha256(dest), frames)


def unpack_day(path: Path) -> Iterator[RawFrame]:
    """The frames of an archived day, as `pack_day` wrote them."""
    with lzma.open(path) as fh:
        while header := fh.read(_HEADER.size):
            ms, length = _HEADER.unpack(header)
            yield RawFrame(datetime.fromtimestamp(ms / 1000, timezone.utc), fh.read(length))


def _stored_sha256(api: HfApi, repo_id: str, path_in_repo: str, stats: UploadStats) -> str | None:
    infos = with_retry(
        lambda: api.get_paths_info(repo_id, [path_in_repo], repo_type=REPO_TYPE),
        label=f"look up {path_in_repo}", stats=stats,
    )
    return infos[0].lfs.sha256 if infos and getattr(infos[0], "lfs", None) else None


def upload_verified(
    api: HfApi, repo_id: str, path: Path, sha256: str, path_in_repo: str, stats: UploadStats
) -> None:
    with_retry(
        lambda: api.upload_file(
            path_or_fileobj=path, path_in_repo=path_in_repo, repo_id=repo_id, repo_type=REPO_TYPE,
            commit_message=f"raw: {path_in_repo}",
        ),
        label=f"upload {path_in_repo}", stats=stats,
    )
    if _stored_sha256(api, repo_id, path_in_repo, stats) != sha256:
        raise UploadMismatchError(f"{path_in_repo}: the repo does not hold the bytes just uploaded")


def archive_timetable(data_dir: Path, repo_id: str, api: HfApi) -> bool:
    """Uploads the timetable in use unless the repo already has it. The name
    starts with the local date it was downloaded, so the one covering a given
    day is the latest dated on or before it."""
    gtfs_dir = data_dir / "gtfs"
    source = gtfs_dir / json.loads((gtfs_dir / "source.json").read_text())["file"]
    since = datetime.fromtimestamp(source.stat().st_mtime, ZoneInfo(MELBOURNE_TZ)).date()
    path_in_repo = f"timetable/{since.isoformat()}-{source.name}"
    digest, stats = _sha256(source), UploadStats()
    if _stored_sha256(api, repo_id, path_in_repo, stats) == digest:
        return False
    upload_verified(api, repo_id, source, digest, path_in_repo, stats)
    logger.info("archived %s: %.1f MB", path_in_repo, source.stat().st_size / 1e6)
    return True


def run(data_dir: Path, repo_id: str, api: HfApi, now: datetime) -> ArchiveRunResult:
    raw_dir, work_dir = data_dir / "raw", data_dir / "archive-work"
    stats = UploadStats()
    archived: set[date] = set()
    failed: set[date] = set()
    empty: set[date] = set()
    shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True)
    try:
        for feed, day in closed_days(raw_dir, now):
            staged = work_dir / "day.bin.xz"
            try:
                packed = pack_day(raw_dir, feed, day, staged)
                if packed.frames == 0:
                    # Kept on disk: files with nothing readable in them need a look.
                    empty.add(day)
                    logger.error("no readable frames for %s %s", feed, day)
                    continue
                upload_verified(api, repo_id, packed.path, packed.sha256, remote_path(feed, day), stats)
            except Exception:
                logger.exception("archiving %s %s failed", feed, day)
                failed.add(day)
                continue
            shutil.rmtree(raw_dir / feed / day.isoformat())
            archived.add(day)
            logger.info(
                "archived %s %s: %d payloads, %.1f MB", feed, day, packed.frames, staged.stat().st_size / 1e6
            )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return ArchiveRunResult(
        archived=tuple(sorted(archived - failed)),
        failed=tuple(sorted(failed)),
        capture_failed=tuple(sorted(empty)),
        recovered_from_backup=(),
        drift_findings=(),
        upload_retry_failures=stats.retry_failures,
        latest_archived_date=max(archived, default=None),
    )


def repo_bytes(api: HfApi, repo_id: str) -> int:
    tree = api.list_repo_tree(repo_id, repo_type=REPO_TYPE, recursive=True)
    return sum(getattr(entry, "size", 0) or 0 for entry in tree)


def write_repo_size(path: Path, size: int) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "# HELP bus_raw_repo_bytes Size of the raw bus feed dataset.\n"
        "# TYPE bus_raw_repo_bytes gauge\n"
        f"bus_raw_repo_bytes {size}\n"
    )
    tmp.replace(path)


async def _ping(url: str) -> None:
    async with httpx.AsyncClient() as client:
        await ping(client, url)


def main() -> int:
    token, repo_id = os.environ.get(TOKEN_ENV, ""), os.environ.get(REPO_ENV, "")
    ping_url = os.environ.get(PING_URL_ENV, "")
    configure_logging(token, ping_url, level=logging.INFO)
    if not token or not repo_id:
        logger.error("%s and %s must both be set", TOKEN_ENV, REPO_ENV)
        return 1
    now = datetime.now(timezone.utc)
    api = HfApi(token=token)
    result = run(DATA_DIR, repo_id, api, now)
    logger.info("bus archive pass: archived=%d failed=%d", len(result.archived), len(result.failed))
    write_textfile_metrics(METRICS_PATH, result, now, mode="bus")
    timetable_ok = True
    try:
        archive_timetable(DATA_DIR, repo_id, api)
    except Exception:
        logger.exception("archiving the timetable failed")
        timetable_ok = False
    try:
        write_repo_size(METRICS_PATH.with_name("bus_raw_repo.prom"), repo_bytes(api, repo_id))
    except Exception:
        logger.warning("could not read the repo size", exc_info=True)
    if ping_url and not result.failed and timetable_ok:
        asyncio.run(_ping(ping_url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
