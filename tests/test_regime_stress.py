import pandas as pd

from regime_stress import build_regime_stress


def _fixture(tmp_path):
    dates = pd.date_range("2023-01-01", periods=500, freq="D", tz="UTC")
    close = [100.0 * (1.001 ** index) for index in range(len(dates))]
    path = tmp_path / "BTC_USDT-1d.feather"
    pd.DataFrame({"date": dates, "open": close, "high": close, "low": close, "close": close, "volume": 1000.0}).to_feather(path)
    trades = []
    for index in range(60):
        opened = dates[100 + index * 4]
        profit = 12.0 if index % 3 else -8.0
        trades.append({
            "open_date": opened.isoformat(), "close_date": (opened + pd.Timedelta(days=1)).isoformat(),
            "pair": "ETH/USDT" if index % 2 else "SOL/USDT", "stake_amount": 1000.0,
            "profit_abs": profit, "profit_ratio": profit / 1000.0,
        })
    return path, {
        "backtest_start": dates[90].isoformat(), "backtest_end": dates[400].isoformat(),
        "starting_balance": 10_000.0, "trades": trades,
    }


def test_regime_stress_reuses_activity_and_costs_are_monotonic(tmp_path):
    path, strategy = _fixture(tmp_path)
    result = build_regime_stress(strategy, "4h", path)

    profits = [item["total_profit_abs"] for item in result["cost_stress"]]
    assert profits == sorted(profits, reverse=True)
    assert result["summary"]["activity_classifications"]
    assert result["activity_periods"]
    assert sum(item["trade_count"] for item in result["regime_performance"]["trend"]) == 60
    assert result["summary"]["break_even_additional_round_trip_bps"] > 0
    assert any("no additional Freqtrade" in warning for warning in result["warnings"])


def test_dependency_stress_identifies_concentration(tmp_path):
    path, strategy = _fixture(tmp_path)
    result = build_regime_stress(strategy, "4h", path)
    scenarios = {item["scenario"]: item for item in result["dependency_stress"]}
    assert scenarios["Remove largest winner"]["removed_trades"] == 1
    assert scenarios["Remove five largest winners"]["removed_trades"] == 5
    assert any(name.startswith("Remove strongest pair") for name in scenarios)
