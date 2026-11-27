from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from traintracker.archive.report import read_gap_report
from traintracker.archive.run import REQUIRED_TABLES, SAFETY_NET_DAYS, run_archive_pass
from traintracker.history.store import HistoryStore
from traintracker.poller.breaker import PollGapEvent
from traintracker.state.completion import TripCompletionEvent
from traintracker.state.delay_observation import DelayObservationEvent
from traintracker.state.merge import DiscrepancyEvent

# Far enough past any real service_date used below that every partition is
# unambiguously closed (3am boundary + buffer).
NOW = datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc)


def _at(y, m, d, hh=10, mm=0):
    return datetime(y, m, d, hh, mm, 0, tzinfo=timezone.utc)


def _record_required_rows(store, service_date, tables=REQUIRED_TABLES):
    at = _at(*service_date.timetuple()[:3])
    if "trip_completion_events" in tables:
        store.completion_log.record(
            TripCompletionEvent(
                trip_id="t1", route_id="R1", service_date=service_date.isoformat(),
                scheduled_terminus_arrival=at, actual_terminus_arrival=at,
                delay_seconds=0, status="on_time",
            )
        )
    if "delay_observation_events" in tables:
        store.delay_observation_log.record(
            DelayObservationEvent(
                trip_id="t1", route_id="R1", service_date=service_date.isoformat(),
                observed_at=at, current_delay_s=0, stops_remaining=3, active_alert_flag=False,
            )
        )


def _make_closed_partition(history_dir, service_date, trip_id="t1", tables=REQUIRED_TABLES):
    store = HistoryStore(history_dir)
    store.rotate(_at(service_date.year, service_date.month, service_date.day))
    _record_required_rows(store, service_date, tables)
    store.discrepancy_log.record(
        DiscrepancyEvent(
            trip_id=trip_id, observed_at=_at(*service_date.timetuple()[:3]),
            discrepancy_type="vp_without_tu", tu_value=None, vp_value="3",
        )
    )
    store.close()


@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_archives_a_new_closed_day(mock_archived_days, mock_upload_day, mock_record_empty_day, tmp_path):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    _make_closed_partition(history_dir, date(2026, 7, 20))
    mock_archived_days.return_value = {}

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.archived == (date(2026, 7, 20),)
    assert result.failed == ()
    mock_upload_day.assert_called_once()
    # ghost_events, poll_gap_events and trip_alias_events are genuinely
    # empty and get a manifest entry instead of a Parquet file.
    assert mock_record_empty_day.call_count == 3


@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_drift_findings_surface_but_do_not_block_archiving(
    mock_archived_days, mock_upload_day, mock_record_empty_day, tmp_path
):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    store = HistoryStore(history_dir)
    store.rotate(_at(2026, 7, 20))
    _record_required_rows(store, date(2026, 7, 20))
    store.discrepancy_log.record(
        DiscrepancyEvent(
            trip_id="t1", observed_at=_at(2026, 7, 20), discrepancy_type="a_brand_new_type",
            tu_value=None, vp_value="3",
        )
    )
    store.close()
    mock_archived_days.return_value = {}

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.archived == (date(2026, 7, 20),)
    assert len(result.drift_findings) == 1
    assert result.drift_findings[0].unknown_values == frozenset({"a_brand_new_type"})


@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_already_archived_day_is_skipped(mock_archived_days, mock_upload_day, tmp_path):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    _make_closed_partition(history_dir, date(2026, 7, 20))
    mock_archived_days.return_value = {
        "discrepancy_events": {date(2026, 7, 20)},
        "ghost_events": {date(2026, 7, 20)},
        "poll_gap_events": {date(2026, 7, 20)},
        "trip_completion_events": {date(2026, 7, 20)},
        "delay_observation_events": {date(2026, 7, 20)},
    }

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.archived == ()
    mock_upload_day.assert_not_called()
    # Regression check: `archived_days` returns dict[str, set[date]] (table
    # -> its own dates), NOT a flat collection of dates -- a naive
    # `set(archived)` over that dict silently yields its string KEYS (table
    # names) instead, which only surfaced in production as an
    # AttributeError once something tried to call `.isoformat()` on what
    # should have been a `date`. No prior test asserted this field's real
    # value against a realistic non-empty `archived_days` mock, which is
    # exactly why it wasn't caught before a live deploy.
    assert result.latest_archived_date == date(2026, 7, 20)


@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_self_heals_from_backup_when_live_partition_is_missing(
    mock_archived_days, mock_upload_day, mock_record_empty_day, tmp_path
):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    backup_dir.mkdir(parents=True)
    _make_closed_partition(backup_dir, date(2026, 7, 20))  # only exists in backup
    history_dir.mkdir(parents=True)
    mock_archived_days.return_value = {}

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.archived == (date(2026, 7, 20),)
    assert result.recovered_from_backup == (date(2026, 7, 20),)
    report = read_gap_report(tmp_path / "report.jsonl")
    assert len(report) == 1
    assert report[0].reason == "restored_from_backup"
    assert report[0].recovered is True


