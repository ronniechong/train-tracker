from array import array
from datetime import date, datetime, timedelta, timezone

import pytest

from traintracker.bus.archive import pack_day, unpack_day
from traintracker.bus.arrival_range import ERRORS_S
from traintracker.bus.index import Shape
from traintracker.bus.range_check import Sample, band_of, fit, gates, observed_arrivals, score
from traintracker.poller.raw_buffer import RawFeedBuffer, read_frames

T = 1_800_000_000.0
# 4km due east, a stop each km.
STEP = 1000 / (111_320 * 0.79015)
LINE = Shape(array("d", [-37.8] * 5), array("d", [145 + STEP * i for i in range(5)]), array("d", range(0, 5000, 1000)))
STOPS = [0.0, 1000.0, 2000.0, 3000.0, 4000.0]


def _track(speed_m_s=10, every=30, until=400):
    return {t: (-37.8, 145 + STEP * t * speed_m_s / 1000) for t in range(0, until + 1, every)}


def _sample(error, minutes=10, band="midday"):
    return Sample(minutes, T + minutes * 60, T, T + minutes * 60 + error, False, band)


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
    assert all(gates(good, ERRORS_S).values())
    assert not gates(good[1:], ERRORS_S)["inside >= 75% in every time band"]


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
