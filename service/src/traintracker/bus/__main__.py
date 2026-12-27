"""The metro bus poll loop: `python -m traintracker.bus`.

Also serves the bus API, which reads what the loop has already collected and
never fetches in response to a request.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import uvicorn
from prometheus_client import start_http_server

from ..gateway.client import API_KEY_ENV, GatewayClient
from ..poller import healthcheck
from ..poller.raw_buffer import RawFeedBuffer
from ..redaction import configure_logging
from .app import create_bus_app
from .last_seen import LastSeen
from .loop import FEEDS, BusPollLoop
from .metrics import BusMetrics

logger = logging.getLogger("traintracker.bus")

DATA_DIR = Path("/data")
BASE_URL_ENV = "TT_BUS_API_BASE_URL"
DEFAULT_BASE_URL = "https://api.opendata.transport.vic.gov.au/opendata/public-transport/gtfs/realtime/v1/bus"
PING_URL_ENV = "TT_BUS_DEADMAN_PING_URL"
METRICS_PORT = 9111
API_PORT = 8200

# Safety limit only: the nightly archive job deletes each day once uploaded.
RAW_RETENTION = timedelta(days=3)


async def main() -> int:
    ping_url = os.environ.get(PING_URL_ENV, "")
    configure_logging(os.environ.get(API_KEY_ENV, ""), ping_url, level=logging.INFO)
    metrics = BusMetrics()
    start_http_server(METRICS_PORT)

    stop = asyncio.Event()
    event_loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        event_loop.add_signal_handler(sig, stop.set)

    raw_buffer = RawFeedBuffer(
        DATA_DIR / "raw", RAW_RETENTION, frozenset(f.value for f in FEEDS), metrics.record_raw_write
    )
    base_url = os.environ.get(BASE_URL_ENV) or DEFAULT_BASE_URL
    last_seen = LastSeen(DATA_DIR / "last_seen.json")
    async with GatewayClient(base_url_override=base_url) as gateway, httpx.AsyncClient() as ping_client:
        loop = BusPollLoop(gateway, DATA_DIR / "index", metrics, raw_buffer, last_seen=last_seen)
        app = create_bus_app(loop.view, loop.state, last_seen, metrics)
        server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=API_PORT, log_level="warning"))

        async def poll() -> None:
            while not stop.is_set():
                now = datetime.now(timezone.utc)
                result = await loop.run_cycle(now)
                if result.healthy and ping_url:
                    await healthcheck.ping(ping_client, ping_url)
                interval = loop.next_interval(now)
                logger.info(
                    "bus cycle ok=%s feeds=%d buses=%d backoff_active=%s next_in=%.0fs",
                    result.healthy, len(result.succeeded), len(loop.state.buses),
                    loop.breaker.backoff_active, interval,
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
            server.should_exit = True

        logger.info("bus poller starting (api on :%d)", API_PORT)
        # `_serve()`, not `serve()`, which would replace the signal handlers above.
        await asyncio.gather(poll(), server._serve())
    last_seen.save()
    logger.info("bus poller stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
