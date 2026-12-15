"""Cross-check period links, realized drawdowns and analysis coverage offline."""

from math import prod

import pandas as pd
import pytest

from btc_benchmark import benchmark_status, build_btc_benchmark
from extended_report_export import period_table
from period_performance import build_period_performance
from portfolio_equity import build_chart_data
from regime_stress import build_regime_stress


def _prices(path, dates, prices):
    """Write observed closes only."""
    pd.DataFrame(dict(date=pd.to_datetime(dates, utc=True), open=prices, high=prices,
                      low=prices, close=prices, volume=1)).to_feather(path)


@pytest.mark.parametrize("change", [-20, 10])
def test_linked_returns_span_missing_days(tmp_path, change):
    """Carry December's final common close across a gap and include leap day."""
    path = tmp_path / "btc.feather"
    _prices(path, ["2023-12-30", "2024-01-01", "2024-02-29", "2024-04-20"], [100, 150, 150, 225])
    trades = [{"close_date": day, "profit_abs": value} for day, value in [
        ("2023-12-31", 1), ("2024-01-01", change), ("2024-01-01", -1), ("2024-04-20", 5)]]
    strategy = dict(backtest_start="2023-12-29", backtest_end="2024-04-21",
                    starting_balance=100, trades=trades)
    periods = build_period_performance(strategy, path, tmp_path)["periods"]
    reference = build_btc_benchmark(strategy, path)
    assert reference["coverage"]["days"] == 4
    assert reference["coverage"]["missing_days"] == 109
    assert "behind" in benchmark_status(path)
    year = periods["years"][1]
    assert year["base_date"] == "2023-12-30"
    assert year["series"]["Strategy"]["return_pct"] == change + 5
    assert year["series"]["BTC"]["points"][0][-1] == 0
    assert periods["halvings"][-1]["base_date"] == "2024-02-29"
    for group in ("years", "halvings"):
        for name in ("Strategy", "BTC"):
            value = prod(1 + x["series"][name]["return_pct"] / 100 for x in periods[group])
            expected = reference["metrics"][name.lower()]["total_return_pct"]
            assert (value - 1) * 100 == pytest.approx(expected, abs=1e-8)
    for row in periods["bull_markets"] + periods["bear_markets"]:
        if row["observations"]:
            assert not row["linked"] and row["base_date"] == row["measured_start"]


def test_zero_base_does_not_invent_a_return(tmp_path):
    """A wiped-out balance has no defined next-period percentage."""
    path = tmp_path / "btc.feather"
    _prices(path, ["2020-12-30", "2020-12-31", "2021-01-01"], [10, 10, 12])
    strategy = dict(backtest_start="2020-12-30", backtest_end="2021-01-02",
                    starting_balance=100, daily_profit=[["2020-12-31", -100]])
    data = build_period_performance(strategy, path, tmp_path)
    assert period_table(data, "years")[1][-1][4:] == ["—", "20.00%"]


def test_realized_drawdown_paths():
    """Equal close times preserve archive order and intraday losses can recover."""
    strategy = dict(starting_balance=100, backtest_start="2020-01-01", trades=[
        dict(close_date="2020-01-03", profit_abs=-80),
        dict(close_date="2020-01-02", profit_abs=-50),
        dict(close_date="2020-01-02", profit_abs=350),
    ])
    dd = build_chart_data(strategy)["drawdown_metrics"]
    assert dd["trade_absolute"]["amount"] == 80
    assert dd["trade_absolute"]["pct"] == dd["daily_relative"]["pct"] == 20
    assert dd["trade_relative"]["pct"] == 50
    assert dd["trade_relative"]["peak"] == 100
    assert dd["trade_relative"]["trough_utc"].startswith("2020-01-02")
    assert dd["mark_to_market"] is None


def test_regime_and_stress_selections(tmp_path):
    """Entry coverage and pricing have independent, mutually exclusive reasons."""
    path = tmp_path / "btc.feather"
    _prices(path, ["2020-01-01", "2020-01-02"], [10, 11])
    strategy = dict(starting_balance=100, backtest_start="2020-01-01",
                    backtest_end="2020-01-03", trades=[])
    empty = build_regime_stress(strategy, "1h", path)
    assert empty["coverage"]["coverage_pct"] is None
    assert not empty["cost_stress"]
    assert empty["summary"]["base_profit_abs"] is None
    assert empty["summary"]["cost_profit_abs"] is None
    trade = dict(open_date="2020-01-01", close_date="2020-01-02", stake_amount=10, profit_abs=2)
    strategy["trades"].append(trade)
    missing = build_regime_stress(dict(strategy, starting_balance=None), "1h", path)
    assert missing["cost_stress"][0]["total_return_pct"] is None
    assert missing["cost_stress"][0]["max_realized_drawdown_pct"] is None
    full = build_regime_stress(strategy, "1h", path)
    assert not full["coverage"]["partial"] and not full["cost_coverage"]["partial"]
    strategy["backtest_end"] = "2020-01-05"
    strategy["trades"].extend([dict(trade, close_date="2020-01-04"),
                               dict(trade, open_date="bad"), dict(trade, close_date="bad"),
                               dict(trade, open_date="2020-01-03", close_date="2020-01-04"),
                               dict(trade, stake_amount=None)])
    data = build_regime_stress(strategy, "1h", path)
    c = data["coverage"]
    assert c["partial"] and c["included_closes_without_btc"] == 1
    assert c["exclusion_reasons"] == {"invalid_close": 1, "invalid_open": 1, "missing_btc_open_day": 1}
    assert data["cost_coverage"]["exclusion_reasons"] == {"invalid_close": 1, "missing_notional": 1}
    assert data["cost_stress"][0]["total_profit_abs"] == 8


def test_optional_pair_cannot_shorten_default_calendar(client, tmp_path, monkeypatch):
    """Report and export defaults align with the BTC tool even with sparse pair data."""
    import app as web

    days = pd.date_range("2024-01-01", periods=4, tz="UTC")
    path = tmp_path / "btc.feather"
    _prices(path, days, [10, 20, 30, 40])
    _prices(tmp_path / "ETH_USDT-1d.feather", days[1:3], [10, 11])
    strategy = dict(backtest_start="2024-01-01", backtest_end="2024-01-05", starting_balance=100,
                    trades=[dict(close_date="2024-01-04", profit_abs=50, pair="ETH/USDT")])
    monkeypatch.setattr(web, "_stored_strategy_for_analysis", lambda _: ({}, strategy))
    monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", path)
    monkeypatch.setattr(web.CONFIG, "data_dir", str(tmp_path))
    monkeypatch.setattr(web.CONFIG, "crypto_exch", "")
    route = "/api/result/1/period-performance"
    for query, btc, portfolio in [("", 300, 50), ("?pair=", 300, 50), ("?pair=ETH/USDT", 50, 0)]:
        row = client.get(route + query).get_json()["periods"]["years"][0]["series"]
        assert row["BTC"]["return_pct"] == btc
        assert row["Strategy"]["return_pct"] == portfolio
