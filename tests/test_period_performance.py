"""Regression coverage for aligned period analysis and export parity."""

from io import BytesIO

from docx import Document
import pandas as pd

from extended_report_export import add_periods_to_word, comparison_markdown, comparison_word, period_markdown
from period_performance import build_period_performance


def test_periods_align_equity_and_benchmarks_over_exact_dates(tmp_path):
    """Overlay years and cycles while exposing partial and unavailable windows."""
    dates = pd.date_range("2020-05-10", "2024-04-22", tz="UTC")
    btc = pd.DataFrame({
        "date": dates, "open": 100.0, "low": 99.0, "high": 101.0, "close": 100.0, "volume": 5.0
    })
    btc.loc[btc.date == "2020-05-11", "low"] = 20
    btc.loc[btc.date == "2021-01-03", ["high", "close"]] = [210, 200]
    btc_path = tmp_path / "btc.feather"
    btc.to_feather(btc_path)

    pair = pd.DataFrame({
        "date": pd.to_datetime(["2021-01-02", "2021-01-03"], utc=True), "close": [50.0, 60.0]
    })
    pair.to_feather(tmp_path / "ETH_USDT-1d.feather")
    strategy = {
        "backtest_start": "2021-01-01", "backtest_end": "2021-01-04", "starting_balance": 100.0,
        "daily_profit": [["2021-01-02", 10], ["2021-01-03", 11]],
        "trades": [{"pair": "ETH/USDT"}],
    }
    data = build_period_performance(strategy, btc_path, tmp_path, ["ETH/USDT", "untraded"])
    assert data["selected_pairs"] == ["ETH/USDT"]
    year = data["periods"]["years"][0]
    assert year["coverage"] == "partial"
    assert (year["measured_start"], year["measured_end"]) == ("2021-01-02", "2021-01-03")
    assert year["series"]["Strategy"]["return_pct"] == 10.0
    assert year["series"]["BTC"]["return_pct"] == 100.0
    assert year["series"]["ETH/USDT"]["return_pct"] == 20.0
    assert all(series["points"][0][-1] == 0 for series in year["series"].values())

    bounds = next(item for item in data["periods"]["bull_markets"] if item["label"] == "2020 halving")
    assert (bounds["start"], bounds["end"]) == ("2020-05-11", "2021-01-03")
    assert [row["label"] for row in data["periods"]["halvings"]] == ["2020 halving"]
    assert [row["label"] for row in data["periods"]["bull_markets"]] == ["2020 halving"]
    assert data["backtest_coverage"] == {"start": "2021-01-01", "end": "2021-01-03"}

    metadata = {"id": 11, "strategy_name": "Test", "timeframe": "4h"}
    markdown = period_markdown(metadata, [], data)
    assert "2021-01-02 – 2021-01-03" in markdown and "20.00%" in markdown
    word = Document()
    add_periods_to_word(word, data)
    values = [cell.text for table in word.tables for row in table.rows for cell in row.cells]
    assert "2021-01-02 – 2021-01-03" in values and "20.00%" in values
    assert word.tables[0].rows[0]._tr.xpath("./w:trPr/w:tblHeader")
    assert word.inline_shapes


def test_comparison_exports_handle_disjoint_periods():
    """Export run metrics and state the absence of shared coverage in both formats."""
    runs = [
        {"id": 1, "strategy_name": "First", "timeframe": "4h"},
        {"id": 2, "strategy_name": "Second", "timeframe": "1d"},
    ]
    groups = [("Performance", [("Profit", [("10.00%", None), ("20.00%", None)])])]
    charts = {"runs": [], "message": "The available time series have no overlapping test period."}
    markdown = comparison_markdown(runs, groups, charts)
    assert all(value in markdown for value in ("#1 · First · 4h", "#2 · Second · 1d", "20.00%", "no overlapping"))
    word = Document(BytesIO(comparison_word(runs, groups, charts).getvalue()))
    assert "no overlapping" in word.paragraphs[-1].text
    assert word.tables[0].rows[1].cells[2].text == "20.00%"


