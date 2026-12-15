
import pandas as pd
import pytest

from btc_benchmark import build_btc_benchmark, load_btc_daily


def _write_btc(path, days=220):
    dates = pd.date_range("2024-01-01", periods=days, freq="D", tz="UTC")
    close = [100.0 * (1.002 ** index) for index in range(days)]
    pd.DataFrame({
        "date": dates, "open": close, "high": [value * 1.01 for value in close],
        "low": [value * 0.99 for value in close], "close": close, "volume": 1000.0,
    }).to_feather(path)


def _strategy():
    return {
        "backtest_start": "2024-01-01T00:00:00Z",
        "backtest_end": "2024-08-01T00:00:00Z",
        "starting_balance": 1000.0,
        "stake_currency": "USDT",
        "trades": [
            {"open_date": "2024-02-01T02:00:00Z", "close_date": "2024-02-02T03:00:00Z", "profit_abs": 100.0},
            {"open_date": "2024-03-01T02:00:00Z", "close_date": "2024-03-02T03:00:00Z", "profit_abs": -50.0},
        ],
    }


def test_btc_benchmark_aligns_daily_equity_without_extra_backtests(tmp_path):
    path = tmp_path / "BTC_USDT-1d.feather"
    _write_btc(path)
    result = build_btc_benchmark(_strategy(), path)

    assert result["status"] == "complete"
    assert result["coverage"]["alignment"].startswith("UTC daily")
    assert result["metrics"]["strategy"]["total_return_pct"] == pytest.approx(5.0)
    assert result["metrics"]["btc"]["total_return_pct"] > 0
    assert result["series"][0]["strategy"] == pytest.approx(100.0)
    assert result["series"][-1]["strategy"] == pytest.approx(105.0)


def test_btc_loader_rejects_invalid_prices(tmp_path):
    path = tmp_path / "bad.feather"
    dates = pd.date_range("2024-01-01", periods=2, freq="D", tz="UTC")
    pd.DataFrame({"date": dates, "open": [1, 1], "high": [1, 1], "low": [1, 1], "close": [1, 0], "volume": [1, 1]}).to_feather(path)
    with pytest.raises(ValueError, match="positive daily closes"):
        load_btc_daily(path)


def test_btc_benchmark_reports_partial_coverage(tmp_path):
    path = tmp_path / "BTC_USDT-1d.feather"
    _write_btc(path, days=90)
    result = build_btc_benchmark(_strategy(), path)
    assert any("partial" in warning.lower() for warning in result["warnings"])
