"""Offline regression tests for the pinned, operator-initiated benchmark download."""

from datetime import date
from hashlib import sha256
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile, ZipInfo

import pytest

import benchmark_download
from btc_benchmark import benchmark_path, load_btc_daily
from deployment import download_btc_benchmark as source


def _archive(monkeypatch, rows):
    """Provide one tiny archive spanning the UTC timestamp format change."""
    monkeypatch.setattr(source, "START", date(2024, 12, 31))
    monkeypatch.setattr(source, "END", date(2025, 1, 1))
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("fixture.csv", "".join(f"{r},10,12,8,11,100\n" for r in rows))
    payload = buffer.getvalue()
    monkeypatch.setattr(source, "archives", lambda: [("fixture.zip", sha256(payload).hexdigest())])
    return payload


def test_download_checks_manifest_and_calendar(tmp_path, monkeypatch):
    """Check all pinned month names and both supported Unix time units."""
    manifest = list(source.archives())
    assert len(manifest) == 112
    assert manifest[0][0].endswith("2017-08.zip") and manifest[-1][0].endswith("2026-11.zip")
    payload = _archive(monkeypatch, [1735603200000, 1735689600000000, 1735776000000000])
    path = tmp_path / "BTC_USDT-1d.feather"
    source.build(path, lambda _: payload)
    assert list(load_btc_daily(path).index.date) == [source.START, source.END]
    assert benchmark_path(source.ROOT / path.name, tmp_path) == path
    assert benchmark_path(tmp_path / "custom", tmp_path) == tmp_path / "custom"
    with pytest.raises(FileExistsError):
        source.build(path, lambda _: pytest.fail("unexpected request"))


@pytest.mark.parametrize("timestamps", [[1735603200000], [1735689600000000],
                                        [1735603200000, 1735603200000], [1735603200001]])
def test_bad_archive_never_published(tmp_path, monkeypatch, timestamps):
    """Reject tampering, missing days, duplicate dates and partial timestamps."""
    payload = _archive(monkeypatch, timestamps)
    with pytest.raises(ValueError, match="Checksum"):
        source.build(tmp_path / "out", lambda _: payload + b"x")
    with pytest.raises(ValueError):
        source.build(tmp_path / "out", lambda _: payload)
    assert not list(tmp_path.iterdir())


def test_admin_download(client, tmp_path, monkeypatch):
    """Exercise progress, errors, retries and conflict handling without a live exchange."""
    import app as web

    filename = "BTC_USDT-1d.feather"
    dest = tmp_path / filename
    monkeypatch.setattr(web.CONFIG, "db_dir", str(tmp_path))
    monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", source.ROOT / filename)
    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 2))
    redis = MagicMock()
    monkeypatch.setattr(web, "redis_conn", redis)
    pipe = redis.pipeline.return_value.__enter__.return_value
    events = []
    pipe.rpush.side_effect = lambda key, *lines: events.extend(lines)
    monkeypatch.setattr(benchmark_download.Thread, "start", lambda thread: thread.run())
    command = {"command": "download-btc-benchmark"}
    route = "/api/freqtrade/command"
    html = client.get("/admin").get_data(as_text=True)
    assert html.index("download-spot-data") < html.index("download-futures-data") < html.index(command["command"])
    assert client.post(route, json=command, headers={"Origin": "https://example.invalid"}).status_code == 403
    assert client.post(route, json={**command, "output": "custom"}).status_code == 400
    monkeypatch.setattr(source, "download", lambda *_: b"damaged")
    assert client.post(route, json=command).get_json()["job_id"]
    assert events[-1] == "__EXIT_CODE__:1" and not dest.exists()
    monkeypatch.setattr(source, "download", lambda *_: payload)
    assert client.post(route, json=command).get_json()["success"]
    assert events[-1] == "__EXIT_CODE__:0" and dest.is_file()
    assert any("(1/1)" in line for line in events)
    pipe.expire.assert_called()
    original = dest.read_bytes()
    assert client.post(route, json=command).status_code == 200
    assert "No changes" in events[-3]
    assert events[-1] == "__EXIT_CODE__:0"
    assert dest.read_bytes() == original
    monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", tmp_path / "other.feather")
    assert "custom" in client.post(route, json=command).get_json()["error"]


