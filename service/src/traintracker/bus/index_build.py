"""`python -m traintracker.bus.index_build`: nightly timetable refresh.

Downloads the all-modes archive only when it changed, keeps the metro bus
member, and builds a fresh SQLite index covering yesterday to
`DAYS_AHEAD` days ahead. Rebuilds even when the archive is unchanged, because
the window moves every day.

Everything is streamed to `/data`. The archive is ~290MB, and `/tmp` in the
container is a tmpfs, which counts against the memory limit.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import time
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from ..gtfs.calendar import GtfsCalendar, parse_calendar, parse_calendar_dates
from ..gtfs.fetch import RETRY_DELAYS_S, fetch_etag, static_gtfs_url
from ..gtfs.gtfstime import service_date_for_instant
from ..redaction import configure_logging
from .index import SCHEMA, SCHEMA_VERSION, index_files, line_of

logger = logging.getLogger("traintracker.bus.index_build")

DATA_DIR = Path("/data")
METRO_BUS_MEMBER = "4/google_transit.zip"
DAYS_BEHIND = 1
DAYS_AHEAD = 7
KEEP_INDEXES = 2
# Sunday-timetable days run ~14,000 trips; far fewer means a broken publish.
MIN_TRIPS_TODAY = 5000


class IndexBuildError(Exception):
    pass


def _rows(zf: zipfile.ZipFile, name: str) -> Iterator[dict[str, str]]:
    with zf.open(name) as raw:
        yield from csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))


def _seconds(value: str) -> int:
    h, m, s = value.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def _calendar(zf: zipfile.ZipFile) -> GtfsCalendar:
    dates = "service_id,date,exception_type\n"
    if "calendar_dates.txt" in zf.namelist():
        dates = zf.read("calendar_dates.txt").decode("utf-8-sig")
    return GtfsCalendar(
        rules=parse_calendar(zf.read("calendar.txt").decode("utf-8-sig")),
        exceptions=parse_calendar_dates(dates),
    )


def build_index(source_zip: Path, dest: Path, service_dates: list[date], source_etag: str = "") -> None:
    """Writes `dest`, which must not exist yet."""
    db = sqlite3.connect(dest)
    try:
        with zipfile.ZipFile(source_zip) as zf:
            _load(db, zf, service_dates)
        db.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [
                ("schema_version", str(SCHEMA_VERSION)),
                ("first_service_date", min(service_dates).isoformat()),
                ("last_service_date", max(service_dates).isoformat()),
                ("source_etag", source_etag),
            ],
        )
        db.commit()
    finally:
        db.close()


def _load(db: sqlite3.Connection, zf: zipfile.ZipFile, service_dates: list[date]) -> None:
    db.executescript("PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF; PRAGMA cache_size = -32000;")
    db.executescript(SCHEMA)

    calendar = _calendar(zf)
    active: set[str] = set()
    for day in service_dates:
        services = calendar.active_service_ids(day)
        active |= services
        db.executemany("INSERT INTO service_day VALUES (?, ?)", ((day.isoformat(), s) for s in services))

    db.executemany(
        "INSERT INTO route VALUES (?, ?, ?)",
        ((r["route_id"], r["route_short_name"], r["route_long_name"]) for r in _rows(zf, "routes.txt")),
    )

    stops: dict[str, int] = {}
    for n, r in enumerate(_rows(zf, "stops.txt")):
        stops[r["stop_id"]] = n
        db.execute(
            "INSERT INTO stop VALUES (?, ?, ?, ?, ?)",
            (n, r["stop_id"], r["stop_name"], float(r["stop_lat"]), float(r["stop_lon"])),
        )
        # The link's query string is only click tracking.
        url = (r.get("stop_url") or "").partition("?")[0]
        db.execute(
            "INSERT INTO stop_info VALUES (?, ?, ?)",
            (n, r.get("platform_code") or "", url if url.startswith("https://") else ""),
        )

    trips: dict[str, int] = {}
    shapes: set[str] = set()
    for n, r in enumerate(_rows(zf, "trips.txt")):
        if r["service_id"] not in active:
            continue
        trips[r["trip_id"]] = n
        shape_id = r.get("shape_id") or ""
        shapes.add(shape_id)
        direction = r.get("direction_id") or ""
        db.execute(
            "INSERT INTO trip VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
            (
                n, r["trip_id"], line_of(r["trip_id"]), r["service_id"], r["route_id"],
                int(direction) if direction else None, r.get("trip_headsign") or "", shape_id,
            ),
        )

    def stop_times() -> Iterator[tuple]:
        for r in _rows(zf, "stop_times.txt"):
            trip = trips.get(r["trip_id"])
            arrival = r["arrival_time"] or r["departure_time"]
            if trip is None or not arrival:
                continue
            yield (
                trip, int(r["stop_sequence"]), stops[r["stop_id"]], _seconds(arrival),
                _seconds(r["departure_time"] or arrival), float(r.get("shape_dist_traveled") or 0),
            )

    db.executemany("INSERT INTO stop_time VALUES (?, ?, ?, ?, ?, ?)", stop_times())
    db.executemany(
        "INSERT INTO shape VALUES (?, ?, ?, ?, ?)",
        (
            (
                r["shape_id"], int(r["shape_pt_sequence"]), float(r["shape_pt_lat"]),
                float(r["shape_pt_lon"]), float(r.get("shape_dist_traveled") or 0),
            )
            for r in _rows(zf, "shapes.txt")
            if r["shape_id"] in shapes
        ),
    )
    db.execute(
        "UPDATE trip SET"
        " start_s = (SELECT dep_s FROM stop_time WHERE trip = n ORDER BY seq LIMIT 1),"
        " end_s = (SELECT arr_s FROM stop_time WHERE trip = n ORDER BY seq DESC LIMIT 1)"
    )
    db.execute("DELETE FROM trip WHERE start_s IS NULL")
    db.execute(
        "INSERT INTO stop_route SELECT DISTINCT st.stop, t.route_id FROM stop_time st JOIN trip t ON t.n = st.trip"
    )
    db.execute("CREATE INDEX trip_line_start ON trip (line, start_s)")


def check_index(path: Path, today: date, min_trips: int = MIN_TRIPS_TODAY) -> int:
    """Trips scheduled today. Raises rather than let a broken or truncated
    publish replace a working index."""
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for table in ("route", "stop", "stop_time", "shape"):
            if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None:
                raise IndexBuildError(f"index has no {table} rows")
        (count,) = db.execute(
            "SELECT count(*) FROM trip t JOIN service_day d ON d.service_id = t.service_id WHERE d.date = ?",
            (today.isoformat(),),
        ).fetchone()
    finally:
        db.close()
    if count < min_trips:
        raise IndexBuildError(f"only {count} trips scheduled for {today}, expected at least {min_trips}")
    return count


def _download(url: str, dest: Path) -> None:
    for delay in (*RETRY_DELAYS_S, None):
        try:
            with httpx.stream("GET", url, timeout=120.0, follow_redirects=True) as response:
                response.raise_for_status()
                with dest.open("wb") as fh:
                    for chunk in response.iter_bytes(1 << 20):
                        fh.write(chunk)
            return
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code >= 500
            if delay is None or not retryable:
                raise
            logger.warning("static gtfs download failed (%s), retrying in %.0fs", type(exc).__name__, delay)
            time.sleep(delay)


def refresh_source(gtfs_dir: Path, work_dir: Path) -> tuple[Path, str]:
    """The current metro bus zip and its archive ETag, downloading only if
    the ETag changed. The previous zip stays until the caller has built a
    good index from the new one."""
    state_path = gtfs_dir / "source.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    url = static_gtfs_url()
    etag = fetch_etag(url)
    current = gtfs_dir / state["file"] if state.get("file") else None
    if current is not None and current.exists() and etag is not None and etag == state.get("etag"):
        return current, etag

    outer = work_dir / "outer.zip"
    _download(url, outer)
    member = work_dir / "member.zip"
    with zipfile.ZipFile(outer) as zf:
        if METRO_BUS_MEMBER not in zf.namelist():
            raise IndexBuildError(f"{METRO_BUS_MEMBER} not in the archive")
        with zf.open(METRO_BUS_MEMBER) as src, member.open("wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    outer.unlink()
    with member.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
    dest = gtfs_dir / f"metro-bus-{digest[:16]}.zip"
    member.replace(dest)
    return dest, etag or ""


def refresh(data_dir: Path, now: datetime, min_trips: int = MIN_TRIPS_TODAY) -> Path:
    gtfs_dir, index_dir, work_dir = data_dir / "gtfs", data_dir / "index", data_dir / "work"
    shutil.rmtree(work_dir, ignore_errors=True)
    for directory in (gtfs_dir, index_dir, work_dir):
        directory.mkdir(parents=True, exist_ok=True)
    os.environ["SQLITE_TMPDIR"] = str(work_dir)
    try:
        source, etag = refresh_source(gtfs_dir, work_dir)
        today = service_date_for_instant(now)
        window = [today + timedelta(days=i) for i in range(-DAYS_BEHIND, DAYS_AHEAD + 1)]
        staged = work_dir / "index.db"
        build_index(source, staged, window, etag)
        trips_today = check_index(staged, today, min_trips)
        dest = index_dir / f"bus-index-{now.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}.db"
        staged.replace(dest)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    (gtfs_dir / "source.json").write_text(json.dumps({"etag": etag, "file": source.name}))
    for old in gtfs_dir.glob("metro-bus-*.zip"):
        if old != source:
            old.unlink()
    for old in index_files(index_dir)[KEEP_INDEXES:]:
        old.unlink()
    logger.info(
        "bus index built: %s, %d trips today, %.0f MB",
        dest.name, trips_today, dest.stat().st_size / 1e6,
    )
    return dest


def main() -> int:
    configure_logging(level=logging.INFO)
    refresh(DATA_DIR, datetime.now(timezone.utc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
