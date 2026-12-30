"""One poll cycle: fetch both feeds, buffer the raw payloads, update state."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.protobuf.message import DecodeError

from ..gateway.client import Feed, GatewayAuthError, GatewayClient, GatewayError
from ..gtfs.gtfstime import MELBOURNE_TZ, service_date_for_instant
from ..poller.breaker import CircuitBreaker
from ..poller.raw_buffer import RawFeedBuffer
from .feed import parse_trip_updates, parse_vehicle_positions
from .index import BusIndex, index_files
from .last_seen import LastSeen
from .live_route import RouteView
from .matcher import TripMatcher
from .metrics import BusMetrics
from .state import BusState

logger = logging.getLogger("traintracker.bus.loop")

# Trip updates first: they say when a trip ends, which decides whether a
# stale position is a finished bus.
FEEDS: tuple[Feed, ...] = (Feed.TRIP_UPDATES, Feed.VEHICLE_POSITIONS)

INTERVAL_S = 30.0
QUIET_INTERVAL_S = 60.0
JITTER_S = 3.0
QUIET_HOURS = range(1, 4)  # 01:00-03:59 local
# The shared ladder's first step (10s) would be faster than our normal pace.
BACKOFF_LADDER_S = (30.0, 60.0, 120.0, 300.0)


@dataclass(frozen=True)
class BusCycleResult:
    succeeded: frozenset[Feed]
    auth_rejected: bool = False
    lowest_remaining: int | None = None

    @property
    def healthy(self) -> bool:
        """Positions routinely fail overnight on their own, so trip updates
        decide whether the poller counts as working."""
        return Feed.TRIP_UPDATES in self.succeeded


class IndexWatcher:
    """Opens new index files as the nightly build drops them in.

    A retired index stays open until the next check: a request in flight can
    still be reading it. Only the poll worker calls `check`, never handlers.
    """

    def __init__(self, index_dir: Path, on_change: Callable[[BusIndex | None, BusIndex | None], None]):
        self._dir = index_dir
        self._on_change = on_change
        self._open: dict[Path, BusIndex] = {}
        self._wanted: list[Path] = []
        self._retired: list[BusIndex] = []

    @property
    def current(self) -> BusIndex | None:
        return self._open.get(self._wanted[0]) if self._wanted else None

    def check(self) -> bool:
        for index in self._retired:
            index.close()
        self._retired = []
        wanted = index_files(self._dir)[:2]
        if wanted == self._wanted:
            return False
        opened: dict[Path, BusIndex] = {}
        try:
            for path in wanted:
                opened[path] = self._open.get(path) or BusIndex(path)
            self._announce(opened, wanted)
        except Exception:
            # Readers may have switched part-way. Put them back before closing
            # what they could be holding; the next check tries again.
            self._announce(self._open, self._wanted)
            self._close(opened, keep=self._open)
            raise
        retired, self._open, self._wanted = self._open, opened, wanted
        self._retired = [index for path, index in retired.items() if path not in opened]
        logger.info("using timetable index %s", wanted[0].name if wanted else "none")
        return True

    def _announce(self, indexes: dict[Path, BusIndex], order: list[Path]) -> None:
        current, previous = ([indexes[p] for p in order] + [None, None])[:2]
        self._on_change(current, previous)

    @staticmethod
    def _close(indexes: dict[Path, BusIndex], keep: dict[Path, BusIndex]) -> None:
        for path, index in indexes.items():
            if path not in keep:
                index.close()


class BusPollLoop:
    def __init__(
        self,
        gateway: GatewayClient,
        index_dir: Path,
        metrics: BusMetrics,
        raw_buffer: RawFeedBuffer | None = None,
        breaker: CircuitBreaker | None = None,
        last_seen: LastSeen | None = None,
    ):
        self._gateway = gateway
        self._metrics = metrics
        self._raw_buffer = raw_buffer
        self._matcher = TripMatcher()
        self.state = BusState(self._matcher)
        self.breaker = breaker or CircuitBreaker(ladder=BACKOFF_LADDER_S)
        self.view = RouteView(self.state)
        self._last_seen = last_seen
        self.indexes = IndexWatcher(index_dir, self._set_indexes)
        self._pruned_on: date | None = None

    def _set_indexes(self, current: BusIndex | None, previous: BusIndex | None) -> None:
        self.state.set_indexes(current, previous)
        self.view.set_index(current)

    async def run_cycle(self, now: datetime) -> BusCycleResult:
        auth_rejected = False
        lowest: int | None = None
        payloads: dict[Feed, bytes] = {}
        for feed in FEEDS:
            try:
                response = await self._gateway.fetch(feed)
            except GatewayAuthError:
                auth_rejected = True
                self._metrics.fetch_failures.labels(feed=feed.value).inc()
                break
            except (GatewayError, httpx.HTTPError) as exc:
                logger.warning("request failed on %s: %s", feed.value, type(exc).__name__)
                self._metrics.fetch_failures.labels(feed=feed.value).inc()
                continue
            for window in response.throttle:
                lowest = window.remaining if lowest is None else min(lowest, window.remaining)
            payloads[feed] = response.payload

        # Everything after the fetches is synchronous and takes over a second
        # at peak, so it runs in a worker thread: this loop also serves the
        # API, and a blocked cycle showed up as request latency. Readers on
        # the loop see each state field swap atomically (state, matcher and
        # view all publish whole objects, never partial writes).
        succeeded = await asyncio.to_thread(self._apply_cycle, payloads, now)
        result = BusCycleResult(frozenset(succeeded), auth_rejected, lowest)
        if result.healthy:
            self.breaker.record_success(now, lowest)
        else:
            self.breaker.record_failure(now)
        self._record(result, now)
        return result

    def _apply_cycle(self, payloads: dict[Feed, bytes], now: datetime) -> set[Feed]:
        """The blocking half of a cycle, on a worker thread: index swap,
        parsing, state and all writes to disk."""
        try:
            self.indexes.check()
        except Exception:
            # Keep polling on the index already open.
            logger.exception("could not open the newest timetable index")

        succeeded: set[Feed] = set()
        for feed in FEEDS:
            payload = payloads.get(feed)
            if payload is None:
                continue
            try:
                applied = self._apply(feed, payload, now)
            except DecodeError:
                logger.warning("malformed payload on %s", feed.value)
                self._metrics.fetch_failures.labels(feed=feed.value).inc()
                continue
            succeeded.add(feed)
            if applied:
                self._metrics.record_feed_changed(feed, now)
                if self._raw_buffer is not None:
                    self._raw_buffer.record(feed.value, now, payload)
            else:
                self._metrics.stale_polls.labels(feed=feed.value).inc()

        self.state.expire(now)
        self._prune(now)
        self.view.refresh()
        if self._last_seen is not None:
            self._last_seen.record(self.state.buses.values(), now)
        self._metrics.record_buses(self.state, now)
        self._metrics.record_index(self.indexes.current, now)
        return succeeded

    def _apply(self, feed: Feed, payload: bytes, now: datetime) -> bool:
        if feed is Feed.TRIP_UPDATES:
            return self.state.apply_trip_updates(parse_trip_updates(payload), now)
        return self.state.apply_vehicle_positions(parse_vehicle_positions(payload), now)

    def _prune(self, now: datetime) -> None:
        today = service_date_for_instant(now)
        if today != self._pruned_on:
            self._pruned_on = today
            self._matcher.prune(today)

    def _record(self, result: BusCycleResult, now: datetime) -> None:
        self._metrics.poll_cycles.labels(result="ok" if result.healthy else "error").inc()
        self._metrics.auth_rejected.set(result.auth_rejected)
        self._metrics.backoff_active.set(self.breaker.backoff_active)
        if result.lowest_remaining is not None:
            self._metrics.rate_limit_remaining.set(result.lowest_remaining)

    def next_interval(self, now: datetime, rng: random.Random | None = None) -> float:
        if self.breaker.backoff_active:
            return self.breaker.next_interval()
        quiet = now.astimezone(ZoneInfo(MELBOURNE_TZ)).hour in QUIET_HOURS
        base = QUIET_INTERVAL_S if quiet else INTERVAL_S
        return base + (rng or random).uniform(-JITTER_S, JITTER_S)