def test_public_archive_omits_local_candles():
    """Track the export rule even when the private history is unavailable."""
    rules = (source.ROOT.parent / ".gitattributes").read_text().splitlines()
    assert "/btc-data/*.feather export-ignore" in rules
    assert "/btc-data/*.zip export-ignore" in rules


def _next_day(name):
    """Serve the checksum and archive for the first day after the test manifest."""
    archive_name = "BTCUSDT-1d-2025-01-02.zip"
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr(ZipInfo(archive_name[:-4] + ".csv"), "1735776000000000,11,15,8,14,100\n")
    payload = buffer.getvalue()
    if name == archive_name + ".CHECKSUM":
        return f"{sha256(payload).hexdigest()}  {archive_name}\n".encode()
    assert name == archive_name
    return payload


def test_explicit_update_and_rollback(tmp_path, monkeypatch):
    """Append one completed day, preserve history on errors and roll back offline."""
    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    path = tmp_path / "sample.feather"
    source.build(path, lambda _: payload)
    original = path.read_bytes()
    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 3))
    with pytest.raises(TimeoutError):
        source.publish(path, lambda _: (_ for _ in ()).throw(TimeoutError()), update=True)
    with pytest.raises(ValueError, match="Checksum mismatch"):
        source.publish(path, lambda n: _next_day(n) if n.endswith("CHECKSUM") else b"bad", update=True)
    assert path.read_bytes() == original
    source.publish(path, _next_day, update=True)
    assert load_btc_daily(path).close.tolist() == [11, 11, 14]
    inode = path.stat().st_ino
    offline = lambda _: pytest.fail("Unexpected network access")
    assert "No changes" in source.publish(path, offline, update=True)
    assert path.stat().st_ino == inode
    source.publish(path, offline, rollback=True)
    assert path.read_bytes() == original


def test_unpublished_day_and_gap(tmp_path, monkeypatch):
    """A pending latest day is allowed. A gap further back aborts the update."""
    import requests

    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    path = tmp_path / "sample.feather"
    source.build(path, lambda _: payload)
    before = path.read_bytes()

    def missing(name):
        response = requests.Response()
        response.status_code = 404
        raise requests.HTTPError(response=response)

    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 3))
    assert "not published" in source.publish(path, missing, update=True)
    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 4))
    with pytest.raises(requests.HTTPError):
        source.publish(path, missing, update=True)
    assert path.read_bytes() == before


def test_latest_and_admin_update(tmp_path, monkeypatch):
    """Match fresh and incremental output and reject concurrent or linked destinations."""
    import os

    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 3))
    path = tmp_path / "BTC_USDT-1d.feather"
    fresh = tmp_path / "fresh.feather"
    source.publish(fresh, lambda name: payload if name == "fixture.zip" else _next_day(name), latest=True)
    path.symlink_to(fresh)
    assert benchmark_download.start_download(None, tmp_path, path)[1] == 409
    path.unlink()
    source.build(path, lambda _: payload)
    lock = source.acquire_lock(tmp_path)
    try:
        assert benchmark_download.start_download(None, tmp_path, path)[1] == 409
    finally:
        os.close(lock)
    monkeypatch.setattr(benchmark_download.Thread, "start", lambda thread: thread.run())
    monkeypatch.setattr(source, "download", lambda session, name: _next_day(name))
    redis = MagicMock()
    assert benchmark_download.start_download(redis, tmp_path, path)["success"]
    assert load_btc_daily(path).equals(load_btc_daily(fresh))
    assert len(load_btc_daily(path)) == 3


def test_interrupted_extension_does_not_publish_partial_data(tmp_path, monkeypatch):
    """A failure after a verified day preserves the original and its rollback slot."""
    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    path = tmp_path / "sample.feather"
    source.build(path, lambda _: payload)
    original = path.read_bytes()
    monkeypatch.setattr(source, "utc_today", lambda: date(2025, 1, 4))

    def interrupted(name):
        if name == "BTCUSDT-1d-2025-01-03.zip.CHECKSUM":
            raise TimeoutError
        return _next_day(name)

    with pytest.raises(TimeoutError):
        source.publish(path, interrupted, update=True)
    assert path.read_bytes() == original
    assert not (tmp_path / "sample.feather.previous").exists()
