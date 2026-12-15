"""Calculation and provenance tests for opt-in scoring v2."""

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from scoring import StrategyScorer
from scoring_service import calculate_score
from scoring_v2 import CONFIG_PATH, calculate_expectancy_r


ROOT = Path(__file__).parents[1]


def trades(count=100, win_ratio=0.02, loss_ratio=-0.01, risk=-0.10):
    result = []
    for index in range(count):
        profit_ratio = win_ratio if index < int(count * 0.60) else loss_ratio
        result.append(
            {
                "profit_ratio": profit_ratio,
                "initial_stop_loss_ratio": risk,
                "stake_amount": 50 + index * 11,
                "profit_abs": profit_ratio * (50 + index * 11),
            }
        )
    return result


def metrics():
    return {
        "total_trades": 100,
        "profit_factor": 1.5,
        "max_drawdown_account": 0.20,
        "sharpe": 1.1,
        "sortino": 2.5,
        "calmar": 13.0,
        "cagr": 0.24,
        "sqn": 3.2,
        "winrate": 0.60,
        "expectancy": 25.0,
        "trades": trades(),
    }


def canonical_hash(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def test_expectancy_r_is_dimensionally_correct():
    result = calculate_expectancy_r(trades())
    # 60 * +0.2R and 40 * -0.1R => +0.08R mean expectancy.
    assert result["status"] == "complete"
    assert result["value"] == pytest.approx(0.08)
    assert result["unit"] == "R per trade"
    assert result["sample_size"] == 100
    assert result["coverage"] == 1.0


def test_expectancy_r_is_invariant_to_stake_and_currency_scaling():
    original = trades()
    scaled = deepcopy(original)
    for trade in scaled:
        trade["stake_amount"] *= 37
        trade["profit_abs"] *= 37
    assert calculate_expectancy_r(original)["value"] == pytest.approx(
        calculate_expectancy_r(scaled)["value"]
    )
    assert calculate_expectancy_r(original)["input_hash"] == calculate_expectancy_r(
        scaled
    )["input_hash"]


def test_zero_expectancy_is_complete_but_missing_risk_is_unavailable():
    zero = [
        {"profit_ratio": 0.01, "initial_stop_loss_ratio": -0.10},
        {"profit_ratio": -0.01, "initial_stop_loss_ratio": -0.10},
    ]
    zero_result = calculate_expectancy_r(zero)
    assert zero_result["status"] == "complete"
    assert zero_result["value"] == pytest.approx(0.0)

    unavailable = calculate_expectancy_r([{"profit_ratio": 0.01}])
    assert unavailable["status"] == "unavailable"
    assert unavailable["value"] is None
    assert unavailable["invalid_reasons"] == {"invalid_initial_stop_risk": 1}


def test_expectancy_hash_includes_invalid_trade_coverage():
    valid = trades()
    with_invalid_trade = valid + [{"profit_ratio": 0.01}]
    assert calculate_expectancy_r(valid)["value"] == pytest.approx(
        calculate_expectancy_r(with_invalid_trade)["value"]
    )
    assert calculate_expectancy_r(valid)["input_hash"] != calculate_expectancy_r(
        with_invalid_trade
    )["input_hash"]


def test_v2_ignores_freqtrade_account_expectancy_and_has_full_provenance():
    first = metrics()
    second = {**first, "expectancy": 999_999.0}
    score_a = calculate_score(first, version="v2.0")
    score_b = calculate_score(second, version="v2.0")
    assert score_a["status"] == "complete"
    assert score_a["total_score"] == score_b["total_score"]
    assert score_a["expectancy_r"] == pytest.approx(0.08)
    assert score_a["scoring_version"] == "v2.0"
    assert score_a["metric_schema"] == "stratscorer.score.v2"
    assert len(score_a["config_hash"]) == 64
    assert len(score_a["data_hash"]) == 64


def test_v2_missing_metric_is_unavailable_not_zero():
    data = metrics()
    data["sharpe"] = None
    result = calculate_score(data, version="v2.0")
    assert result["status"] == "unavailable"
    assert result["total_score"] is None
    assert result["grade"] is None
    assert "sharpe" in result["unavailable_reasons"]


def test_v2_deal_breaker_is_rejection_not_missing_evidence():
    data = metrics()
    data["total_trades"] = 20
    data["trades"] = trades(20)
    result = calculate_score(data, version="v2.0")
    assert result["status"] == "rejected"
    assert result["total_score"] == 0.0
    assert result["grade"] == "F*"


def test_v2_boundaries_saturation_and_monotonic_expectancy():
    low = metrics()
    low["trades"] = trades(win_ratio=0.0001, loss_ratio=-0.0001)
    high = metrics()
    high["trades"] = trades(win_ratio=1.0, loss_ratio=-0.01)
    middle = metrics()
    low_score = calculate_score(low, version="v2.0")
    middle_score = calculate_score(middle, version="v2.0")
    high_score = calculate_score(high, version="v2.0")
    assert 0 <= low_score["normalized_metrics"]["expectancy_r"] <= 100
    assert high_score["normalized_metrics"]["expectancy_r"] == 100
    assert low_score["total_score"] < middle_score["total_score"] <= high_score["total_score"]
    assert high_score["total_score"] - low_score["total_score"] <= 7.5


def test_v1_math_and_config_remain_reproducible():
    data = metrics()
    direct = StrategyScorer.calculate_score(data)
    dispatched = calculate_score(data, version="v1.0")
    for field in ("total_score", "grade", "rating", "components", "config_hash"):
        assert dispatched[field] == direct[field]
    assert dispatched["scoring_version"] == "v1.0"
    assert dispatched["metric_schema"] == "stratscorer.score.v1-legacy"


def test_v2_recommendations_are_research_only():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    prohibited = ("BUY", "HOLD", "STRONG BUY", "live trading candidate")
    for grade in config["grades"]["thresholds"]:
        recommendation = grade["recommendation"]
        assert not any(term in recommendation for term in prohibited)
        assert recommendation.startswith("RESEARCH")


def test_frozen_calibration_hash_scope_and_coverage():
    dataset = json.loads(
        (ROOT / "calibration" / "scoring_v2_calibration.json").read_text(
            encoding="utf-8"
        )
    )
    claimed_hash = dataset.pop("dataset_hash")
    assert canonical_hash(dataset) == claimed_hash
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    assert config["calibration"]["dataset_hash"] == claimed_hash
    eligible = [record for record in dataset["records"] if record["eligible"]]
    assert len(eligible) == 171
    assert {record["trading_mode"] for record in eligible} == {"spot", "futures"}
    assert len({record["timeframe"] for record in eligible}) == 8
    assert dataset["scope"]["synthetic_stake_scale_invariance_checks"] == [
        0.5,
        1.0,
        10.0,
    ]


def test_complete_v2_score_is_stored_with_immutable_hashes(test_db):
    import database

    connection = database.get_db_connection()
    row = connection.execute(
        "SELECT id FROM backtests ORDER BY id LIMIT 1"
    ).fetchone()
    connection.close()
    result = calculate_score(metrics(), version="v2.0")
    assert database.update_backtest_score(row["id"], result) == 1
    # Identical provenance is idempotent in history while the active mirror can
    # safely be set to the same immutable result again.
    assert database.update_backtest_score(row["id"], result) == 1
    history = database.get_backtest_score_history(row["id"])
    v2_rows = [
        item
        for item in history
        if item["scoring_version"] == "v2.0"
        and item["config_hash"] == result["config_hash"]
        and item["data_hash"] == result["data_hash"]
    ]
    assert len(v2_rows) == 1
    assert v2_rows[0]["config_hash"] == result["config_hash"]
    assert v2_rows[0]["data_hash"] == result["data_hash"]
    assert v2_rows[0]["status"] == "complete"

    connection = database.get_db_connection()
    active = connection.execute(
        "SELECT scoring_version, scoring_config_hash, scoring_data_hash, "
        "scoring_metric_schema, score_expectancy_r FROM backtests WHERE id = ?",
        (row["id"],),
    ).fetchone()
    connection.close()
    assert active["scoring_version"] == "v2.0"
    assert active["scoring_config_hash"] == result["config_hash"]
    assert active["scoring_data_hash"] == result["data_hash"]
    assert active["scoring_metric_schema"] == "stratscorer.score.v2"
    assert active["score_expectancy_r"] == pytest.approx(0.08)


def test_score_storage_rejects_missing_provenance(test_db):
    import database

    connection = database.get_db_connection()
    result_id = connection.execute("SELECT MIN(id) FROM backtests").fetchone()[0]
    connection.close()
    with pytest.raises(ValueError, match="missing immutable provenance"):
        database.update_backtest_score(result_id, {"total_score": 50.0})


def test_continuous_score_has_no_rejection_boundaries():
    """Former thresholds change individual contributions without resetting the sum."""
    from mcp_finance import score_details
    from scoring_v2 import load_config
    import math

    data = dict(metrics(), total_trades=22, trades=trades(22), profit_factor=.9,
                max_drawdown_account=.65)
    original = calculate_score(data, version="v2.0")
    assert original["status"] == "rejected" and len(original["deal_breakers"]) == 3
    score = calculate_score(data)
    assert score["status"] == "complete" and score["total_score"] > 0
    assert score["scoring_version"] == "v2.1" and score["grade"] != "F*"
    evidence = score_details(data, data, load_config())
    assert evidence["gates"] == {} and evidence["expectancy_requirements"] == {}
    indicators = evidence["indicators"]
    assert indicators["expectancy_r"]["contribution"] > 0
    assert indicators["max_drawdown"]["contribution"] == pytest.approx(15 * .35)
    assert indicators["profit_factor_ln"]["contribution"] == pytest.approx(
        10 * math.log(1.9) / math.log(1 + math.exp(.96195175)))
    assert indicators["total_trades"]["contribution"] == pytest.approx(5 * math.log(23) / math.log(3228))
    assert round(sum(x["contribution"] for x in indicators.values()), 2) == score["total_score"]
    for field, values in (("profit_factor", [.99, 1, 1.01]), ("max_drawdown_account", [.51, .5, .49])):
        scores = [calculate_score(dict(data, **{field: v}))["total_score"] for v in values]
        assert 0 < scores[0] < scores[1] < scores[2] < scores[0] + 1
    assert calculate_score(dict(data, total_trades=0, trades=[]))["total_score"] == 0
    partial = dict(data, trades=trades(22))
    partial["trades"][0].pop("initial_stop_loss_ratio")
    assert calculate_score(partial)["total_score"] > 0
