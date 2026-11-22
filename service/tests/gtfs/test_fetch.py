import io
import os
import zipfile
from datetime import date

import httpx
import pytest

from traintracker.gtfs.fetch import (
    FALLBACK_GTFS_STATIC_URL,
    GTFS_CATALOGUE_URL,
    REFRESH_SUCCESS_MARKER,
    extract_mode_zip,
    fetch_etag,
    refresh_and_pin,
    static_gtfs_url,
)


def _wrap_as_outer_zip(inner_zip_bytes: bytes, mode: str = "2") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as outer:
        outer.writestr(f"{mode}/google_transit.zip", inner_zip_bytes)
        # A sibling mode, to make sure extraction picks the right one.
        outer.writestr("11/google_transit.zip", b"not-metro-train-data")
    return buf.getvalue()


class _FakeHttp:
    """Stands in for httpx.get/httpx.head, counting calls so tests can
    assert the download was actually skipped when the ETag matches."""

    def __init__(self, outer_zip_bytes: bytes, etag: str):
        self.outer_zip_bytes = outer_zip_bytes
        self.etag = etag
        self.get_calls = 0
        self.head_calls = 0

    def get(self, url, timeout=120.0, follow_redirects=True):
        self.get_calls += 1
        return httpx.Response(
            200,
            content=self.outer_zip_bytes,
            headers={"etag": self.etag},
            request=httpx.Request("GET", url),
        )

    def head(self, url, timeout=15.0, follow_redirects=True):
        self.head_calls += 1
        return httpx.Response(
            200, headers={"etag": self.etag}, request=httpx.Request("HEAD", url)
        )


_DATASET = "https://opendata.transport.vic.gov.au/dataset/3f4e292e-7f8a-4ffe-831f-1953be0fe448"
_CURRENT_URL = f"{_DATASET}/resource/11111111-2222-3333-4444-555555555555/download/gtfs.zip"


def _serve_catalogue(monkeypatch, body, status=200):
    monkeypatch.delenv("TT_GTFS_STATIC_URL", raising=False)

    def get(url, timeout=15.0, follow_redirects=True):
        assert url == GTFS_CATALOGUE_URL
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)


def _catalogue(*urls):
    return {"success": True, "result": {"resources": [{"url": u} for u in urls]}}


def test_static_gtfs_url_follows_a_changed_resource_id(monkeypatch):
    _serve_catalogue(monkeypatch, _catalogue(f"{_DATASET}/notes.pdf", _CURRENT_URL))
    assert static_gtfs_url() == _CURRENT_URL


@pytest.mark.parametrize(
    "url",
    [
        _CURRENT_URL.replace("opendata.transport.vic.gov.au", "example.invalid"),
        _CURRENT_URL.replace("opendata.transport.vic.gov.au", "opendata.transport.vic.gov.au.example.invalid"),
        _CURRENT_URL.replace("https://", "https://opendata.transport.vic.gov.au@example.invalid/"),
        _CURRENT_URL.replace("https://", "http://"),
        _CURRENT_URL.replace("3f4e292e", "00000000"),
        _CURRENT_URL.replace("11111111-2222-3333-4444-555555555555", "../../elsewhere"),
        _CURRENT_URL + "?next=https://example.invalid",
        _CURRENT_URL + "\n",
    ],
)
def test_static_gtfs_url_rejects_untrusted_catalogue_urls(monkeypatch, url):
    _serve_catalogue(monkeypatch, _catalogue(url))
    assert static_gtfs_url() == FALLBACK_GTFS_STATIC_URL


@pytest.mark.parametrize(
    "body",
    [
        None, [], {}, {"result": None}, {"result": {"resources": None}},
        {"result": {"resources": [{}]}}, {"result": {"resources": [{"url": None}]}},
        _catalogue(),
        _catalogue(_CURRENT_URL, _CURRENT_URL.replace("11111111", "99999999")),
    ],
)
def test_static_gtfs_url_falls_back_on_unusable_catalogue(monkeypatch, body):
    _serve_catalogue(monkeypatch, body)
    assert static_gtfs_url() == FALLBACK_GTFS_STATIC_URL


def test_static_gtfs_url_falls_back_when_catalogue_errors(monkeypatch):
    _serve_catalogue(monkeypatch, {}, status=404)
    assert static_gtfs_url() == FALLBACK_GTFS_STATIC_URL


def test_static_gtfs_url_env_var_overrides_default(monkeypatch):
    monkeypatch.setenv("TT_GTFS_STATIC_URL", "https://example.invalid/override.zip")
    assert static_gtfs_url() == "https://example.invalid/override.zip"


def test_extract_mode_zip_picks_the_right_mode(sample_static_zip_bytes):
    outer = _wrap_as_outer_zip(sample_static_zip_bytes, mode="2")
    extracted = extract_mode_zip(outer, mode="2")
    assert extracted == sample_static_zip_bytes


def test_extract_mode_zip_raises_on_missing_mode(sample_static_zip_bytes):
    outer = _wrap_as_outer_zip(sample_static_zip_bytes, mode="2")
    with pytest.raises(KeyError):
        extract_mode_zip(outer, mode="99")


def test_refresh_and_pin_downloads_on_first_call(tmp_path, sample_static_zip_bytes, monkeypatch):
    outer_zip_bytes = _wrap_as_outer_zip(sample_static_zip_bytes, mode="2")
    fake = _FakeHttp(outer_zip_bytes, etag='"v1"')
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "head", fake.head)

    result = refresh_and_pin(
        date(2026, 7, 20),
        tmp_path / "snapshots",
        tmp_path / "pins.json",
        tmp_path / "fetch_cache.json",
        url="https://example.invalid/gtfs.zip",
    )

    assert result.downloaded is True
    assert result.pin_result.was_new is True
    assert result.stored_path.read_bytes() == sample_static_zip_bytes
    assert fake.get_calls == 1
    assert fake.head_calls == 1


