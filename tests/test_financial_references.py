"""Independent scalar references for Freqtrade trade summaries and shared-close risk."""

from datetime import date
import math
from statistics import mean, pstdev, stdev

import pandas as pd
import pytest

from btc_benchmark import build_btc_benchmark
from portfolio_equity import build_chart_data
from regime_stress import _profit_factor


# Zero-risk sentinels, account-currency expectancy and ratios independently captured
# from Freqtrade 2026.11 data.metrics over the synthetic leap-year fixture below.
@pytest.mark.parametrize("profits,expected", [
    ([], (0, 0, 0, 0, 0, 0)),
    ([10, 10], (.01994481384311, 10, -100, -100, -100, -100)),
    ([3, 5, 8], (.01595593723216, 16 / 3, 3.6707, .406457167087, -100, -100)),
    ([-1, -5, -11], (-.016953947899, -17 / 3, -1.95, -.215930370015, -.215930370015, -5.219938025831)),
    ([13, -7, 4, -3], (.006980807716, 1.75, .3991, .048108578832, .182697830904, 5.287797220167)),
    ([12, -8, 3, -4], (.002991791029, .75, .171, .020617962356, .078299070387, 1.760859094047)),
])
def test_engine_trade_references(profits, expected):
    """Match synthetic trade summaries with and without a one-unit charge per trade."""
    start, end = date(2024, 1, 1), date(2025, 1, 1)
    days = (end - start).days
    assert days == 366
    initial = 1000
    rows = [{"close_date": date(2024, 1, i + 1).isoformat(), "profit_abs": p}
            for i, p in enumerate(profits)]
    chart = build_chart_data(dict(starting_balance=initial, backtest_start=start.isoformat(), trades=rows))
    if not profits:
        assert chart["status"] == "unavailable"
        assert _profit_factor(profits) is None
        return
    assert chart["final_balance"] == initial + sum(profits)
    wallet = initial
    peak = wallet
    largest = relative = 0
    for p in profits:
        wallet += p
        peak = max(peak, wallet)
        if peak - wallet > largest:
            largest = peak - wallet
            relative = largest / peak
    assert chart["drawdown_metrics"]["trade_absolute"]["pct"] == pytest.approx(relative * 100)
    losses = [p for p in profits if p < 0]
    gains = [p for p in profits if p > 0]
    if losses:
        assert _profit_factor(profits) == pytest.approx(-sum(gains) / sum(losses))
    else:
        assert _profit_factor(profits) is None
    scaled = [p / initial for p in profits]
    def annual(denominator):
        return sum(scaled) * math.sqrt(365) / days / denominator if denominator else -100
    cagr = (wallet / initial) ** (365 / days) - 1
    sqn = math.sqrt(len(profits)) * mean(profits) / stdev(profits) if pstdev(profits) else -100
    calculated = (cagr, mean(profits), round(sqn, 4), annual(pstdev(scaled)),
                  annual(pstdev(losses) / initial if losses else 0), annual(relative / 100))
    assert calculated == pytest.approx(expected, rel=0, abs=1e-10)


def test_risk_excludes_rebasing_observation(tmp_path):
    """Two anticorrelated returns become positively correlated if padded with zero."""
    path = tmp_path / "btc.feather"
    dates = pd.date_range("2024-02-28", periods=3, tz="UTC")
    prices = [100, 120, 132]
    pd.DataFrame(dict(date=dates, open=prices, high=prices, low=prices, close=prices, volume=1)).to_feather(path)
    strategy = dict(backtest_start="2024-02-28", backtest_end="2024-03-02", starting_balance=100,
                    daily_profit=[["2024-02-29", 10], ["2024-03-01", 22]])
    report = build_btc_benchmark(strategy, path)["metrics"]
    assert report["daily_correlation"] == pytest.approx(-1)
    assert report["daily_beta"] == pytest.approx(-1)
    for name in ("strategy", "btc"):
        assert report[name]["total_return_pct"] == pytest.approx(32)
        assert report[name]["cagr_pct"] == pytest.approx(100 * (1.32 ** (365.25 / 2) - 1))
        assert report[name]["annualized_volatility_pct"] == pytest.approx(stdev([10, 20]) * math.sqrt(365.25))
