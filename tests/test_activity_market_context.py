import json
from types import SimpleNamespace

from activity_market_context import _candidate_file, enrich_with_market_context


def _analysis():
    return {
        "periods": [
            {"start": "2024-01-01T00:00:00+00:00", "end": "2024-01-08T00:00:00+00:00"}
        ],
        "warnings": [],
    }


def test_candidate_file_uses_spot_and_futures_layout_and_contains_paths(tmp_path):
    spot = tmp_path / "BTC_USDT-1h.feather"
    futures_dir = tmp_path / "futures"
    futures_dir.mkdir()
    futures = futures_dir / "BTC_USDT_USDT-1h-futures.feather"
    spot.write_bytes(b"fixture")
    futures.write_bytes(b"fixture")

    assert _candidate_file(tmp_path, "BTC/USDT", "1h", "spot") == spot
    assert _candidate_file(tmp_path, "BTC/USDT:USDT", "1h", "futures") == futures
    assert _candidate_file(tmp_path, "../../etc/passwd", "1h", "spot") is None
    assert _candidate_file(tmp_path, "BTC/USDT", "invalid", "spot") is None


def test_market_context_is_optional_when_local_candles_are_missing(tmp_path):
    analysis = enrich_with_market_context(
        _analysis(), pairs=["BTC/USDT"], timeframe="1h", trading_mode="spot",
        data_root=str(tmp_path), freqtrade_dir=str(tmp_path)
    )
    assert analysis["market_context"]["status"] == "unavailable"
    assert analysis["market_context"]["missing_pairs"] == ["BTC/USDT"]
    assert "unavailable" in analysis["warnings"][0]


def test_market_context_merges_worker_periods(monkeypatch, tmp_path):
    candle = tmp_path / "BTC_USDT-1h.feather"
    candle.write_bytes(b"fixture")
    freqtrade_python = tmp_path / ".venv" / "bin" / "python"
    freqtrade_python.parent.mkdir(parents=True)
    freqtrade_python.write_bytes(b"fixture")
    worker_payload = {
        "periods": [{
            "status": "available", "trend_regime": "bullish",
            "volatility_regime": "normal", "market_return_pct": 3.0,
        }]
    }

    monkeypatch.setattr(
        "activity_market_context.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout=json.dumps(worker_payload), stderr=""
        ),
    )
    analysis = enrich_with_market_context(
        _analysis(), pairs=["BTC/USDT"], timeframe="1h", trading_mode="spot",
        data_root=str(tmp_path), freqtrade_dir=str(tmp_path)
    )
    assert analysis["market_context"]["status"] == "complete"
    assert analysis["periods"][0]["market_context"]["trend_regime"] == "bullish"
