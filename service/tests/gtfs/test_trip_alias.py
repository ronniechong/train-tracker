import hashlib
import io
import zipfile
from datetime import date, datetime, timezone

from traintracker.gtfs.gtfstime import gtfs_time_to_utc
from traintracker.gtfs.pinning import PinManifest
from traintracker.gtfs.schedule_cache import PinnedScheduleCache
from traintracker.gtfs.trip_alias import VLINE_TRIP_ID_PATTERN, alias_key
from traintracker.state.merge import StopTimeUpdate, TrainSnapshot

SERVICE_DATE = date(2026, 11, 26)  # a Thursday
NOW = datetime(2026, 11, 26, 1, 0, tzinfo=timezone.utc)
LIVE_ID = "01-ABY--1-T0-8605"
STATIC_ID = "01-ABY--6-T0-8605"
ROUTE = "aus:vic:vic-01-ABY:"

_BASE_FILES = {
    "routes.txt": "route_id,route_short_name,route_long_name\n" f"{ROUTE},Albury,Albury - Southern Cross\n",
    "stops.txt": (
        "stop_id,stop_name,stop_lat,stop_lon,location_type,parent_station\n"
        "STN_A,Station A,-37.8,144.9,1,\n"
        "PLAT_A1,Station A Platform 1,-37.8,144.9,0,STN_A\n"
        "PLAT_A2,Station A Platform 2,-37.8,144.9,0,STN_A\n"
        "STN_B,Station B,-36.1,146.9,1,\n"
        "PLAT_B1,Station B Platform 1,-36.1,146.9,0,STN_B\n"
        "PLAT_C1,Station C Platform 1,-36.5,146.0,0,\n"
    ),
    "calendar.txt": (
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
        "WEEKDAY,1,1,1,1,1,0,0,20260101,20261231\n"
        "WEEKEND,0,0,0,0,0,1,1,20260101,20261231\n"
    ),
    "calendar_dates.txt": "service_id,date,exception_type\n",
}


def _files(extra_trips: str = "", extra_stop_times: str = "") -> dict[str, str]:
    return {
        **_BASE_FILES,
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign,direction_id\n"
            f"{ROUTE},WEEKDAY,{STATIC_ID},Albury,0\n" + extra_trips
        ),
        "stop_times.txt": (
            "trip_id,stop_sequence,stop_id,arrival_time,departure_time\n"
            f"{STATIC_ID},1,PLAT_A1,08:00:00,08:00:00\n"
            f"{STATIC_ID},2,PLAT_B1,11:00:00,\n" + extra_stop_times
        ),
    }


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _cache(tmp_path, files=None, pattern=VLINE_TRIP_ID_PATTERN) -> PinnedScheduleCache:
    data = _zip(files or _files())
    digest = hashlib.sha256(data).hexdigest()
    (tmp_path / f"{digest}.zip").write_bytes(data)
    manifest = PinManifest(tmp_path / "pin_manifest.json")
    manifest.pin_digest(SERVICE_DATE, digest)
    return PinnedScheduleCache(tmp_path, manifest, trip_alias_pattern=pattern)


def _epoch(time_str: str) -> int:
    return int(gtfs_time_to_utc(SERVICE_DATE, time_str).timestamp())


def _stu(seq: int, stop_id: str, scheduled: str, delay: int | None = 60, side: str = "departure") -> StopTimeUpdate:
    at = _epoch(scheduled) + (delay or 0)
    if side == "arrival":
        return StopTimeUpdate(seq, stop_id, delay, at, None, None, None)
    return StopTimeUpdate(seq, stop_id, None, None, delay, at, None)


def _snapshot(trip_id=LIVE_ID, route_id=ROUTE, stus=None) -> TrainSnapshot:
    return TrainSnapshot(
        trip_id=trip_id, route_id=route_id, start_time="08:00:00", start_date="20261126",
        schedule_relationship=None,
        stop_time_updates=tuple(stus if stus is not None else [_stu(1, "PLAT_A2", "08:00:00")]),
        schedule_updated_at=NOW, latitude=None, longitude=None, bearing=None, position_updated_at=None,
    )


