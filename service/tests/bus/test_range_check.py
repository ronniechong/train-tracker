from array import array
from datetime import date, datetime, timedelta, timezone

import pytest

from traintracker.bus.archive import pack_day, unpack_day
from traintracker.bus.arrival_range import ERRORS_S
from traintracker.bus.index import Shape
from traintracker.bus.range_check import Sample, band_of, fit, gates, groups, observed_arrivals, score
from traintracker.poller.raw_buffer import RawFeedBuffer, read_frames

T = 1_800_000_000.0
# 4km due east, a stop each km.
STEP = 1000 / (111_320 * 0.79015)
LINE = Shape(array("d", [-37.8] * 5), array("d", [145 + STEP * i for i in range(5)]), array("d", range(0, 5000, 1000)))
STOPS = [0.0, 1000.0, 2000.0, 3000.0, 4000.0]


def _track(speed_m_s=10, every=30, until=400):
    return {t: (-37.8, 145 + STEP * t * speed_m_s / 1000) for t in range(0, until + 1, every)}


def _sample(error, minutes=10, band="midday", trip="a", estimated=False, late_s=0.0, tracked=True):
    return Sample(minutes, T + minutes * 60, T, T + minutes * 60 + error, estimated, band, trip, late_s, tracked)


def test_arrivals_are_read_from_positions_at_the_stops_between_the_ends():
    found = observed_arrivals(_track(), LINE, STOPS)
    assert sorted(found) == [1, 2, 3]
    assert found[2] == pytest.approx(197, abs=2)


def test_no_arrival_is_claimed_across_a_gap_in_positions():
    track = {t: p for t, p in _track().items() if not 60 < t < 270}
    assert 1 not in observed_arrivals(track, LINE, STOPS)
    assert 3 in observed_arrivals(track, LINE, STOPS)


def test_fit_covers_the_middle_80_percent():
    assert fit([_sample(e) for e in range(-100, 300, 4)]) == ((600, -60, 260),)


def test_score_counts_early_buses_and_misses():
    table = ((600, -60, 120),)
    result = score([_sample(0), _sample(-300), _sample(600), _sample(60)], table)
    assert result["n"] == 4 and result["inside_pct"] == 50.0 and result["early_pct"] == 25.0


def test_gates_need_every_time_band():
    good = [_sample(0, band=b) for b in ("am_peak", "midday", "pm_peak", "evening_and_early")]
    assert False not in gates(good, ERRORS_S).values()
    assert not gates(good[1:], ERRORS_S)["inside >= 75% in every time band"]


def test_a_badly_served_group_fails_even_when_the_total_passes():
    bands = ("am_peak", "midday", "pm_peak", "evening_and_early")
    good = [_sample(0, band=b, trip=f"{b}{i}") for b in bands for i in range(100)]
    bad = [_sample(-1500, trip=f"late{i}", late_s=1500) for i in range(30)]
    result = gates(good + bad, ERRORS_S)
    assert result["inside >= 80%"] and result["inside >= 75%: within 3 min"]
    assert result["inside >= 75%: 10+ min late"] is False
    # One trip seen many times is still one trip.
    few = gates(good + [_sample(-1500, trip="late", late_s=1500)] * 30, ERRORS_S)
    assert few["inside >= 75%: 10+ min late"] is None


def test_every_sample_is_in_one_group_of_each_kind():
    found = groups([_sample(0, late_s=s, tracked=s > 0, estimated=s > 0) for s in (-181, -180, 179, 180, 599, 600)])
    assert {name: len(group) for name, group in found.items()} == {
        "stops in the feed": 2, "stops we filled in": 4, "live": 4, "predicted": 2,
        "3+ min early": 1, "within 3 min": 2, "3-10 min late": 2, "10+ min late": 1,
    }


def test_bands():
    assert [band_of(h) for h in (6, 7, 12, 16, 19)] == [
        "evening_and_early", "am_peak", "midday", "pm_peak", "evening_and_early"
    ]


def test_an_archived_day_reads_back_the_same(tmp_path):
    at = datetime(2026, 12, 21, 3, 0, 0, 500_000, tzinfo=timezone.utc)
    buffer = RawFeedBuffer(tmp_path / "raw", timedelta(days=3), frozenset({"trip-updates"}), lambda *a: None)
    for i in range(3):
        buffer.record("trip-updates", at + timedelta(seconds=30 * i), b"payload %d" % i)
    packed = pack_day(tmp_path / "raw", "trip-updates", date(2026, 12, 21), tmp_path / "day.xz")
    kept = list(read_frames(tmp_path / "raw", "trip-updates", at, at + timedelta(hours=1)))
    assert packed.frames == 3 and list(unpack_day(packed.path)) == kept
