import math
import os
from datetime import date, datetime, timezone

from prometheus_client import CollectorRegistry, Counter

from traintracker.gateway.client import Feed
from traintracker.gtfs.repin import JoinCheck
from traintracker.metrics import STALENESS_THRESHOLD_S, CountingEventLog, Metrics
from traintracker.poller.breaker import CircuitBreaker
from traintracker.poller.loop import CycleResult
from traintracker.state.completion import TripCompletionEvent
from traintracker.state.ghost import GhostEvent, TrackedTrainView
from traintracker.state.merge import DiscrepancyEvent


class _FakeEventLog:
    def __init__(self):
        self.events = []

    def record(self, event):
        self.events.append(event)


def _discrepancy(trip_id="t1"):
    return DiscrepancyEvent(
        trip_id=trip_id, observed_at=datetime.now(timezone.utc),
        discrepancy_type="vp_without_tu", tu_value=None, vp_value="2",
    )


def _ghost(loop_contained: bool):
    return GhostEvent(
        trip_id="t1", last_seen_at=None, last_seen_position=None,
        reappeared_at=None, reappear_position=None, loop_contained=loop_contained,
        ghost_duration_s=None, backoff_overlapped=False, reason="timed_out",
    )


def test_counting_event_log_increments_and_delegates():
    registry = CollectorRegistry()
    counter = Counter("test_events_total", "test", registry=registry)
    inner = _FakeEventLog()
    log = CountingEventLog(inner, counter)

    event = _discrepancy()
    log.record(event)

    assert registry.get_sample_value("test_events_total") == 1.0
    assert inner.events == [event]


def test_counting_event_log_applies_label_fn():
    registry = CollectorRegistry()
    counter = Counter("test_ghost_total", "test", ["loop_contained"], registry=registry)
    inner = _FakeEventLog()
    log = CountingEventLog(inner, counter, lambda e: {"loop_contained": str(e.loop_contained).lower()})

    log.record(_ghost(loop_contained=True))
    log.record(_ghost(loop_contained=False))
    log.record(_ghost(loop_contained=True))

    assert registry.get_sample_value("test_ghost_total", {"loop_contained": "true"}) == 2.0
    assert registry.get_sample_value("test_ghost_total", {"loop_contained": "false"}) == 1.0
    assert len(inner.events) == 3


def _completion(status="on_time"):
    return TripCompletionEvent(
        trip_id="t1", route_id="2-BEG", service_date="2026-08-01",
        scheduled_terminus_arrival=datetime.now(timezone.utc),
        actual_terminus_arrival=datetime.now(timezone.utc),
        delay_seconds=60, status=status,
    )


def test_event_logs_wraps_all_five_and_still_persists():
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    discrepancy_inner = _FakeEventLog()
    ghost_inner = _FakeEventLog()
    gap_inner = _FakeEventLog()
    completion_inner = _FakeEventLog()
    delay_observation_inner = _FakeEventLog()

    discrepancy_log, ghost_log, gap_log, completion_log, delay_observation_log = metrics.event_logs(
        discrepancy_inner, ghost_inner, gap_inner, completion_inner, delay_observation_inner,
    )
    discrepancy_log.record(_discrepancy())
    ghost_log.record(_ghost(loop_contained=True))
    completion_log.record(_completion(status="late"))
    delay_observation_log.record(object())

    assert registry.get_sample_value("traintracker_discrepancy_events_total") == 1.0
    assert registry.get_sample_value(
        "traintracker_ghost_events_total", {"loop_contained": "true"}
    ) == 1.0
    assert registry.get_sample_value(
        "traintracker_trip_completions_total", {"status": "late"}
    ) == 1.0
    assert registry.get_sample_value("traintracker_delay_observations_total") == 1.0
    assert discrepancy_inner.events and ghost_inner.events and completion_inner.events
    assert delay_observation_inner.events
    assert gap_inner.events == []  # untouched, nothing recorded on it yet


def test_record_cycle_sets_result_counter_and_gauges():
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    breaker = CircuitBreaker()
    result = CycleResult(ok=True, changed_feeds=frozenset(), lowest_remaining=42)

    metrics.record_cycle(result, breaker)

    assert registry.get_sample_value("traintracker_poll_cycles_total", {"result": "ok"}) == 1.0
    assert registry.get_sample_value("traintracker_rate_limit_remaining") == 42.0
    assert registry.get_sample_value("traintracker_backoff_active") == 0.0


