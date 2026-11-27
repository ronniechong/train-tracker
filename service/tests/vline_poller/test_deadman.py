from traintracker.gateway.client import Feed
from traintracker.poller.loop import CycleResult
from traintracker.vline_poller.__main__ import should_ping_deadman


def _result(ok: bool, succeeded: set[Feed], auth_rejected: bool = False) -> CycleResult:
    return CycleResult(
        ok=ok, changed_feeds=frozenset(), lowest_remaining=None,
        succeeded_feeds=frozenset(succeeded), auth_rejected=auth_rejected,
    )


def test_pings_on_a_fully_ok_cycle():
    assert should_ping_deadman(_result(True, {Feed.TRIP_UPDATES, Feed.VEHICLE_POSITIONS}))


def test_pings_when_only_vehicle_positions_failed():
    assert should_ping_deadman(_result(False, {Feed.TRIP_UPDATES}))


def test_no_ping_when_trip_updates_failed():
    assert not should_ping_deadman(_result(False, {Feed.VEHICLE_POSITIONS}))


def test_no_ping_on_auth_rejection_even_if_trip_updates_landed():
    assert not should_ping_deadman(_result(False, {Feed.TRIP_UPDATES}, auth_rejected=True))