def test_alias_key_ignores_only_the_version_segment():
    assert alias_key(LIVE_ID, VLINE_TRIP_ID_PATTERN) == alias_key(STATIC_ID, VLINE_TRIP_ID_PATTERN)
    assert alias_key("01-GEL--6-T0-8605", VLINE_TRIP_ID_PATTERN) != alias_key(STATIC_ID, VLINE_TRIP_ID_PATTERN)
    assert alias_key("not-a-vline-id", VLINE_TRIP_ID_PATTERN) is None


def test_alias_key_covers_special_day_timetables():
    live = alias_key("01-ABY--1-UL-8605", VLINE_TRIP_ID_PATTERN)
    assert live is not None
    assert live == alias_key("01-ABY--4-UL-8605", VLINE_TRIP_ID_PATTERN)
    assert live != alias_key("01-ABY--4-UX-8605", VLINE_TRIP_ID_PATTERN)
    assert live != alias_key("01-ABY--4-T0-8605", VLINE_TRIP_ID_PATTERN)


def test_accepted_alias_resolves_every_per_trip_lookup(tmp_path):
    cache = _cache(tmp_path)
    assert cache.terminus_for(LIVE_ID, SERVICE_DATE) is None

    events = cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert [(e.event, e.decision.static_trip_id) for e in events] == [("accepted", STATIC_ID)]
    assert events[0].decision.times_checked == 1
    terminus = cache.terminus_for(LIVE_ID, SERVICE_DATE)
    assert terminus is not None and terminus.stop_id == "PLAT_B1"
    assert terminus.scheduled_arrival == gtfs_time_to_utc(SERVICE_DATE, "11:00:00")
    assert cache.trip_for(LIVE_ID, SERVICE_DATE).trip_headsign == "Albury"
    assert cache.route_for(LIVE_ID, SERVICE_DATE).short_name == "Albury"
    assert cache.active_alias_count == 1


def test_accepted_alias_is_not_re_reported_each_cycle(tmp_path):
    cache = _cache(tmp_path)
    cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW) == []


def test_exact_matches_produce_no_events(tmp_path):
    cache = _cache(tmp_path)

    assert cache.resolve_aliases({STATIC_ID: _snapshot(trip_id=STATIC_ID)}, NOW) == []


def test_disabled_without_a_pattern(tmp_path):
    cache = _cache(tmp_path, pattern=None)

    assert cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW) == []
    assert cache.terminus_for(LIVE_ID, SERVICE_DATE) is None


def test_time_disagreement_rejects(tmp_path):
    cache = _cache(tmp_path)
    # PTV says 60s late against 08:10 -- our static trip is at 08:00.
    snapshot = _snapshot(stus=[_stu(1, "PLAT_A1", "08:10:00")])

    events = cache.resolve_aliases({LIVE_ID: snapshot}, NOW)

    assert [(e.event, e.decision.outcome) for e in events] == [("rejected", "time_mismatch")]
    assert events[0].decision.max_time_diff_s == 600
    assert cache.terminus_for(LIVE_ID, SERVICE_DATE) is None


def test_sequence_disagreement_rejects(tmp_path):
    cache = _cache(tmp_path)

    events = cache.resolve_aliases({LIVE_ID: _snapshot(stus=[_stu(3, "PLAT_A1", "08:00:00")])}, NOW)

    assert events[0].decision.outcome == "sequence_mismatch"


def test_unknown_station_rejects(tmp_path):
    cache = _cache(tmp_path)

    events = cache.resolve_aliases({LIVE_ID: _snapshot(stus=[_stu(1, "PLAT_C1", "08:00:00")])}, NOW)

    assert events[0].decision.outcome == "stop_mismatch"


def test_route_disagreement_rejects(tmp_path):
    cache = _cache(tmp_path)

    events = cache.resolve_aliases({LIVE_ID: _snapshot(route_id="aus:vic:vic-01-GEL:")}, NOW)

    assert events[0].decision.outcome == "route_mismatch"


