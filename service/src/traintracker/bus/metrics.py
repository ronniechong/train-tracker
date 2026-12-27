from __future__ import annotations

from datetime import datetime, timedelta

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Gauge, Histogram

from ..gateway.client import Feed
from ..gtfs.gtfstime import service_date_for_instant
from .index import BusIndex
from .matcher import LiveTripRef, MatchMethod
from .state import BusState


class BusMetrics:
    def __init__(self, registry: CollectorRegistry = REGISTRY):
        self.poll_cycles = Counter(
            "traintracker_bus_poll_cycles_total", "Poll cycles by result", ["result"], registry=registry
        )
        self.fetch_failures = Counter(
            "traintracker_bus_fetch_failures_total", "Failed fetches by feed", ["feed"], registry=registry
        )
        self.stale_polls = Counter(
            "traintracker_bus_out_of_order_polls_total",
            "Polls ignored because the header was not newer than the last one", ["feed"], registry=registry,
        )
        self.feed_changed = Gauge(
            "traintracker_bus_feed_last_changed_timestamp_seconds",
            "When this feed's header timestamp last advanced", ["feed"], registry=registry,
        )
        self.rate_limit_remaining = Gauge(
            "traintracker_bus_rate_limit_remaining", "Lowest remaining count this cycle", registry=registry
        )
        self.auth_rejected = Gauge(
            "traintracker_bus_auth_rejected", "1 while the API is rejecting the key", registry=registry
        )
        self.backoff_active = Gauge(
            "traintracker_bus_backoff_active", "1 while the circuit breaker is backing off", registry=registry
        )
        self.live_buses = Gauge("traintracker_bus_live_buses", "Buses with a current position", registry=registry)
        self.off_route = Gauge(
            "traintracker_bus_off_route_buses", "Matched buses over 100m from their route line", registry=registry
        )
        self.trips_seen = Counter(
            "traintracker_bus_trips_seen_total",
            "Distinct trips seen with a live position, by how they were matched", ["method"], registry=registry,
        )
        self.match_pct = Gauge(
            "traintracker_bus_match_pct", "Share of current live buses matched to a timetable trip", registry=registry
        )
        self.position_age = Histogram(
            "traintracker_bus_position_age_seconds", "Age of positions when polled",
            buckets=(15, 30, 45, 60, 90, 120, 180, 300), registry=registry,
        )
        self.index_last_day = Gauge(
            "traintracker_bus_index_days_ahead", "Service days covered after today", registry=registry
        )
        self.raw_bytes = Counter(
            "traintracker_bus_raw_feed_bytes_total", "Raw payload bytes buffered", ["feed"], registry=registry
        )
        self.raw_errors = Counter(
            "traintracker_bus_raw_feed_write_errors_total", "Failed raw buffer writes", registry=registry
        )
        # Same names as the rail pollers', so the shared alerts and panels cover this job too.
        self.http_requests = Counter(
            "traintracker_http_requests_total", "HTTP requests by route template, method and status",
            ["route", "method", "status"], registry=registry,
        )
        self.http_duration = Histogram(
            "traintracker_http_request_duration_seconds", "Time to first byte by route template and method",
            ["route", "method"], registry=registry,
        )
        self._counted: set[LiveTripRef] = set()
        self._counted_from = ""
        for method in MatchMethod:
            self.trips_seen.labels(method=method.value)

    def record_http_request(self, route: str, method: str, status: int, duration_s: float) -> None:
        self.http_requests.labels(route=route, method=method, status=str(status)).inc()
        self.http_duration.labels(route=route, method=method).observe(duration_s)

    def record_raw_write(self, feed: str, payload_bytes: int | None) -> None:
        if payload_bytes is None:
            self.raw_errors.inc()
        else:
            self.raw_bytes.labels(feed=feed).inc(payload_bytes)

    def record_index(self, index: BusIndex | None, now: datetime) -> None:
        today = service_date_for_instant(now)
        self.index_last_day.set((index.last_service_date - today).days if index else -1)

    def record_buses(self, state: BusState, now: datetime) -> None:
        buses = state.buses.values()
        matched = sum(b.match.trip is not None for b in buses)
        self.live_buses.set(len(buses))
        self.off_route.set(sum(bool(b.off_route) for b in buses))
        self.match_pct.set(100 * matched / len(buses) if buses else float("nan"))
        for bus in buses:
            self.position_age.observe(max(0.0, now.timestamp() - bus.position.reported_at))
            ref = bus.position.ref
            if ref not in self._counted:
                self._counted.add(ref)
                self.trips_seen.labels(method=bus.match.method.value).inc()

        oldest = (service_date_for_instant(now) - timedelta(days=2)).strftime("%Y%m%d")
        if oldest != self._counted_from:
            self._counted_from = oldest
            self._counted = {r for r in self._counted if r.start_date >= oldest}

    def record_feed_changed(self, feed: Feed, now: datetime) -> None:
        self.feed_changed.labels(feed=feed.value).set(now.timestamp())
