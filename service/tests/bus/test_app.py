import asyncio
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest

from traintracker.api.limits import RateLimiter
from traintracker.bus.app import create_bus_app
from traintracker.bus.feed import VehicleFeed, parse_trip_updates, parse_vehicle_positions
from traintracker.bus.last_seen import LastSeen
from traintracker.bus.live_route import RouteView
from traintracker.bus.matcher import LiveTripRef, TripMatcher
from traintracker.bus.state import BusState


class Client:
    """Runs the app in the calling thread, as production does: the timetable
    connection belongs to one thread, and starlette's TestClient uses another."""

    def __init__(self, app):
        self._app = app

    def _send(self, method, path):
        async def send():
            transport = httpx.ASGITransport(app=self._app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://bus") as client:
                return await client.request(method, path)

        return asyncio.run(send())

    def get(self, path):
        return self._send("GET", path)

    def post(self, path):
        return self._send("POST", path)


@pytest.fixture
def served(index, polls, tmp_path):
    state = BusState(TripMatcher())
    state.set_indexes(index, None)
    view = RouteView(state)
    view.set_index(index)
    for feed, at, payload in polls:
        if feed == "trip-updates":
            state.apply_trip_updates(parse_trip_updates(payload), at)
        else:
            state.apply_vehicle_positions(parse_vehicle_positions(payload), at)
    now = max(at for _, at, _ in polls)
    last_seen = LastSeen(tmp_path / "last_seen.json")
    last_seen.record(state.buses.values(), now)
    return state, view, last_seen, now


def _client(served, now=None, **kwargs):
    state, view, last_seen, at = served
    return Client(create_bus_app(view, state, last_seen, clock=lambda: now or at, **kwargs))


def test_routes_list(served):
    routes = _client(served).get("/api/bus/routes").json()["routes"]
    assert [r["number"] for r in routes] == ["200", "305", "580"]
    assert any(r["last_seen_at"] for r in routes)


def test_live_arrivals_refer_to_patterns_in_the_detail_response(served):
    client = _client(served)
    detail = client.get("/api/bus/routes/305/1").json()
    live = client.get("/api/bus/routes/305/1/live").json()
    patterns = {p["id"]: p for p in detail["patterns"]}
    assert all(p["line"] and p["stop_ids"] for p in patterns.values())
    assert {s for p in patterns.values() for s in p["stop_ids"]} == {s["stop_id"] for s in detail["stops"]}
    assert all("305" in {r["id"] for r in s["routes"]} for s in detail["stops"])
    assert live["stops"] and not live["positions"]["stale"]
    for stop in live["stops"]:
        for arrival in stop["arrivals"]:
            assert patterns[arrival["pattern_id"]]["stop_ids"][arrival["stop_index"]] == stop["stop_id"]


def test_buses_missing_from_the_timetable_are_counted_on_their_route(served):
    state, _, _, now = served
    client = _client(served)
    paths = [f"/api/bus/routes/{r}/{d}/live" for r, d in (("580", 0), ("580", 1), ("305", 1))]
    assert [client.get(p).json()["unlisted_buses"] for p in paths] == [0, 0, 0]
    shown = len(client.get(paths[0]).json()["buses"])
    known = next(iter(state.buses.values())).position
    extra = replace(known, vehicle_id="extra", ref=LiveTripRef("42-580--1-Extra-9999", "20261221", "03:33:00"))
    state.apply_vehicle_positions(
        VehicleFeed(state.vehicle_header + 1, (*(b.position for b in state.buses.values()), extra)), now
    )
    assert [client.get(p).json()["unlisted_buses"] for p in paths] == [1, 1, 0]
    assert len(client.get(paths[0]).json()["buses"]) == shown


def test_stale_feeds_are_reported(served):
    live = _client(served, served[3] + timedelta(minutes=10)).get("/api/bus/routes/580/0/live").json()
    assert live["positions"]["stale"] and live["predictions"]["stale"]


@pytest.mark.parametrize("path", ["999/0", "580/2", "580/2/live", "580'--/0/live"])
def test_unknown_routes_and_directions_are_404(served, path):
    assert _client(served).get(f"/api/bus/routes/{path}").status_code == 404


def test_no_timetable_is_503(tmp_path):
    state = BusState(TripMatcher())
    client = Client(create_bus_app(RouteView(state), state, LastSeen(tmp_path / "none.json")))
    assert client.get("/api/bus/routes").status_code == 503
    assert client.get("/api/bus/routes/580/0/live").status_code == 503
    assert client.get("/healthz").status_code == 200


def test_read_only_and_rate_limited(served):
    client = _client(served, rate_limiter=RateLimiter(max_per_ip=2))
    assert client.post("/api/bus/routes").status_code == 405
    assert client.get("/api/bus/routes").status_code == 200
    assert client.get("/api/bus/routes").status_code == 200
    assert client.get("/api/bus/routes").status_code == 429


def test_last_seen_survives_a_restart_and_a_broken_file(served, tmp_path):
    path = tmp_path / "last_seen.json"
    before = served[2].at(["580", "305", "200"])
    assert before and LastSeen(path).at(["580", "305", "200"]) == before
    path.write_text("[1")
    assert LastSeen(path).at(["580"]) is None
