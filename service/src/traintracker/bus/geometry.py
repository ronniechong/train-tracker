"""Where a position falls on a route line."""

from __future__ import annotations

import math

from .index import Shape

_M_PER_DEGREE = 111_320.0
# A route that crosses or doubles back over itself has several near-equal
# closest points; within this margin, continuity decides.
_TIE_M = 15.0


def project(shape: Shape, lat: float, lon: float, near_m: float | None = None) -> tuple[float, float]:
    """(metres off the line, metres along it). `near_m` is the previous
    distance along, used to pick between near-equal points."""
    kx = _M_PER_DEGREE * math.cos(math.radians(lat))
    lats, lons, dists = shape.lat, shape.lon, shape.dist
    best_sq = limit_sq = math.inf
    found: list[tuple[float, float]] = []
    ax, ay = (lons[0] - lon) * kx, (lats[0] - lat) * _M_PER_DEGREE
    for i in range(1, len(lats)):
        bx, by = (lons[i] - lon) * kx, (lats[i] - lat) * _M_PER_DEGREE
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        u = 0.0 if length_sq == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length_sq))
        px, py = ax + u * dx, ay + u * dy
        off_sq = px * px + py * py
        if off_sq <= limit_sq:
            found.append((off_sq, dists[i - 1] + u * (dists[i] - dists[i - 1])))
            if off_sq < best_sq:
                best_sq = off_sq
                limit_sq = (math.sqrt(off_sq) + _TIE_M) ** 2
        ax, ay = bx, by
    if near_m is None:
        return math.sqrt(best_sq), min(found)[1]
    ties = (along for off_sq, along in found if off_sq <= limit_sq)
    return math.sqrt(best_sq), min(ties, key=lambda along: abs(along - near_m))
