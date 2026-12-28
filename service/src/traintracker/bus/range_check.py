"""Scores arrival ranges against what buses did. Actual arrivals come from the
buses' own positions, so the predictions are not marking their own work."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .arrival_range import ErrorTable, arrival_range
from .geometry import project
from .index import Shape

MAX_OFF_ROUTE_M = 50.0
# Longest gap between the two positions either side of a stop.
MAX_GAP_S = 120
MAX_STEP_M = 3000.0
STOP_MARGIN_M = 30.0

HORIZONS_MIN = (1, 3, 5, 10, 15, 20)
BANDS = ("am_peak", "midday", "pm_peak", "evening_and_early")

# A small group can be badly served while the total still passes. Below this
# many trips a group's score is noise, so it is reported but not judged.
MIN_GROUP_TRIPS = 30
MIN_GROUP_INSIDE_PCT = 75
VERY_LATE_S = 600


@dataclass(frozen=True, slots=True)
class Sample:
    minutes: int
    predicted: float
    shown_at: float
    actual: float
    estimated: bool
    band: str
    trip: str
    # How late the feed says the bus will be at this stop.
    claimed_late_s: float
    # The bus was reporting a position when the prediction was shown.
    tracked: bool

    @property
    def error_s(self) -> float:
        return self.actual - self.predicted


def band_of(hour: int) -> str:
    if 7 <= hour < 10:
        return "am_peak"
    if 10 <= hour < 16:
        return "midday"
    return "pm_peak" if 16 <= hour < 19 else "evening_and_early"


def observed_arrivals(track: dict[int, tuple[float, float]], shape: Shape, stop_dists: list[float]) -> dict[int, float]:
    """Stop index -> when the bus reached it. Skips the first and last stops,
    where a bus waiting looks the same as one arriving."""
    points: list[tuple[int, float]] = []
    for at in sorted(track):
        off, along = project(shape, *track[at], points[-1][1] if points else None)
        if off <= MAX_OFF_ROUTE_M:
            points.append((at, along))
    found = {}
    j = 0
    for i, dist in enumerate(stop_dists[1:-1], start=1):
        target = dist - STOP_MARGIN_M
        while j + 1 < len(points) and points[j + 1][1] < target:
            j += 1
        if j + 1 >= len(points):
            break
        (t0, a0), (t1, a1) = points[j], points[j + 1]
        if a0 < target <= a1 and t1 - t0 <= MAX_GAP_S and a1 - a0 < MAX_STEP_M:
            found[i] = t0 + (t1 - t0) * (target - a0) / (a1 - a0)
    return found


def groups(samples: Iterable[Sample]) -> dict[str, list[Sample]]:
    """Kinds of arrival that may be less reliable than the total suggests."""
    found: dict[str, list[Sample]] = {
        name: [] for name in (
            "stops in the feed", "stops we filled in", "live", "predicted",
            "3+ min early", "within 3 min", "3-10 min late", "10+ min late",
        )
    }
    for s in samples:
        found["stops we filled in" if s.estimated else "stops in the feed"].append(s)
        found["live" if s.tracked else "predicted"].append(s)
        late = s.claimed_late_s
        found[
            "3+ min early" if late < -180 else "within 3 min" if late < 180
            else "3-10 min late" if late < VERY_LATE_S else "10+ min late"
        ].append(s)
    return found


def percentile(ordered: list[float], q: float) -> float:
    return ordered[min(int(q * len(ordered)), len(ordered) - 1)]


def fit(samples: Iterable[Sample]) -> ErrorTable:
    by_horizon: dict[int, list[float]] = {}
    for s in samples:
        by_horizon.setdefault(s.minutes, []).append(s.error_s)
    return tuple(
        (minutes * 60, round(percentile(errors, 0.1)), round(percentile(errors, 0.9)))
        for minutes, errors in sorted((m, sorted(e)) for m, e in by_horizon.items())
    )


def score(samples: Iterable[Sample], table: ErrorTable) -> dict[str, float | int]:
    n = inside = early = 0
    widths = []
    trips = set()
    for s in samples:
        window = arrival_range(s.predicted, s.shown_at, table)
        if window is None:
            continue
        n += 1
        trips.add(s.trip)
        early += s.actual < window[0]
        inside += window[0] <= s.actual <= window[1]
        widths.append(window[1] - window[0])
    if not n:
        return {"n": 0, "trips": 0}
    return {
        "n": n,
        "trips": len(trips),
        "inside_pct": round(100 * inside / n, 1),
        "early_pct": round(100 * early / n, 1),
        "median_width_min": round(percentile(sorted(widths), 0.5) / 60, 1),
    }


def gates(samples: list[Sample], table: ErrorTable) -> dict[str, bool | None]:
    """None: too few trips to judge."""
    overall = score(samples, table)
    bands = [score([s for s in samples if s.band == b], table) for b in BANDS]
    at_ten = score([s for s in samples if s.minutes == 10], table)
    results: dict[str, bool | None] = {
        "inside >= 80%": overall.get("inside_pct", 0) >= 80,
        "inside >= 75% in every time band": all(b.get("inside_pct", 0) >= 75 for b in bands),
        "early <= 10%": overall.get("early_pct", 100) <= 10,
        "width at 10 min <= 6 min": at_ten.get("median_width_min", 99) <= 6,
    }
    for name, group in groups(samples).items():
        result = score(group, table)
        results[f"inside >= {MIN_GROUP_INSIDE_PCT}%: {name}"] = (
            result["inside_pct"] >= MIN_GROUP_INSIDE_PCT if result["trips"] >= MIN_GROUP_TRIPS else None
        )
    return results
