"""Regression coverage for applying weights and ranking saved timeframes."""

import json

import pytest

import database
from recalculate_scores import recalculate_and_verify
from scoring_service import config_with_indicator_weights

from tests.test_scoring_v2 import metrics


def test_reweighting_switches_fallback_timeframe_and_persists(client, test_db, tmp_path):
    """Change the winner using identical saved results and a new weight profile."""
    endpoint = "/api/admin/scoring-weights"
    strategy = "TuningFixture"
    results = {}
    fixtures = {
        "1h": {"sharpe": 3.3, "max_drawdown_account": 0.35},
        "4h": {"sharpe": 0.4, "max_drawdown_account": 0.07},
    }
    for timeframe, overrides in fixtures.items():
        data = {**metrics(), **overrides, "strategy_name": strategy, "timeframe": timeframe}
        archive = tmp_path / f"{timeframe}.json"
        archive.write_text(json.dumps({"strategy": {strategy: {"trades": data["trades"]}}}))
        results[timeframe] = database.insert_backtest_result({**data, "json_file_path": str(archive)})

    def winner():
        return next(row for row in client.get("/api/league").json if row["strategy_name"] == strategy)

    assert client.get("/admin/scoring").status_code == 200
    initial = client.get(endpoint).json
    assert sum(initial["weights"].values()) == pytest.approx(100)
    for indicator, timeframe in [("sharpe", "1h"), ("max_drawdown", "4h")]:
        profile = client.get(endpoint).json
        weights = dict.fromkeys(profile["weights"], 0)
        weights[indicator] = 100
        response = client.post(endpoint, json={"weights": weights, "config_hash": profile["config_hash"]})
        assert response.status_code == 200
        assert response.json["complete"] == 5
        assert response.json["scores_changed"] >= 2
        if timeframe == "4h":
            assert response.json["league_timeframes_changed"] == 1
        assert winner()["id"] == results[timeframe]
        assert winner()["scoring_config_hash"] == response.json["config_hash"]
        assert client.get(endpoint).json["weights"] == weights

    earlier_scores = database.get_backtest_score_history(results["1h"])
    assert len({row["config_hash"] for row in earlier_scores if row["scoring_version"] == "v2.1"}) == 2
    assert recalculate_and_verify().recalculated is False

    score_input = metrics()
    new_id = database.insert_backtest_result({**score_input, "strategy_name": "Imported", "timeframe": "1h"})
    database.score_imported_backtest(new_id, score_input)
    new = next(row for row in database.get_best_timeframe_per_strategy() if row["id"] == new_id)
    assert new["scoring_config_hash"] == response.json["config_hash"]

    stale = client.post(endpoint, json={"weights": weights, "config_hash": initial["config_hash"]})
    assert stale.status_code == 409
    invalid = client.post(endpoint, json={"weights": {"sharpe": 100}, "config_hash": response.json["config_hash"]})
    assert invalid.status_code == 400
    assert winner()["id"] == results["4h"]


def test_league_prefers_a_scored_timeframe_over_a_rejected_zero(client, test_db):
    """A rejected timeframe cannot win a zero-score tie on recency."""
    from contextlib import closing

    eligible = database.insert_backtest_result({"strategy_name": "ZeroTie", "timeframe": "4h"})
    rejected = database.insert_backtest_result({"strategy_name": "ZeroTie", "timeframe": "1h"})
    with closing(database.get_db_connection()) as conn, conn:
        conn.executemany(
            """UPDATE backtests SET performance_score = 0, score_grade = ?, score_status = ?,
               run_date = ? WHERE id = ?""",
            [("F", "complete", "2024-01-01", eligible), ("F*", "rejected", "2024-01-02", rejected)],
        )
    winner = next(row for row in client.get("/api/league").json if row["strategy_name"] == "ZeroTie")
    assert winner["id"] == eligible


def test_failed_recalculation_rolls_back_scores_and_profile(client, test_db, monkeypatch):
    """Leave the previous rankings visible if a recalculation fails mid-batch."""
    endpoint = "/api/admin/scoring-weights"
    initial = client.get(endpoint).json
    before = database.get_best_timeframe_per_strategy()
    weights = dict.fromkeys(initial["weights"], 0)
    weights["sharpe"] = 100
    original = database._score_backtest
    attempts = 0

    def fail_midway(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise RuntimeError("interrupted scoring")
        return original(*args, **kwargs)

    monkeypatch.setattr(database, "_score_backtest", fail_midway)
    with pytest.raises(RuntimeError, match="interrupted scoring"):
        database.apply_scoring_profile(config_with_indicator_weights(weights), initial["config_hash"])
    assert attempts == 2
    assert database.get_best_timeframe_per_strategy() == before
    assert client.get(endpoint).json == initial
