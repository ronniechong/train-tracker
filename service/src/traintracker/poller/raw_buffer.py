"""Rolling on-disk buffer of raw feed payloads, so derived history can be
re-computed (`python -m traintracker.history.replay`) after a bug or an
upstream change that made the live pass drop data.

Layout: `<root>/<feed>/<YYYY-MM-DD>/<HH>.bin.gz`, UTC hours. Each file is a
sequence of gzip members, one per payload, each holding
`>QI` (fetched-at epoch ms, payload length) followed by the payload. Writes
never raise into the poll loop: a failed write is counted and dropped.
"""

from __future__ import annotations

import gzip
import logging
import os
import shutil
import struct
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator, Mapping

logger = logging.getLogger(__name__)

_HEADER = struct.Struct(">QI")
PRUNE_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True)
class RawFrame:
    fetched_at: datetime
    payload: bytes


def pack_frame(fetched_at: datetime, payload: bytes) -> bytes:
    return _HEADER.pack(int(fetched_at.timestamp() * 1000), len(payload)) + payload


def _hour_path(root: Path, feed: str, at: datetime) -> Path:
    at = at.astimezone(timezone.utc)
    return root / feed / at.strftime("%Y-%m-%d") / f"{at:%H}.bin.gz"


class RawFeedBuffer:
    def __init__(
        self,
        root: Path,
        retention: timedelta,
        feeds: frozenset[str],
        on_write: Callable[[str, int | None], None] | None = None,
    ):
        self._root = root
        self._retention = retention
        self._feeds = feeds
        self._on_write = on_write
        self._last_prune: datetime | None = None

    def record(self, feed: str, fetched_at: datetime, payload: bytes) -> None:
        if feed not in self._feeds:
            return
        try:
            path = _hour_path(self._root, feed, fetched_at)
            path.parent.mkdir(parents=True, exist_ok=True)
            frame = pack_frame(fetched_at, payload)
            with open(path, "ab") as fh:
                fh.write(gzip.compress(frame, compresslevel=6))
            written: int | None = len(payload)
        except OSError:
            logger.warning("raw feed buffer write failed for %s", feed, exc_info=True)
            written = None
        if self._on_write is not None:
            self._on_write(feed, written)
        self._maybe_prune(fetched_at)

    def _maybe_prune(self, now: datetime) -> None:
        if self._last_prune is not None and now - self._last_prune < PRUNE_INTERVAL:
            return
        self._last_prune = now
        try:
            prune(self._root, now - self._retention)
        except OSError:
            logger.warning("raw feed buffer prune failed", exc_info=True)


def prune(root: Path, cutoff: datetime) -> int:
    """Deletes hour files that end before `cutoff`, then empty day dirs."""
    removed = 0
    if not root.exists():
        return 0
    cutoff = cutoff.astimezone(timezone.utc)
    for feed_dir in root.iterdir():
        if not feed_dir.is_dir():
            continue
        for day_dir in feed_dir.iterdir():
            if not day_dir.is_dir():
                continue
            for hour_file in day_dir.glob("*.bin.gz"):
                start = _parse_hour(day_dir.name, hour_file.name)
                if start is not None and start + timedelta(hours=1) <= cutoff:
                    hour_file.unlink()
                    removed += 1
            if not any(day_dir.iterdir()):
                shutil.rmtree(day_dir)
    return removed


def _parse_hour(day: str, filename: str) -> datetime | None:
    try:
        return datetime.strptime(f"{day} {filename[:2]}", "%Y-%m-%d %H").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def read_frames(root: Path, feed: str, start: datetime, end: datetime) -> Iterator[RawFrame]:
    """Frames with `start <= fetched_at < end`, in order. A truncated
    trailing frame (crash mid-write) ends that file's read quietly."""
    start = start.astimezone(timezone.utc)
    end = end.astimezone(timezone.utc)
    hour = start.replace(minute=0, second=0, microsecond=0)
    while hour < end:
        path = _hour_path(root, feed, hour)
        if path.exists():
            yield from (f for f in _read_file(path) if start <= f.fetched_at < end)
        hour += timedelta(hours=1)


def _read_file(path: Path) -> Iterator[RawFrame]:
    try:
        with gzip.open(path, "rb") as fh:
            while True:
                header = fh.read(_HEADER.size)
                if len(header) < _HEADER.size:
                    return
                ms, length = _HEADER.unpack(header)
                payload = fh.read(length)
                if len(payload) < length:
                    return
                yield RawFrame(datetime.fromtimestamp(ms / 1000, tz=timezone.utc), payload)
    except (EOFError, gzip.BadGzipFile, zlib.error):
        logger.warning("raw feed buffer file %s ends in a damaged frame", path)


RETENTION_DAYS_ENV = "TT_RAW_FEED_RETENTION_DAYS"
DEFAULT_RETENTION_DAYS = 7
BUFFERED_FEEDS = frozenset({"trip-updates"})


def raw_buffer_from_env(
    data_dir: Path,
    on_write: Callable[[str, int | None], None] | None = None,
    environ: Mapping[str, str] | None = None,
) -> RawFeedBuffer | None:
    """`None` (disabled) when the retention env var is 0."""
    env = os.environ if environ is None else environ
    raw = env.get(RETENTION_DAYS_ENV, "").strip()
    days = DEFAULT_RETENTION_DAYS if not raw else float(raw)
    if days <= 0:
        return None
    return RawFeedBuffer(data_dir / "raw", timedelta(days=days), BUFFERED_FEEDS, on_write)