def test_new_years_and_configured_halvings_create_contiguous_windows(tmp_path):
    """Derive years automatically and split cycles only at a confirmed boundary."""
    days = pd.date_range("2027-12-30", "2028-01-04", tz="UTC")
    btc = pd.DataFrame({
        "date": days, "open": 100.0, "low": [80.0, 79.0, 70.0, 60.0, 70.0, 72.0],
        "high": 105.0, "close": [100.0, 95.0, 90.0, 80.0, 90.0, 100.0], "volume": 5.0,
    })
    path = tmp_path / "btc.feather"
    btc.to_feather(path)
    strategy = {
        "backtest_start": "2027-12-30", "backtest_end": "2028-01-05",
        "starting_balance": 100, "total_trades": 0,
    }
    data = build_period_performance(
        strategy, path, tmp_path, additional_halving_dates=["2028-01-02"],
    )
    assert [row["label"] for row in data["periods"]["years"]] == ["2027", "2028"]
    earlier, current = data["periods"]["halvings"][-2:]
    assert (earlier["end"], current["start"]) == ("2028-01-01", "2028-01-02")
    assert [point[0] for point in earlier["series"]["BTC"]["points"]] == [
        "2027-12-30", "2027-12-31", "2028-01-01"
    ]
    assert earlier["series"]["BTC"]["return_pct"] == -10
    assert not earlier["provisional"] and current["provisional"]


def test_periods_keep_relevant_cycle_when_btc_history_is_missing(tmp_path):
    """Report a missing benchmark for overlapping cycles without showing unrelated ones."""
    strategy = {
        "backtest_start": "2024-01-01", "backtest_end": "2024-01-05",
        "starting_balance": 100, "total_trades": 0,
    }
    data = build_period_performance(strategy, tmp_path / "absent.feather", tmp_path)
    assert [row["label"] for row in data["periods"]["halvings"]] == ["2020 halving"]
    assert data["periods"]["halvings"][0]["unavailable_series"] == ["BTC"]
    assert [row["label"] for row in data["periods"]["bull_markets"]] == ["2020 halving"]
    assert data["periods"]["bull_markets"][0]["coverage"] == "unavailable"


def test_partial_year_has_full_benchmark_chart_without_unobserved_strategy_equity(tmp_path):
    """Show price context before and after the strategy while retaining aligned totals."""
    days = pd.date_range("2020-05-11", "2021-12-31", tz="UTC")
    prices = pd.Series(100.0, index=days)
    prices.loc["2021-07-01"] = 200
    prices.loc["2021-07-03"] = 80
    path = tmp_path / "btc.feather"
    pd.DataFrame({
        "date": days, "open": prices.tolist(), "low": prices.tolist(),
        "high": prices.tolist(), "close": prices.tolist(), "volume": 5.0,
    }).to_feather(path)
    strategy = {
        "backtest_start": "2021-07-01", "backtest_end": "2021-07-05",
        "starting_balance": 100.0, "daily_profit": [["2021-07-02", 10.0]],
    }
    data = build_period_performance(strategy, path, tmp_path)
    year = data["periods"]["years"][0]
    assert (year["chart_start"], year["chart_end"]) == ("2021-01-01", "2021-12-31")
    strategy_points = year["chart_series"]["Strategy"]["points"]
    assert (strategy_points[0][0], strategy_points[-1][0]) == ("2021-07-01", "2021-07-04")
    benchmark = year["chart_series"]["BTC"]["points"]
    assert (benchmark[0][0], benchmark[-1][0]) == ("2021-01-01", "2021-12-31")
    assert next(point[2] for point in benchmark if point[0] == "2021-07-01") == 0
    assert year["series"]["BTC"]["points"][0][0] == "2021-07-01"
    assert year["series"]["BTC"]["return_pct"] == -50
    assert [(row["start"], row["end"]) for row in data["periods"]["bear_markets"]] == [
        ("2021-07-01", "2021-07-03")
    ]


def test_running_year_chart_ends_at_latest_completed_benchmark_day(tmp_path, monkeypatch):
    """Keep the requested Jan–Dec window and plot only data available so far."""
    from datetime import datetime
    import period_performance

    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 9, tzinfo=tz)

    monkeypatch.setattr(period_performance, "datetime", TestClock)
    days = pd.date_range("2026-01-01", "2026-12-08", tz="UTC")
    path = tmp_path / "btc.feather"
    pd.DataFrame({
        "date": days, "open": 100.0, "low": 99.0, "high": 101.0, "close": 100.0, "volume": 5.0,
    }).to_feather(path)
    strategy = {"backtest_start": "2026-06-01", "backtest_end": "2026-07-01",
                "starting_balance": 100, "total_trades": 0}
    year = build_period_performance(strategy, path, tmp_path)["periods"]["years"][0]
    assert year["provisional"]
    assert (year["start"], year["end"]) == ("2026-01-01", "2026-12-31")
    assert year["chart_end"] == "2026-12-08"
    assert year["chart_series"]["BTC"]["points"][-1][0] == "2026-12-08"
    assert year["chart_series"]["Strategy"]["points"][-1][0] == "2026-06-30"
