import asyncio
import random
import shutil
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from prometheus_client import CollectorRegistry

from traintracker.bus import live_route
from traintracker.bus.loop import BusPollLoop
from traintracker.bus.metrics import BusMetrics
from traintracker.gateway.client import Feed, FeedResponse, GatewayAuthError, ThrottleWindow


class FakeGateway:
    def __init__(self, replies):
        self.replies = replies
        self.calls = []

    async def fetch(self, feed):
        self.calls.append(feed)
        reply = self.replies[feed]
        if isinstance(reply, Exception):
            raise reply
        return FeedResponse(feed, reply, (ThrottleWindow(30, "throttle", 21),))


class FakeBuffer:
    def __init__(self):
        self.feeds = []

    def record(self, feed, at, payload):
        self.feeds.append(feed)


@pytest.fixture
def first_polls(polls):
    replies, latest = {}, None
    for feed, at, payload in polls:
        if Feed(feed) not in replies:
            replies[Feed(feed)] = payload
            latest = at
    return replies, latest


@pytest.fixture
def index_dir(tmp_path, index_path):
    shutil.copy(index_path, tmp_path / index_path.name)
    return tmp_path


def _loop(replies, index_dir, buffer=None):
    registry = CollectorRegistry()
    gateway = FakeGateway(replies)
    return BusPollLoop(gateway, index_dir, BusMetrics(registry), buffer), gateway, registry


async def test_a_good_cycle_updates_state_metrics_and_buffer(first_polls, index_dir):
    replies, now = first_polls
    buffer = FakeBuffer()
    loop, gateway, registry = _loop(replies, index_dir, buffer)
    result = await loop.run_cycle(now)
    assert result.healthy
    assert result.lowest_remaining == 21
    assert gateway.calls == [Feed.TRIP_UPDATES, Feed.VEHICLE_POSITIONS]
    assert buffer.feeds == ["trip-updates", "vehicle-positions"]
    assert registry.get_sample_value("traintracker_bus_live_buses") == len(loop.state.buses) > 0
    assert registry.get_sample_value("traintracker_bus_match_pct") == 100


async def test_trips_are_counted_once_and_repeat_payloads_not_buffered(first_polls, index_dir):
    replies, now = first_polls
    buffer = FakeBuffer()
    loop, _, registry = _loop(replies, index_dir, buffer)

    def seen():
        return sum(
            s.value for m in registry.collect() for s in m.samples
            if s.name == "traintracker_bus_trips_seen_total"
        )

    await loop.run_cycle(now)
    after_first = seen()
    await loop.run_cycle(now + timedelta(seconds=1))
    assert seen() == after_first > 0
    assert len(buffer.feeds) == 2


async def test_positions_failing_alone_is_still_healthy(first_polls, index_dir):
    replies, now = first_polls
    replies = {**replies, Feed.VEHICLE_POSITIONS: httpx.ConnectError("down")}
    loop, _, _ = _loop(replies, index_dir)
    assert (await loop.run_cycle(now)).healthy
    assert not loop.breaker.backoff_active


async def test_trip_updates_failing_backs_off_slower_than_normal(first_polls, index_dir):
    replies, now = first_polls
    replies = {**replies, Feed.TRIP_UPDATES: httpx.ConnectError("down")}
    loop, _, _ = _loop(replies, index_dir)
    assert not (await loop.run_cycle(now)).healthy
    assert loop.next_interval(now) >= 48


async def test_applying_feeds_runs_off_the_event_loop(first_polls, index_dir, monkeypatch):
    replies, now = first_polls
    loop, _, _ = _loop(replies, index_dir)
    release = threading.Event()

    def slow_apply(self, feed, payload, at):
        release.wait(timeout=10)
        return True

    monkeypatch.setattr(BusPollLoop, "_apply", slow_apply)
    cycle = asyncio.create_task(loop.run_cycle(now))
    await asyncio.sleep(0.1)  # let the cycle reach the blocking apply
    # Would expire if the apply still ran on this loop.
    await asyncio.wait_for(asyncio.sleep(0.2), timeout=2)
    release.set()
    assert (await asyncio.wait_for(cycle, timeout=15)).healthy


async def test_a_rejected_key_stops_the_cycle(index_dir):
    loop, gateway, registry = _loop({Feed.TRIP_UPDATES: GatewayAuthError(401)}, index_dir)
    result = await loop.run_cycle(datetime.now(timezone.utc))
    assert result.auth_rejected and not result.healthy
    assert gateway.calls == [Feed.TRIP_UPDATES]
    assert registry.get_sample_value("traintracker_bus_auth_rejected") == 1


async def test_malformed_payload_does_not_crash(first_polls, index_dir):
    replies, now = first_polls
    loop, _, _ = _loop({**replies, Feed.TRIP_UPDATES: b"\xff\xff\xff"}, index_dir)
    assert not (await loop.run_cycle(now)).healthy


async def test_runs_without_an_index_and_picks_one_up(first_polls, index_path, tmp_path):
    replies, now = first_polls
    loop, _, registry = _loop(replies, tmp_path)
    await loop.run_cycle(now)
    assert registry.get_sample_value("traintracker_bus_match_pct") == 0
    assert registry.get_sample_value("traintracker_bus_index_days_ahead") == -1
    shutil.copy(index_path, tmp_path / index_path.name)
    await loop.run_cycle(now + timedelta(seconds=30))
    assert registry.get_sample_value("traintracker_bus_match_pct") == 100


async def test_a_corrupt_new_index_keeps_the_old_one(first_polls, index_dir):
    replies, now = first_polls
    loop, _, registry = _loop(replies, index_dir)
    await loop.run_cycle(now)
    (index_dir / "bus-index-20270101T000000Z.db").write_bytes(b"not a database, not at all")
    await loop.run_cycle(now + timedelta(seconds=30))
    assert loop.indexes.current is not None
    assert registry.get_sample_value("traintracker_bus_match_pct") == 100


async def test_a_failed_switch_keeps_the_old_index_and_is_retried(first_polls, index_dir, index_path, monkeypatch):
    replies, now = first_polls
    loop, _, registry = _loop(replies, index_dir)
    await loop.run_cycle(now)
    old = loop.view.timetable_version
    shutil.copy(index_path, index_dir / "bus-index-20270101T000000Z.db")

    real = live_route.Catalogue

    def broken(index):
        if "20270101" in index.path.name:
            raise OSError("disk")
        return real(index)

    monkeypatch.setattr(live_route, "Catalogue", broken)
    await loop.run_cycle(now + timedelta(seconds=30))
    assert loop.view.timetable_version == old
    route = loop.view.catalogue.find("580")
    assert loop.view.live(route, 0, now).buses
    assert registry.get_sample_value("traintracker_bus_match_pct") == 100

    monkeypatch.setattr(live_route, "Catalogue", real)
    await loop.run_cycle(now + timedelta(seconds=60))
    assert loop.view.timetable_version == "20270101T000000Z"


@pytest.mark.parametrize(
    ("utc", "low", "high"),
    [
        (datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc), 27, 33),  # 08:00 local
        (datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc), 57, 63),  # 02:00 local
        (datetime(2026, 12, 20, 18, 30, tzinfo=timezone.utc), 27, 33),  # 05:30 local
    ],
)
def test_pace(index_dir, utc, low, high):
    loop, _, _ = _loop({}, index_dir)
    assert low <= loop.next_interval(utc, random.Random(1)) <= high