def test_two_active_candidates_reject_as_ambiguous(tmp_path):
    files = _files(
        extra_trips=f"{ROUTE},WEEKDAY,01-ABY--10-T0-8605,Albury,0\n",
        extra_stop_times="01-ABY--10-T0-8605,1,PLAT_A1,08:00:00,08:00:00\n",
    )
    cache = _cache(tmp_path, files)

    events = cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert events[0].decision.outcome == "ambiguous"


def test_inactive_versions_are_not_candidates(tmp_path):
    files = _files(
        extra_trips=f"{ROUTE},WEEKEND,01-ABY--10-T0-8605,Albury,0\n",
        extra_stop_times="01-ABY--10-T0-8605,1,PLAT_A1,09:00:00,09:00:00\n",
    )
    cache = _cache(tmp_path, files)

    events = cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert events[0].event == "accepted"
    assert events[0].decision.static_trip_id == STATIC_ID


def test_no_time_evidence_waits_then_accepts(tmp_path):
    cache = _cache(tmp_path)
    no_delay = _snapshot(stus=[StopTimeUpdate(1, "PLAT_A1", None, None, None, _epoch("08:00:00"), None)])

    first = cache.resolve_aliases({LIVE_ID: no_delay}, NOW)
    again = cache.resolve_aliases({LIVE_ID: no_delay}, NOW)
    later = cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert [e.decision.outcome for e in first] == ["no_time_evidence"]
    assert again == []
    assert [e.event for e in later] == ["accepted"]


def test_contradiction_revokes_for_good(tmp_path):
    cache = _cache(tmp_path)
    cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    revoked = cache.resolve_aliases({LIVE_ID: _snapshot(stus=[_stu(1, "PLAT_C1", "08:00:00")])}, NOW)
    after = cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    assert [e.event for e in revoked] == ["revoked"]
    assert after == []
    assert cache.terminus_for(LIVE_ID, SERVICE_DATE) is None
    assert cache.active_alias_count == 0


def test_alias_ignored_after_repin_to_another_snapshot(tmp_path):
    cache = _cache(tmp_path)
    cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)
    other = _zip(_files(extra_trips=f"{ROUTE},WEEKEND,UNRELATED,X,0\n"))
    other_digest = hashlib.sha256(other).hexdigest()
    (tmp_path / f"{other_digest}.zip").write_bytes(other)
    PinManifest(tmp_path / "pin_manifest.json").repin(SERVICE_DATE, other_digest)

    assert cache.terminus_for(LIVE_ID, SERVICE_DATE) is None


def test_old_service_dates_are_pruned(tmp_path):
    cache = _cache(tmp_path)
    cache.resolve_aliases({LIVE_ID: _snapshot()}, NOW)

    cache.resolve_aliases({}, NOW.replace(day=29))

    assert cache.active_alias_count == 0


def test_resolved_join_pct_counts_accepted_pairings_only(tmp_path):
    cache = _cache(tmp_path)
    snapshots = {
        LIVE_ID: _snapshot(),
        "01-GEL--1-T0-9999": _snapshot(trip_id="01-GEL--1-T0-9999"),
    }
    assert cache.resolved_join_pct(snapshots, SERVICE_DATE) == 0.0

    cache.resolve_aliases(snapshots, NOW)

    assert cache.resolved_join_pct(snapshots, SERVICE_DATE) == 50.0


def test_resolved_join_pct_counts_exact_matches(tmp_path):
    cache = _cache(tmp_path)

    assert cache.resolved_join_pct({STATIC_ID: _snapshot(trip_id=STATIC_ID)}, SERVICE_DATE) == 100.0


def test_resolved_join_pct_is_unknown_without_a_pin(tmp_path):
    cache = _cache(tmp_path)

    assert cache.resolved_join_pct({LIVE_ID: _snapshot()}, date(2026, 11, 25)) is None