@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_recent_unrecoverable_day_is_not_yet_permanent(mock_archived_days, mock_upload_day, tmp_path):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    history_dir.mkdir(parents=True)
    backup_dir.mkdir(parents=True)
    # Create an empty, corrupt "partition" file with a valid closed-day name
    # but no backup counterpart -- neither live nor backup is usable.
    (history_dir / "2026-08-25.db").write_bytes(b"not a real sqlite file")
    mock_archived_days.return_value = {}

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.failed == (date(2026, 8, 25),)
    report = read_gap_report(tmp_path / "report.jsonl")
    assert len(report) == 1
    assert report[0].permanent is False  # (2026-09-01 - 2026-08-25).days == 7, well under 23
    mock_upload_day.assert_not_called()


@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_old_unrecoverable_day_is_marked_permanent(mock_archived_days, mock_upload_day, tmp_path):
    history_dir, backup_dir, staging_dir = tmp_path / "history", tmp_path / "backup", tmp_path / "staging"
    history_dir.mkdir(parents=True)
    backup_dir.mkdir(parents=True)
    old_date = date(2026, 6, 1)  # well over SAFETY_NET_DAYS behind NOW (2026-09-01)
    assert (NOW.date() - old_date).days > SAFETY_NET_DAYS
    (history_dir / f"{old_date.isoformat()}.db").write_bytes(b"not a real sqlite file")
    mock_archived_days.return_value = {}

    result = run_archive_pass(
        history_dir=history_dir, backup_dir=backup_dir, staging_dir=staging_dir,
        report_path=tmp_path / "report.jsonl", repo_id="whitemanjuu/train-tracker",
        token="fake-token", now=NOW,
    )

    assert result.failed == (old_date,)
    report = read_gap_report(tmp_path / "report.jsonl")
    assert report[0].permanent is True


def _run(tmp_path):
    return run_archive_pass(
        history_dir=tmp_path / "history", backup_dir=tmp_path / "backup",
        staging_dir=tmp_path / "staging", report_path=tmp_path / "report.jsonl",
        repo_id="example/archive", token="fake-token", now=NOW,
    )


@pytest.mark.parametrize("with_gap_marker", [False, True])
@pytest.mark.parametrize(
    "present", [(), ("trip_completion_events",), ("delay_observation_events",)]
)
@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days", return_value={})
def test_table_without_real_rows_is_neither_uploaded_nor_called_empty(
    _archived, mock_upload_day, mock_record_empty_day, present, with_gap_marker, tmp_path
):
    day = date(2026, 7, 20)
    _make_closed_partition(tmp_path / "history", day, tables=present)
    if with_gap_marker:
        store = HistoryStore(tmp_path / "history")
        store.rotate(_at(2026, 7, 20))
        store.gap_log.record(
            PollGapEvent(
                started_at=_at(2026, 7, 20), ended_at=_at(2026, 7, 20, mm=5), reason="backoff",
                consecutive_failures=3, max_level_reached_s=60.0,
            )
        )
        store.close()
    withheld = set(REQUIRED_TABLES) - set(present)

    result = _run(tmp_path)

    assert result.capture_failed == (day,)
    assert result.archived == () and result.failed == ()
    assert result.latest_archived_date is None
    uploaded = set(mock_upload_day.call_args.args[2])
    assert "discrepancy_events" in uploaded
    assert not withheld & uploaded
    assert not withheld & {call.args[2] for call in mock_record_empty_day.call_args_list}


@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day")
@patch("traintracker.archive.run.archived_days")
def test_capture_failed_day_is_not_reuploaded_or_reported_as_latest(
    mock_archived_days, mock_upload_day, mock_record_empty_day, tmp_path
):
    good, bad = date(2026, 7, 19), date(2026, 7, 20)
    _make_closed_partition(tmp_path / "history", good)
    _make_closed_partition(tmp_path / "history", bad, tables=())
    mock_archived_days.return_value = {}
    _run(tmp_path)

    others = ("discrepancy_events", "ghost_events", "poll_gap_events")
    mock_archived_days.return_value = {
        **{table: {good} for table in REQUIRED_TABLES},
        **{table: {good, bad} for table in others},
    }
    mock_upload_day.reset_mock()
    second = _run(tmp_path)

    mock_upload_day.assert_not_called()
    assert second.capture_failed == ()
    assert second.latest_archived_date == good
    assert len(read_gap_report(tmp_path / "report.jsonl")) == 1


@patch("traintracker.archive.run.record_empty_day")
@patch("traintracker.archive.run.upload_day", side_effect=RuntimeError("upload down"))
@patch("traintracker.archive.run.archived_days", return_value={})
def test_capture_failure_is_not_settled_when_the_upload_fails(
    _archived, _upload, _empty, tmp_path
):
    _make_closed_partition(tmp_path / "history", date(2026, 7, 20), tables=())

    with pytest.raises(RuntimeError):
        _run(tmp_path)
    assert read_gap_report(tmp_path / "report.jsonl") == []
