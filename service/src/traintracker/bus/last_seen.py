"""When each route last had a live bus, kept across restarts. Some routes
never report positions, and the page has to say so."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from .catalogue import route_code
from .state import BusView

logger = logging.getLogger("traintracker.bus.last_seen")

SAVE_EVERY_S = 600


class LastSeen:
    def __init__(self, path: Path):
        self._path = path
        self._saved_at = 0.0
        self._seen: dict[str, int] = {}
        try:
            self._seen = {str(code): int(at) for code, at in json.loads(path.read_text()).items()}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError):
            logger.warning("ignoring an unreadable last-seen file")

    def record(self, buses: Iterable[BusView], now: datetime) -> None:
        for bus in buses:
            if bus.match.trip is not None:
                code = route_code(bus.match.trip.route_id)
                self._seen[code] = max(self._seen.get(code, 0), bus.position.reported_at)
        if now.timestamp() - self._saved_at >= SAVE_EVERY_S:
            self._saved_at = now.timestamp()
            self.save()

    def save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(self._seen))
            tmp.replace(self._path)
        except OSError:
            logger.warning("could not save the last-seen file", exc_info=True)

    def at(self, codes: Iterable[str]) -> int | None:
        return max((self._seen[c] for c in codes if c in self._seen), default=None)
