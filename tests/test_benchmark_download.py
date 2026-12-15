"""Offline regression tests for the pinned, operator-initiated benchmark download."""

from datetime import date
from hashlib import sha256
from io import BytesIO
from unittest.mock import MagicMock
from zipfile import ZipFile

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
    assert client.post(route, json=command).status_code == 409
    assert dest.read_bytes() == original
    monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", tmp_path / "other.feather")
    assert "custom" in client.post(route, json=command).get_json()["error"]


def test_public_archive_omits_local_candles():
    """Track the export rule even when the private history is unavailable."""
    rules = (source.ROOT.parent / ".gitattributes").read_text().splitlines()
    assert "/btc-data/*.feather export-ignore" in rules
    assert "/btc-data/*.zip export-ignore" in rules


def test_explicit_update_and_rollback(tmp_path, monkeypatch):
    """Failures preserve the active file and repeat installs keep rollback intact."""
    payload = _archive(monkeypatch, [1735603200000, 1735689600000000])
    path = tmp_path / "sample.feather"
    path.write_bytes(b"prior")
    with pytest.raises(TimeoutError):
        source.publish(path, lambda _: (_ for _ in ()).throw(TimeoutError()), update=True)
    with pytest.raises(ValueError):
        source.publish(path, lambda _: payload[:-1], update=True)
    assert path.read_bytes() == b"prior"
    source.publish(path, lambda _: payload, update=True)
    assert "Already installed" in source.publish(path, lambda _: payload, update=True)
    source.publish(path, lambda _: pytest.fail("offline"), rollback=True)
    assert path.read_bytes() == b"prior"
