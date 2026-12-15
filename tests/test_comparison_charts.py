"""Regression tests for the aligned backtest comparison charts."""

import pytest

from comparison_charts import build_comparison_charts


RESULTS = [
    {"id": 11, "strategy_name": "First", "timeframe": "1h"},
    {"id": 12, "strategy_name": "Second", "timeframe": "4h"},
]


def test_comparison_charts_rebase_preserving_common_months_and_peaks():
    """Compare realized balances only inside the shared archive coverage."""
    first = {
        "backtest_start": "2024-01-01",
        "backtest_end": "2024-03-01",
        "starting_balance": 1000,
        "daily_profit": [["2024-01-01", 100], ["2024-01-16", 110], ["2024-02-01", -121]],
        "wins": 2, "draws": 0, "losses": 1,
    }
    second = {
        "backtest_start": "2024-01-15",
        "backtest_end": "2024-02-11",
        "starting_balance": 2000,
        "daily_profit": [["2024-01-20", -200], ["2024-02-10", 400]],
        "wins": 1, "draws": 1, "losses": 1,
    }

    data = build_comparison_charts(RESULTS, [first, second])
    assert (data["start"], data["end"]) == ("2024-01-15", "2024-02-10")
    assert data["months"] == ["2024-01*", "2024-02*"]
    assert data["dates"][0] == "2024-01-15T00:00:00Z"
    assert data["dates"][-1] == "2024-02-10T23:59:59Z"
    run_a, run_b = data["runs"]
    assert run_a["equity"][0] == run_b["equity"][0] == 100
    assert run_a["equity"][-1] == pytest.approx(99)
    assert run_a["drawdown"][-1] == pytest.approx(-10)
    assert run_a["monthly"] == pytest.approx([10, -10])
    assert run_b["equity"][-1] == pytest.approx(110)
    assert run_b["monthly"] == pytest.approx([-10, 22.222222])
    assert run_b["outcomes"] == [1, 1, 1]


def test_comparison_charts_keep_full_run_outcomes_without_equity_overlap():
    """Keep outcomes visible when the selected runs have disjoint test periods."""
    archived = [
        {"backtest_start": f"{year}-01-01", "backtest_end": f"{year}-02-01",
         "starting_balance": 100, "daily_profit": [[f"{year}-01-02", 20]],
         "wins": 1, "draws": 0, "losses": 0}
        for year in (2023, 2024)
    ]
    data = build_comparison_charts(RESULTS, archived)
    assert "overlapping" in data["message"]
    assert "dates" not in data
    assert data["runs"][0]["outcomes"] == [1, 0, 0]


def test_comparison_charts_skip_missing_archive_and_keep_a_flat_no_trade_run():
    """Use a zero-trade starting balance without inventing a missing series."""
    no_trades = {"backtest_start": "2024-01-01", "backtest_end": "2024-01-04",
                 "starting_balance": 100, "total_trades": 0, "wins": 0, "draws": 0, "losses": 0}
    trade = {**no_trades, "total_trades": 1, "daily_profit": [["2024-01-02", 20]], "wins": 1}
    missing = {"id": 13, "strategy_name": "Missing", "timeframe": "1d"}
    data = build_comparison_charts([*RESULTS, missing], [trade, no_trades, {}])
    assert data["runs"][1]["equity"] == [100] * len(data["dates"])
    assert "equity" not in data["runs"][2]
