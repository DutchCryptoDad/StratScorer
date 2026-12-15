import zipfile

import pytest

from portfolio_equity import (
    CHART_SCHEMA_VERSION,
    build_chart_data,
    build_portfolio_series,
)
from report_export import StrategyReportExporter


def fixture_strategy():
    return {
        "strategy_name": "FixtureStrategy",
        "starting_balance": 5_000.0,
        "final_balance": 5_350.0,
        "stake_currency": "USDT",
        "backtest_start": "2024-01-31T00:00:00+00:00",
        "daily_profit": [
            ["2024-01-31", 500.0],
            ["2024-02-01", -250.0],
            ["2024-02-29", 100.0],
        ],
        "trades": [
            {
                "open_date": "2024-01-30T10:00:00+00:00",
                "close_date": "2024-01-31T23:00:00+00:00",
                "profit_abs": 500.0,
                "profit_ratio": 0.50,
                "stake_amount": 1_000.0,
            },
            {
                "open_date": "2024-01-31T22:00:00+00:00",
                "close_date": "2024-02-01T01:00:00+00:00",
                "profit_abs": -250.0,
                "profit_ratio": -0.10,
                "stake_amount": 2_500.0,
            },
            {
                "open_date": "2024-02-20T00:00:00+00:00",
                "close_date": "2024-02-29T23:30:00+00:00",
                "profit_abs": 100.0,
                "profit_ratio": 0.20,
                "stake_amount": 500.0,
            },
        ],
        "max_relative_drawdown": 250.0 / 5_500.0,
        "left_open_trades": [],
    }


def test_realized_equity_matches_independent_portfolio_calculation():
    series = build_portfolio_series(fixture_strategy())
    assert series.available is True
    assert series.final_balance == pytest.approx(5_350.0)
    assert [item.equity_after for item in series.observations] == [5_500.0, 5_250.0, 5_350.0]
    assert series.reconstructed_drawdown == pytest.approx(250.0 / 5_500.0)
    assert series.engine_drawdown == pytest.approx(series.reconstructed_drawdown)


def test_chart_contract_uses_real_starting_balance_and_portfolio_monthly_returns():
    chart = build_chart_data(fixture_strategy())
    assert chart["schema_version"] == CHART_SCHEMA_VERSION
    assert chart["starting_balance"] == 5_000.0
    assert chart["final_balance"] == pytest.approx(5_350.0)
    assert [item["balance"] for item in chart["equity_curve"]] == [
        5_000.0,
        5_500.0,
        5_250.0,
        5_350.0,
    ]
    assert chart["monthly_returns"][0]["return_pct"] == pytest.approx(10.0)
    assert chart["monthly_returns"][1]["return_pct"] == pytest.approx(-150.0 / 5_500.0 * 100)


def test_engine_drawdown_disagreement_is_visible():
    strategy = fixture_strategy()
    strategy["max_relative_drawdown"] = 0.20
    chart = build_chart_data(strategy)
    assert chart["engine_drawdown"]["difference"] > 0.15
    assert "differs from Freqtrade" in " ".join(chart["warnings"])


def test_trade_fallback_groups_timezone_boundaries_in_utc():
    strategy = {
        "starting_balance": 1_000.0,
        "final_balance": 1_010.0,
        "trades": [
            {
                "close_date": "2024-02-01T00:30:00+02:00",
                "profit_abs": 10.0,
                "profit_ratio": 0.99,
            }
        ],
    }
    chart = build_chart_data(strategy)
    assert chart["monthly_returns"][0]["month"] == "2024-01"
    assert chart["monthly_returns"][0]["return_pct"] == pytest.approx(1.0)


def test_left_open_positions_are_disclosed_not_silently_modeled():
    strategy = fixture_strategy()
    strategy["left_open_trades"] = [{"pair": "BTC/USDT"}]
    chart = build_chart_data(strategy)
    assert "left-open trade" in " ".join(chart["warnings"])


def test_word_exporter_uses_identical_chart_contract():
    strategy = fixture_strategy()
    payload = {"strategy": {"FixtureStrategy": strategy}}
    exporter = StrategyReportExporter(
        result_id=1,
        strategy_data=payload,
        validation_data=None,
        db_row={"strategy_name": "FixtureStrategy", "timeframe": "1h"},
    )
    assert exporter.chart_data == build_chart_data(strategy)


def test_word_portfolio_charts_render_from_shared_contract(tmp_path):
    strategy = fixture_strategy()
    exporter = StrategyReportExporter(
        result_id=1,
        strategy_data={"strategy": {"FixtureStrategy": strategy}},
        validation_data=None,
        db_row={"strategy_name": "FixtureStrategy", "timeframe": "1h"},
    )
    exporter._add_equity_curve_chart()
    exporter._add_drawdown_chart()
    exporter._add_monthly_performance_chart()
    output = tmp_path / "chart-smoke.docx"
    exporter.doc.save(output)

    with zipfile.ZipFile(output) as document:
        chart_images = [
            name for name in document.namelist() if name.startswith("word/media/")
        ]

    assert len(chart_images) == 3
    assert exporter.chart_data["starting_balance"] == 5_000.0
    assert exporter.chart_data["final_balance"] == pytest.approx(5_350.0)


def test_invalid_starting_balance_never_falls_back_to_one_thousand():
    chart = build_chart_data({"starting_balance": 0, "daily_profit": [["2024-01-01", 10]]})
    assert chart["status"] == "unavailable"
    assert chart["starting_balance"] == 0
    assert chart["equity_curve"] == []
