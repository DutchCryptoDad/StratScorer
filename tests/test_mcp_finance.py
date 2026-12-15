"""Financial MCP projections against isolated, deterministic evidence."""

from contextlib import closing
from datetime import date
import json
import math

import pandas as pd
import pytest

import CONFIG
import database
from btc_benchmark import build_btc_benchmark
from comparison_charts import build_equity_history
from mcp_analysis import correlation
from mcp_finance import result_evidence, score_details
from mcp_projection import daily_page
from period_performance import build_period_performance
from results_manager import _analysis_config
from scoring_service import config_with_indicator_weights, indicator_weights
from scoring_v2 import load_config
from tests.test_scoring_v2 import metrics
from tests.test_validation import _strategy
import validation


def test_private_metadata_and_missing_archives(client, test_db, tmp_path, monkeypatch, caplog):
    """Distinguish configured selection from observed trades without echoing any raw config."""
    marker = "private-marker-123"
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(tmp_path))
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(tmp_path))
    config = tmp_path / "config.json"
    archive = tmp_path / "path.json"
    strategy = {"trades": [{"pair": "BTC/USDT", "enter_tag": marker}], "strategy": marker,
                "backtest_start": "2024-01-01T01:00:00+01:00", "starting_balance": 900}
    archive.write_text(json.dumps({"strategy": {"TestStrategy": strategy}}))
    with closing(database.get_db_connection()) as db, db:
        db.execute("UPDATE backtests SET personal_note=? WHERE id=1", (marker,))
    url = "/api/result/1?mcp_detail=1"
    for plugin, expected in (("StaticPairList", "static"), ("VolumePairList", "dynamic")):
        selected = _analysis_config({
            "pairlists": [{"method": plugin, "input": marker}],
            "exchange": {"pair_whitelist": [f"P{i}/USDT" for i in range(50)]},
            "fee": 0.001, "stake_amount": "unlimited", "stake_currency": "USDT",
        })
        config.write_text(json.dumps({**selected, "credentials": marker, "source": marker}))
        response = client.get(url)
        assert response.status_code == 200
        assert marker not in response.text and str(tmp_path) not in response.text
        assert "file_path" not in response.text
        meta = response.get_json()["metadata"]
        assert meta["pair_selection"] == expected
        assert meta["configured_pair_count"] == 50 and meta["traded_pair_count"] == 1
        assert meta["traded_pairs"] == ["BTC/USDT"]
        assert meta["start"] == "2024-01-01T00:00:00Z"
        assert meta["configured_fee_ratio"] == .001 and meta["stake_amount"] == "unlimited"
    for entries in ([], [".*/USDT"], ["BTC/USDT", ".*/USDT"]):
        selected = _analysis_config({"exchange": {"pair_whitelist": entries}})
        config.write_text(json.dumps(selected))
        assert client.get(url).get_json()["metadata"]["configured_pair_count"] is None
    archive.unlink()
    config.write_text("invalid-" + marker)
    missing = client.get(url).get_json()["metadata"]
    assert missing["configured_pair_count"] is missing["traded_pair_count"] is None
    assert missing["result_archive"] == missing["config_archive"] == "unavailable"
    assert marker not in client.get("/api/result/9999?mcp_detail=1").text + caplog.text


def test_historical_score_and_simulation(client, test_db, tmp_path, monkeypatch):
    """Require matching provenance and leave the original score and weights in place."""
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(tmp_path))
    row = dict(database.get_backtest(1))
    row["sqn"] = 2
    strategy = metrics()
    (tmp_path / "path.json").write_text(json.dumps({"strategy": {"TestStrategy": strategy}}))
    with closing(database.get_db_connection()) as db, db:
        db.execute("UPDATE backtests SET sqn=2 WHERE id=1")
    database.score_imported_backtest(1, dict(row, trades=strategy["trades"]))
    saved = dict(database.get_backtest(1))
    actual = result_evidence(saved)["score_evidence"]
    assert actual["status"] == "complete" and actual["source"] == "historical"
    assert actual["total_score"] == saved["performance_score"]
    assert actual["config_hash"] == saved["scoring_config_hash"]
    assert result_evidence(dict(saved, scoring_version="v1.0"))["score_evidence"]["status"] == "unavailable"
    assert result_evidence(dict(saved, sharpe=99))["score_evidence"]["status"] == "unavailable"
    route = "/api/mcp/simulate/1"
    weights = indicator_weights(load_config())
    assert client.post(route, json=weights).get_json()["simulated_score"] == saved["performance_score"]
    weights["cagr"] += 5
    assert client.post(route, json=weights).status_code == 400
    weights["win_rate"] -= 5
    simulated = client.post(route, json=weights).get_json()["score_evidence"]
    assert simulated["source"] == "simulation" and simulated["config_hash"] != actual["config_hash"]
    assert dict(database.get_backtest(1)) == saved and database.get_active_scoring_config() is None