def test_record_cycle_marks_backoff_active_when_breaker_is_escalated():
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    breaker = CircuitBreaker()
    breaker.record_failure(datetime.now(timezone.utc))
    result = CycleResult(ok=False, changed_feeds=frozenset(), lowest_remaining=None)

    metrics.record_cycle(result, breaker)

    assert registry.get_sample_value("traintracker_poll_cycles_total", {"result": "error"}) == 1.0
    assert registry.get_sample_value("traintracker_backoff_active") == 1.0
    # No throttle window reported this cycle -- gauge is left at its default (0),
    # not fabricated from nothing.
    assert registry.get_sample_value("traintracker_rate_limit_remaining") == 0.0


def test_record_feed_ages_only_sets_gauge_for_feeds_seen_at_least_once():
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    seen_at = datetime(2026, 7, 21, 10, 0, 0, tzinfo=timezone.utc)

    def last_changed_at(feed):
        return seen_at if feed == Feed.TRIP_UPDATES else None

    metrics.record_feed_ages((Feed.TRIP_UPDATES, Feed.VEHICLE_POSITIONS), last_changed_at)

    assert registry.get_sample_value(
        "traintracker_feed_last_changed_timestamp_seconds", {"feed": Feed.TRIP_UPDATES.value}
    ) == seen_at.timestamp()
    assert registry.get_sample_value(
        "traintracker_feed_last_changed_timestamp_seconds", {"feed": Feed.VEHICLE_POSITIONS.value}
    ) is None


def test_staleness_threshold_matches_the_settled_decision():
    assert STALENESS_THRESHOLD_S == 300


def _tracked(trip_id: str, status: str) -> TrackedTrainView:
    return TrackedTrainView(
        trip_id=trip_id, status=status, last_seen_at=None,
        last_position=None, last_touched_at=None,
    )


def test_record_tracked_trips_counts_by_status_and_zeroes_absent_ones():
    registry = CollectorRegistry()
    metrics = Metrics(registry)

    metrics.record_tracked_trips((
        _tracked("t1", "live"), _tracked("t2", "live"), _tracked("t3", "ghost"),
    ))

    assert registry.get_sample_value("traintracker_tracked_trips", {"status": "live"}) == 2.0
    assert registry.get_sample_value("traintracker_tracked_trips", {"status": "ghost"}) == 1.0
    # No coasting trips this call -- must read as a real 0, not a missing
    # series (same "or vector(0)" concern as the rate-limit alert).
    assert registry.get_sample_value("traintracker_tracked_trips", {"status": "coasting"}) == 0.0


def test_record_tracked_trips_overwrites_previous_call_not_accumulates():
    registry = CollectorRegistry()
    metrics = Metrics(registry)

    metrics.record_tracked_trips((_tracked("t1", "ghost"), _tracked("t2", "ghost")))
    metrics.record_tracked_trips((_tracked("t1", "ghost"),))

    assert registry.get_sample_value("traintracker_tracked_trips", {"status": "ghost"}) == 1.0


def test_record_briefing_sent_counts():
    registry = CollectorRegistry()
    metrics = Metrics(registry)

    metrics.record_briefing_sent()
    metrics.record_briefing_sent()

    assert registry.get_sample_value("traintracker_briefings_sent_total") == 2.0


def test_join_pct_is_unknown_until_the_first_check():
    registry = CollectorRegistry()
    Metrics(registry)
    assert math.isnan(registry.get_sample_value("traintracker_static_join_pct"))


def test_join_pct_prefers_the_fallback_inclusive_share():
    registry = CollectorRegistry()
    metrics = Metrics(registry)
    check = JoinCheck(date(2026, 12, 25), 50, "digest", 0.0)

    metrics.record_join_check(check)
    assert registry.get_sample_value("traintracker_static_join_pct") == 0.0

    metrics.record_join_check(check, 98.0)
    assert registry.get_sample_value("traintracker_static_join_pct") == 98.0


def test_completion_series_exist_before_any_completion():
    registry = CollectorRegistry()
    Metrics(registry)
    for status in ("on_time", "late", "cancelled", "undetermined_gap"):
        assert registry.get_sample_value("traintracker_trip_completions_total", {"status": status}) == 0.0


def test_static_refresh_timestamp_follows_the_marker(tmp_path):
    registry = CollectorRegistry()
    marker = tmp_path / "marker"
    Metrics(registry).watch_static_refresh(marker)
    name = "traintracker_static_refresh_success_timestamp_seconds"
    assert registry.get_sample_value(name) == 0.0

    marker.touch()
    os.utime(marker, (1234, 1234))
    assert registry.get_sample_value(name) == 1234.0