def test_refresh_and_pin_skips_download_when_etag_unchanged(
    tmp_path, sample_static_zip_bytes, monkeypatch
):
    outer_zip_bytes = _wrap_as_outer_zip(sample_static_zip_bytes, mode="2")
    fake = _FakeHttp(outer_zip_bytes, etag='"v1"')
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "head", fake.head)

    store_dir = tmp_path / "snapshots"
    manifest_path = tmp_path / "pins.json"
    cache_path = tmp_path / "fetch_cache.json"

    day_one = refresh_and_pin(
        date(2026, 7, 20), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )
    assert day_one.downloaded is True

    # Next day: portal's ETag hasn't changed -- must still pin a new
    # service_date, but without re-downloading.
    day_two = refresh_and_pin(
        date(2026, 7, 21), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )

    assert day_two.downloaded is False
    assert day_two.pin_result.was_new is True  # new service_date, still pinned
    assert day_two.snapshot_digest == day_one.snapshot_digest
    assert fake.get_calls == 1  # still just the one real download
    assert fake.head_calls == 2  # checked both days


def test_refresh_and_pin_redownloads_when_etag_changes(
    tmp_path, sample_static_zip_bytes, monkeypatch
):
    other_snapshot_bytes = sample_static_zip_bytes  # content doesn't matter here
    outer_zip_bytes = _wrap_as_outer_zip(other_snapshot_bytes, mode="2")
    fake = _FakeHttp(outer_zip_bytes, etag='"v1"')
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "head", fake.head)

    store_dir = tmp_path / "snapshots"
    manifest_path = tmp_path / "pins.json"
    cache_path = tmp_path / "fetch_cache.json"

    refresh_and_pin(
        date(2026, 7, 20), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )

    fake.etag = '"v2"'  # portal published a new version
    second = refresh_and_pin(
        date(2026, 7, 21), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )

    assert second.downloaded is True
    assert fake.get_calls == 2


def test_refresh_and_pin_is_idempotent_for_the_same_service_date(
    tmp_path, sample_static_zip_bytes, monkeypatch
):
    outer_zip_bytes = _wrap_as_outer_zip(sample_static_zip_bytes, mode="2")
    fake = _FakeHttp(outer_zip_bytes, etag='"v1"')
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "head", fake.head)

    store_dir = tmp_path / "snapshots"
    manifest_path = tmp_path / "pins.json"
    cache_path = tmp_path / "fetch_cache.json"

    first = refresh_and_pin(
        date(2026, 7, 20), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )
    second = refresh_and_pin(
        date(2026, 7, 20), store_dir, manifest_path, cache_path,
        url="https://example.invalid/gtfs.zip",
    )

    assert second.pin_result.was_new is False
    assert second.snapshot_digest == first.snapshot_digest
    assert len(list(store_dir.glob("*.zip"))) == 1


class _FlakyHead:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    def __call__(self, url, timeout=15.0, follow_redirects=True):
        self.calls += 1
        status = self.statuses.pop(0)
        return httpx.Response(status, headers={"etag": '"v1"'}, request=httpx.Request("HEAD", url))


def test_fetch_etag_retries_server_errors(monkeypatch):
    flaky = _FlakyHead([500, 503, 200])
    monkeypatch.setattr(httpx, "head", flaky)
    monkeypatch.setattr("traintracker.gtfs.fetch.time.sleep", lambda s: None)

    assert fetch_etag("https://example.invalid/gtfs.zip") == '"v1"'
    assert flaky.calls == 3


def test_fetch_etag_gives_up_after_the_last_retry(monkeypatch):
    flaky = _FlakyHead([500, 500, 500])
    monkeypatch.setattr(httpx, "head", flaky)
    monkeypatch.setattr("traintracker.gtfs.fetch.time.sleep", lambda s: None)

    with pytest.raises(httpx.HTTPStatusError):
        fetch_etag("https://example.invalid/gtfs.zip")
    assert flaky.calls == 3


def test_fetch_etag_does_not_retry_client_errors(monkeypatch):
    flaky = _FlakyHead([404])
    monkeypatch.setattr(httpx, "head", flaky)
    monkeypatch.setattr("traintracker.gtfs.fetch.time.sleep", lambda s: None)

    with pytest.raises(httpx.HTTPStatusError):
        fetch_etag("https://example.invalid/gtfs.zip")
    assert flaky.calls == 1


def test_failed_refresh_leaves_no_success_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(httpx, "head", _FlakyHead([404]))

    with pytest.raises(httpx.HTTPStatusError):
        refresh_and_pin(
            date(2026, 7, 20), tmp_path, tmp_path / "pins.json", tmp_path / "cache.json",
            url="https://example.invalid/gtfs.zip",
        )
    assert not (tmp_path / REFRESH_SUCCESS_MARKER).exists()


def test_successful_refresh_updates_marker_even_without_a_download(
    tmp_path, sample_static_zip_bytes, monkeypatch
):
    fake = _FakeHttp(_wrap_as_outer_zip(sample_static_zip_bytes), etag='"v1"')
    monkeypatch.setattr(httpx, "get", fake.get)
    monkeypatch.setattr(httpx, "head", fake.head)
    marker = tmp_path / REFRESH_SUCCESS_MARKER

    def refresh():
        return refresh_and_pin(
            date(2026, 7, 20), tmp_path, tmp_path / "pins.json", tmp_path / "cache.json",
            url="https://example.invalid/gtfs.zip",
        )

    refresh()
    os.utime(marker, (1000, 1000))
    assert refresh().downloaded is False
    assert marker.stat().st_mtime > 1000
