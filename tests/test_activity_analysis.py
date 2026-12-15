from datetime import datetime, timedelta, timezone

import pytest

from activity_analysis import (
    build_activity_analysis,
    default_window_days,
    timeframe_minutes,
)


def _strategy_with_counts(counts):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    trades = []
    for period_index, count in enumerate(counts):
        for trade_index in range(count):
            profitable = period_index == len(counts) - 2 or (
                period_index != len(counts) - 1 and trade_index % 2 == 0
            )
            ratio = 0.02 if profitable else -0.03
            trades.append({
                "pair": "BTC/USDT:USDT" if trade_index % 2 == 0 else "ETH/USDT:USDT",
                "open_date": (start + timedelta(days=period_index * 7, hours=trade_index)).isoformat(),
                "close_date": (start + timedelta(days=period_index * 7, hours=trade_index + 1)).isoformat(),
                "is_short": trade_index % 3 == 0,
                "profit_ratio": ratio,
                "profit_abs": ratio * 100,
            })
    return {
        "backtest_start": start.isoformat(),
        "backtest_end": (start + timedelta(days=len(counts) * 7)).isoformat(),
        "timeframe": "15m",
        "trading_mode": "futures",
        "trades": trades,
    }


def test_timeframe_defaults_scale_with_strategy_granularity():
    assert timeframe_minutes("15m") == 15
    assert timeframe_minutes("4h") == 240
    assert default_window_days("5m") == 7
    assert default_window_days("1h") == 14
    assert default_window_days("4h") == 30
    assert default_window_days("1d") == 90
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        timeframe_minutes("month")


def test_robust_activity_classifies_busy_profitability_and_quiet_periods():
    result = build_activity_analysis(
        _strategy_with_counts([0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 8, 9]),
        "15m",
        window_days=7,
    )

    assert result["status"] == "complete"
    assert result["thresholds"]["median_trades"] == 2
    assert result["thresholds"]["mad"] == 1
    assert result["thresholds"]["busy_min_trades"] >= 5
    assert result["thresholds"]["quiet_max_trades"] == 0
    assert result["periods"][0]["classification"] == "quiet"
    assert result["periods"][-2]["classification"] == "busy_profitable"
    assert result["periods"][-1]["classification"] == "busy_unprofitable"
    assert result["periods"][-1]["expectancy_ratio"] < 0


def test_filters_apply_before_thresholds_and_rolling_windows_disclose_overlap():
    strategy = _strategy_with_counts([4] * 12)
    result = build_activity_analysis(
        strategy,
        "15m",
        pair="BTC/USDT:USDT",
        direction="long",
        outcome="profitable",
        mode="rolling",
        window_days=14,
    )

    assert result["filters"] == {
        "pair": "BTC/USDT:USDT",
        "direction": "long",
        "outcome": "profitable",
    }
    assert result["window"]["step_days"] == 3
    assert any("overlap" in warning.lower() for warning in result["warnings"])
    assert all(period["losses"] == 0 for period in result["periods"] if period["trade_count"])


def test_missing_boundaries_and_trade_dates_report_no_data():
    result = build_activity_analysis({"trades": [{"profit_ratio": 0.1}]}, "1h")
    assert result["status"] == "no_data"
    assert result["periods"] == []


def test_sparse_zero_mad_history_uses_upper_percentile_for_busy_bursts():
    result = build_activity_analysis(
        _strategy_with_counts([0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2, 8]),
        "15m",
        window_days=7,
    )
    assert result["thresholds"]["mad"] == 0
    assert result["thresholds"]["busy_min_trades"] >= 2
    assert result["periods"][-3]["classification"] != "busy_profitable"
    assert result["periods"][-1]["classification"] == "busy_unprofitable"


def test_invalid_filter_values_are_rejected():
    strategy = _strategy_with_counts([2] * 12)
    with pytest.raises(ValueError, match="direction"):
        build_activity_analysis(strategy, "15m", direction="sideways")
    with pytest.raises(ValueError, match="pair is not present"):
        build_activity_analysis(strategy, "15m", pair="SOL/USDT")
    with pytest.raises(ValueError, match="window_days"):
        build_activity_analysis(strategy, "15m", window_days=0)