def test_score_gate_reasons_and_independent_contributions():
    """Reconstruct every contribution from unrounded raw metrics using reference arithmetic."""
    row = metrics()
    config = load_config()
    weights = indicator_weights(config)
    weights.update(cagr=12.5, win_rate=6)
    for profile in (config, config_with_indicator_weights(weights)):
        evidence = score_details(row, row, profile, "v2.0")
        expected = 0
        for key, indicator in evidence["indicators"].items():
            anchor = profile["anchors"][key]
            raw = indicator["raw"]
            if key == "total_trades":
                score = math.log(raw / anchor["min"]) / math.log(anchor["max"] / anchor["min"])
            else:
                value = math.log(raw) if key == "profit_factor_ln" else raw
                score = (value - anchor["L"]) / (anchor["U"] - anchor["L"])
                if key == "max_drawdown":
                    score = 1 - score
            normalized = min(1, max(score, 0))
            assert indicator["normalized"] == pytest.approx(normalized * 100, abs=1e-10)
            contribution = normalized * indicator_weights(profile)[key]
            assert indicator["contribution"] == pytest.approx(contribution, abs=1e-10)
            expected += contribution
        assert evidence["total_score"] == round(expected, 2)
    assert score_details(dict(row, profit_factor=1), row, config)["status"] == "complete"
    rejected = score_details(dict(row, profit_factor=.9, max_drawdown_account=.51), row, config, "v2.0")
    assert len(rejected["reasons"]) == 2 and rejected["status"] == "rejected"
    assert all(x["contribution"] is None for x in rejected["indicators"].values())
    assert score_details(dict(row, sqn=None), row, config, "v2.0")["reasons"] == ["sqn"]


def test_validation_decision_boundaries():
    """Exercise all reported predicates around the cutoff, and reproduce seed and decisions."""
    data = _strategy([100, -20, -40, 100] * 30)
    checks = validation.run_all(data, config={"mc_paths": 15}, seed=77)
    assert checks == validation.run_all(data, config={"mc_paths": 15}, seed=77)
    assert checks["monte_carlo"]["inputs"]["seed"] == 77
    expectations = {
        "insufficient_profitable_slices": (">=", .6), "profit_concentration": ("<=", .6),
        "slice_dd_outlier": ("<=", .4),
        "dd_mc_95_exceeded": ("<=", min(2 * checks["monte_carlo"]["dd_hist_abs"], .6)),
        "dd_mc_99_exceeded": ("<=", 2.5 * checks["monte_carlo"]["dd_hist_abs"]),
        "losing_streak_exceeded": ("<=", 12), "insufficient_profitable_windows": (">=", .6),
        "max_consecutive_negative_exceeded": ("<=", 3),
        "underwater_duration_exceeded": ("<=", 18), "underwater_fraction_exceeded": ("<=", .75),
    }
    for name in ("time_slicing", "monte_carlo", "rolling_underwater"):
        part = checks[name]
        assert part["pass"] == all(c["pass"] for c in part["checks"].values())
        for key, criterion in part["checks"].items():
            relation, cutoff = expectations.pop(key)
            assert criterion["threshold"] == cutoff and criterion["operator"] == relation
            assert (key in part["flags"]) == (not criterion["pass"])
            known = [False, True, True] if relation == ">=" else [True, True, False]
            assert [validation._criterion(key, cutoff + delta, relation, cutoff)["pass"]
                    for delta in (-.001, 0, .001)] == known
    assert not expectations
    relative = validation.time_slicing(data, {"slice_dd_outlier_floor": 0})
    assert relative["checks"]["slice_dd_outlier"]["operator"] == "<"
    assert not validation._criterion("dd", .5, "<", .5)["pass"]
    thin = validation.run_all(_strategy([1, 2]))
    assert thin["overall_pass"] is None
    assert thin["monte_carlo"]["checks"]["insufficient_observations"]["value"] == 2


