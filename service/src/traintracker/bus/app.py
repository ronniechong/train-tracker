"""The bus API: read-only, one route and direction at a time. Requests read
memory and the local timetable index, and can never cause an upstream fetch."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..api.app import _client_ip, _cors_origins
from ..api.http_metrics import HttpMetricsMiddleware
from ..api.limits import RateLimiter, RateLimitExceeded
from ..gtfs.gtfstime import MELBOURNE_TZ
from . import arrival_range
from .catalogue import PatternStop, Route
from .last_seen import LastSeen
from .live_route import ArrivalState, RouteView
from .metrics import BusMetrics
from .state import BusState

logger = logging.getLogger("traintracker.bus.app")


class BusDirection(BaseModel):
    id: int
    destinations: list[str]


class BusRoute(BaseModel):
    id: str
    number: str
    name: str
    directions: list[BusDirection]
    # None: no live bus has been seen since tracking began.
    last_seen_at: datetime | None


class BusRoutesResponse(BaseModel):
    generated_at: datetime
    routes: list[BusRoute]


class BusStopRoute(BaseModel):
    id: str
    number: str


class BusStop(BaseModel):
    stop_id: str
    name: str
    lat: float
    lon: float
    bay: str | None
    url: str | None
    near_station: str | None
    routes: list[BusStopRoute]
    # Routes across every same-named stop around this one, such as an interchange's bays.
    place_route_count: int


class BusPattern(BaseModel):
    id: str
    destinations: list[str]
    trips_today: int
    stop_ids: list[str]
    # [lon, lat] pairs, as GeoJSON orders them.
    line: list[tuple[float, float]]


class BusRouteDetailResponse(BaseModel):
    generated_at: datetime
    route: BusRoute
    direction: int
    stops: list[BusStop]
    patterns: list[BusPattern]


class BusFeedStatus(BaseModel):
    updated_at: datetime | None
    stale: bool


class BusArrival(BaseModel):
    trip_id: str
    service_date: str
    destination: str
    pattern_id: str
    # Position in the pattern's stops: a loop can visit one stop twice.
    stop_index: int
    last_stop: bool
    state: ArrivalState
    estimated: bool
    scheduled_at: datetime
    earliest: datetime | None
    latest: datetime | None


class BusStopArrivals(BaseModel):
    stop_id: str
    arrivals: list[BusArrival]


class BusPosition(BaseModel):
    trip_id: str
    service_date: str
    destination: str
    pattern_id: str
    lat: float
    lon: float
    bearing: float | None
    heading: float | None
    reported_at: datetime
    off_route: bool | None
    next_stop_index: int | None


class RangeBasis(BaseModel):
    measured_from: str
    measured_to: str


class BusLiveResponse(BaseModel):
    generated_at: datetime
    route_id: str
    direction: int
    timetable_version: str
    positions: BusFeedStatus
    predictions: BusFeedStatus
    range_basis: RangeBasis
    buses: list[BusPosition]
    unlisted_buses: int
    stops: list[BusStopArrivals]


def _utc(epoch: float | None) -> datetime | None:
    return datetime.fromtimestamp(epoch, timezone.utc) if epoch else None


def create_bus_app(
    view: RouteView,
    state: BusState,
    last_seen: LastSeen,
    metrics: BusMetrics | None = None,
    rate_limiter: RateLimiter | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> FastAPI:
    limiter = rate_limiter or RateLimiter()

    def limited(endpoint: str) -> list:
        async def check(request: Request) -> None:
            try:
                limiter.check(_client_ip(request), endpoint, datetime.now(timezone.utc).timestamp())
            except RateLimitExceeded as exc:
                raise HTTPException(429, detail=str(exc), headers={"Retry-After": "60"}) from exc

        return [Depends(check)]

    app = FastAPI(title="train-tracker-bus", debug=False, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=_cors_origins(), allow_methods=["GET"], allow_headers=["*"])
    app.add_middleware(HttpMetricsMiddleware, metrics=metrics)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    def summary(route: Route) -> BusRoute:
        return BusRoute(
            id=route.id, number=route.number, name=route.name,
            directions=[BusDirection(id=d.id, destinations=list(d.destinations)) for d in route.directions],
            last_seen_at=_utc(last_seen.at(route.codes)),
        )

    def stop_detail(stop: PatternStop) -> BusStop:
        info = view.catalogue.stops.get(stop.stop_id)
        routes = [route for code in info.routes if (route := view.catalogue.find(code))] if info else []
        return BusStop(
            stop_id=stop.stop_id, name=stop.name, lat=stop.lat, lon=stop.lon,
            bay=info.bay if info else None, url=info.url if info else None,
            near_station=info.near_station if info else None,
            routes=[BusStopRoute(id=r.id, number=r.number) for r in routes],
            place_route_count=len(info.place_routes) if info else 0,
        )

    def resolve(route_id: str, direction: int) -> Route:
        if view.catalogue is None:
            raise HTTPException(503, detail="timetable not loaded")
        route = view.catalogue.find(route_id)
        if route is None or direction not in {d.id for d in route.directions}:
            raise HTTPException(404, detail="unknown route or direction")
        return route

    @app.get("/healthz", dependencies=limited("bus_healthz"))
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/bus/routes", response_model=BusRoutesResponse, dependencies=limited("bus_routes"))
    async def routes() -> BusRoutesResponse:
        if view.catalogue is None:
            raise HTTPException(503, detail="timetable not loaded")
        return BusRoutesResponse(generated_at=clock(), routes=[summary(r) for r in view.catalogue.routes])

    @app.get(
        "/api/bus/routes/{route_id}/{direction}",
        response_model=BusRouteDetailResponse, dependencies=limited("bus_route"),
    )
    async def route_detail(route_id: str, direction: int) -> BusRouteDetailResponse:
        route, now = resolve(route_id, direction), clock()
        patterns, stops = [], {}
        for pattern, trips, destinations in view.timetable(route, direction).patterns(now.astimezone(ZoneInfo(MELBOURNE_TZ)).date()):
            shape = view.shape(pattern.shape_id)
            stops.update((s.stop_id, s) for s in pattern.stops)
            patterns.append(
                BusPattern(
                    id=pattern.id, destinations=destinations, trips_today=trips,
                    stop_ids=[s.stop_id for s in pattern.stops],
                    line=[(round(lon, 5), round(lat, 5)) for lat, lon in zip(shape.lat, shape.lon)] if shape else [],
                )
            )
        return BusRouteDetailResponse(
            generated_at=now, route=summary(route), direction=direction,
            stops=[stop_detail(s) for s in stops.values()], patterns=patterns,
        )

    @app.get(
        "/api/bus/routes/{route_id}/{direction}/live",
        response_model=BusLiveResponse, dependencies=limited("bus_live"),
    )
    async def route_live(route_id: str, direction: int) -> BusLiveResponse:
        route, now = resolve(route_id, direction), clock()
        live = view.live(route, direction, now)
        return BusLiveResponse(
            generated_at=now, route_id=route.id, direction=direction,
            timetable_version=view.timetable_version,
            positions=BusFeedStatus(updated_at=_utc(state.vehicle_header), stale=not view.positions_fresh(now)),
            predictions=BusFeedStatus(updated_at=_utc(state.trip_header), stale=not view.predictions_fresh(now)),
            range_basis=RangeBasis(
                measured_from=arrival_range.MEASURED_FROM, measured_to=arrival_range.MEASURED_TO
            ),
            buses=[
                BusPosition(
                    trip_id=b.trip_id, service_date=b.service_date, destination=b.destination,
                    pattern_id=b.pattern_id, lat=b.position.lat, lon=b.position.lon, bearing=b.position.bearing,
                    heading=b.heading,
                    reported_at=_utc(b.position.reported_at), off_route=b.off_route,
                    next_stop_index=b.next_stop_index,
                )
                for b in live.buses
            ],
            unlisted_buses=live.unlisted,
            stops=[
                BusStopArrivals(
                    stop_id=stop_id,
                    arrivals=[
                        BusArrival(
                            trip_id=a.trip_id, service_date=a.service_date, destination=a.destination,
                            pattern_id=a.pattern_id, stop_index=a.stop_index, last_stop=a.last_stop,
                            state=a.state, estimated=a.estimated, scheduled_at=_utc(a.scheduled_at),
                            earliest=_utc(a.earliest), latest=_utc(a.latest),
                        )
                        for a in arrivals
                    ],
                )
                for stop_id, arrivals in live.arrivals.items()
            ],
        )

    return app
