"""`python -m traintracker.archive` -- run one archiver pass (compact any
not-yet-archived closed days, self-heal from backup where needed, upload to
the private Hugging Face dataset repo). Same one-shot-entrypoint pattern as
`traintracker.history`'s nightly job -- this module builds the callable
pass only, it doesn't schedule itself. This job runs in the SAME nightly
cron slot as the existing backup/retention job (not an independent
schedule), to shrink the window where a day's data exists in only one
failure domain before Hugging Face becomes a genuine offsite copy.

`/data`, `/backup` are the same fixed container-internal mount points
`traintracker.history` already uses, both READ-ONLY for this container
(the archiver never writes to data of record). `/staging` is this job's
own scratch directory for Parquet files about to be uploaded -- disposable,
re-derivable from the SQLite partition at any time. `/archive-state` is a
third, small, PERSISTENT+writable mount holding the gap/failure report
(`report.py`) and, as of the observability task, a node_exporter textfile-
collector metrics file (`metrics.py`) under `/archive-state/metrics/` --
same mount, since both are small persistent state this container needs
that must survive a restart.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timezone
from pathlib import Path

import httpx

from ..poller.healthcheck import ping
from ..redaction import configure_logging
from .metrics import write_textfile_metrics
from .public_status import write_public_status
from .report import prune_gap_report
from .run import run_archive_pass

logger = logging.getLogger("traintracker.archive")

DATA_DIR = Path("/data")
BACKUP_DIR = Path("/backup")
STAGING_DIR = Path("/staging")
ARCHIVE_STATE_DIR = Path("/archive-state")
PUBLIC_STATUS_PATH = ARCHIVE_STATE_DIR / "public_status.json"

# Filename only, not a full path -- if two archiver instances ever share
# one node_exporter textfile-collector directory, distinct filenames keep
# their metrics from overwriting each other.
METRICS_FILENAME_ENV = "TT_ARCHIVE_METRICS_FILENAME"
DEFAULT_METRICS_FILENAME = "archiver.prom"

# Distinguishes this instance's metric series from any other archiver
# instance's once both are scraped from the same node_exporter textfile
# directory -- these metrics carry no other identifying label.
MODE_ENV = "TT_ARCHIVE_MODE"
DEFAULT_MODE = "metro"

HF_TOKEN_ENV = "HF_TOKEN"
HF_DATASET_REPO_ENV = "HF_DATASET_REPO"

# Own dedicated healthchecks.io check, deliberately separate from the
# poller's `TT_DEADMAN_PING_URL` -- this is a nightly batch job, not the
# realtime poll loop, and conflating the two checks would mean a single
# missed archiver run and a genuine poller outage look identical on the
# monitoring side.
ARCHIVE_DEADMAN_PING_URL_ENV = "TT_ARCHIVE_DEADMAN_PING_URL"


def main() -> int:
    token = os.environ.get(HF_TOKEN_ENV, "")
    repo_id = os.environ.get(HF_DATASET_REPO_ENV, "")

    # Redaction filter registered before anything else logs a single line --
    # same pattern as `gateway.__main__`'s `API_KEY_ENV` wiring, closing the
    # same leak-vector class this token would otherwise be exposed to.
    configure_logging(token, level=logging.INFO)

    if not token or not repo_id:
        logger.error(
            "%s and %s must both be set; refusing to run", HF_TOKEN_ENV, HF_DATASET_REPO_ENV
        )
        return 1

    now = datetime.now(timezone.utc)
    report_path = ARCHIVE_STATE_DIR / "archive_gap_report.jsonl"

    result = run_archive_pass(
        history_dir=DATA_DIR / "history",
        backup_dir=BACKUP_DIR,
        staging_dir=STAGING_DIR,
        report_path=report_path,
        repo_id=repo_id,
        token=token,
        now=now,
    )

    logger.info(
        "archive pass: archived=%d recovered_from_backup=%d failed=%d capture_failed=%d drift_findings=%d "
        "upload_retry_failures=%d",
        len(result.archived), len(result.recovered_from_backup),
        len(result.failed), len(result.capture_failed), len(result.drift_findings),
        result.upload_retry_failures,
    )
    if result.failed:
        logger.warning("unarchived days this pass: %s", [d.isoformat() for d in result.failed])

    pruned = prune_gap_report(report_path, now)
    if pruned:
        logger.info("pruned %d gap report entries older than 6 months", pruned)

    metrics_filename = os.environ.get(METRICS_FILENAME_ENV, DEFAULT_METRICS_FILENAME)
    mode = os.environ.get(MODE_ENV, DEFAULT_MODE)
    write_textfile_metrics(ARCHIVE_STATE_DIR / "metrics" / metrics_filename, result, now, mode)
    _write_public_status_safely(PUBLIC_STATUS_PATH, result.latest_archived_date, now)

    # Pings on every completed pass, including ones that left some days
    # pending -- this check answers "did the archiver container itself run
    # to completion" (host/cron/image health), a distinct signal from data
    # backlog, which the days-pending/safety-net Grafana alerts cover.
    asyncio.run(_ping_deadman())

    return 0


def _write_public_status_safely(path: Path, latest_archived_date: date | None, now: datetime) -> None:
    # By the time this runs, the real archive/upload work is already
    # complete -- a failure here only means the public API's "last
    # archived date" line goes briefly stale, not that anything was lost.
    # Must not raise: doing so would skip the deadman ping in `main()` and
    # misreport a fully successful pass as a failure.
    try:
        write_public_status(path, latest_archived_date, now)
    except OSError:
        logger.exception("failed to write public archive status (non-fatal)")


async def _ping_deadman() -> None:
    async with httpx.AsyncClient() as client:
        await ping(client, os.environ.get(ARCHIVE_DEADMAN_PING_URL_ENV))


if __name__ == "__main__":
    raise SystemExit(main())