def test_daily_pages(tmp_path):
    """Link across one missing close, the year boundary and page changes."""
    days = pd.date_range("2023-10-25", periods=129, tz="UTC").delete(67)
    closes = list(range(80, 80 + len(days)))
    path = tmp_path / "daily.feather"
    pd.DataFrame(dict(date=days, open=closes, low=closes, high=closes, close=closes, volume=1)).to_feather(path)
    strategy = {"starting_balance": 1000, "backtest_start": "2023-10-25", "backtest_end": "2024-03-02",
                "daily_profit": [["2023-12-31", -10], ["2024-01-01", 20]]}
    analysis = build_btc_benchmark(strategy, path)
    years = build_period_performance(strategy, path, tmp_path)["periods"]["years"]
    pages = [daily_page(analysis, page, 50) for page in (1, 2, 3)]
    assert all(len(json.dumps(page).encode()) < 64 * 1024 for page in pages)
    assert all(page["dataset_sha256"] == analysis["coverage"]["dataset"]["sha256"] for page in pages)
    rows = [item for page in pages for item in page["items"]]
    assert [row["date"] for row in rows] == [d.date().isoformat() for d in days]
    assert sum(row["gap_days"] for row in rows) == 1 and not any(row["filled"] for row in rows)
    for key in ("btc", "strategy"):
        def compound(group):
            return 100 * (math.prod(1 + r[key + "_return_pct"] / 100 for r in group) - 1)
        assert compound(rows) == pytest.approx(analysis["metrics"][key]["total_return_pct"], abs=1e-9)
        for year in years:
            value = compound(r for r in rows if r["date"].startswith(year["label"]))
            assert value == pytest.approx(year["series"][key.capitalize() if key == "strategy" else "BTC"]["return_pct"], abs=1e-9)
    assert daily_page(analysis, 4, 50)["items"] == []
    flat = build_btc_benchmark(dict(strategy, daily_profit=[["2024-01-01", 0]]), path)
    assert flat["metrics"]["daily_correlation"] is None
    json.dumps(flat, allow_nan=False)


def test_same_exposure_different_closes():
    """Different settlement days alone give a low correlation without market candles."""
    days = [date(2024, 1, i) for i in range(1, 21)]
    def history(day):
        trade = {"pair": "BTC/USDT", "open_date": days[0].isoformat(),
                 "close_date": days[day].isoformat(), "profit_abs": 50}
        return build_equity_history(dict(backtest_start=days[0].isoformat(), backtest_end="2024-01-21",
                                           starting_balance=1000, trades=[trade]))

    measured = correlation(history(8), history(9))
    assert measured["mark_to_market"]["status"] == "unavailable"
    assert measured["pearson"] == pytest.approx(-1 / 19, abs=1e-12)


def test_trade_ids_survive_pagination_and_new_connections(test_db):
    """Read duplicate fills from fresh SQLite connections with two different page sizes."""
    database.insert_trades(1, [{"pair": "BTC/USDT", "open_date": "2024-01-01"}] * 5103)

    def identifiers(size):
        return [r["trade_id"] for first in range(0, 5103, size)
                for r in database.trade_page(1, first, size)["items"]]

    first = identifiers(50)
    assert len(set(first)) == 5103 and first == sorted(first) == identifiers(37)


def test_outcomes_and_trade_units(client, test_db):
    """Separate flat and missing outcomes and preserve the original REST units."""
    from activity_analysis import build_activity_analysis
    trades = [dict(pair='A/EUR', open_date='2024-01-02', close_date='2024-01-03',
                   profit_abs=a, profit_ratio=r) for a, r in [(10,.1), (0,0), (-5,-.05), (None,None)]]
    database.insert_trades(1, trades)
    for endpoint in ['trades', 'trade-stats']:
        url = '/api/result/1/' + endpoint
        rows = client.get(url).get_json()
        assert client.get(url+'?mcp_page=1&per_page=10').get_json()['items'][0]['pair'] == 'A/EUR'
        if endpoint == 'trades':
            assert rows[0]['profit_ratio'] == rows[0]['profit_pct'] == .1
            assert rows[0]['profit_percent'] == 10
            assert rows[-1]['profit_percent'] is None
        else:
            stats = rows[0]
            assert stats['avg_profit_ratio'] == stats['avg_profit_pct'] == pytest.approx(.05/3)
            assert stats['avg_profit_percent'] == pytest.approx(5/3)
    strategy = dict(trades=trades, backtest_start='2024-01-01', backtest_end='2024-01-04')
    def activity(outcome):
        return build_activity_analysis(strategy, '1h', outcome=outcome)['periods'][0]
    for row in [stats, activity('all')]:
        assert [row[k] for k in ('wins','draws','losses','unknown_outcomes')] == [1,1,1,1]
    assert activity('losing')['trade_count'] == activity('breakeven')['trade_count'] == 1
