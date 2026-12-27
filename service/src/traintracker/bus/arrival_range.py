"""How far off the feed's arrival predictions are, by minutes ahead.

Measured as actual arrival (from the bus's own positions) minus predicted, and
covering the middle 80%. Shown as a range because an exact minute is wrong too
often: only 64% of 10-minute predictions land within 2 minutes.
"""

from __future__ import annotations

import math
from bisect import bisect_left

MEASURED_FROM = "2026-12-19"
MEASURED_TO = "2026-12-22"

# (seconds ahead, 10th percentile error, 90th percentile error)
ErrorTable = tuple[tuple[int, int, int], ...]
ERRORS_S: ErrorTable = ((60, -37, 154), (300, -54, 207), (600, -57, 251), (1200, -41, 297))
# Not measured further out, where the feed is no better than the timetable.
MAX_AHEAD_S = ERRORS_S[-1][0]


def error_bounds(ahead_s: float, errors: ErrorTable = ERRORS_S) -> tuple[float, float]:
    points = [p[0] for p in errors]
    if ahead_s <= points[0]:
        return errors[0][1:]
    if ahead_s >= points[-1]:
        return errors[-1][1:]
    i = bisect_left(points, ahead_s)
    (x0, lo0, hi0), (x1, lo1, hi1) = errors[i - 1], errors[i]
    u = (ahead_s - x0) / (x1 - x0)
    return lo0 + u * (lo1 - lo0), hi0 + u * (hi1 - hi0)


def arrival_range(predicted: float, now: float, errors: ErrorTable = ERRORS_S) -> tuple[int, int] | None:
    """Epoch seconds rounded outward to whole minutes, or None beyond what
    was measured."""
    if predicted - now > MAX_AHEAD_S:
        return None
    low, high = error_bounds(predicted - now, errors)
    earliest = max(math.floor((predicted + low) / 60), math.floor(now / 60)) * 60
    return earliest, max(math.ceil((predicted + high) / 60) * 60, earliest + 60)
