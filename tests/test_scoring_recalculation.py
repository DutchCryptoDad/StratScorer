"""Deployment-default and scoring-v2 reconciliation tests."""

import json

import pytest

from recalculate_scores import recalculate_and_verify
from scoring_service import selected_scoring_version


def test_v2_is_default_with_validated_v1_emergency_override(monkeypatch):
    monkeypatch.delenv("STRATSCORER_SCORING_VERSION", raising=False)
    assert selected_scoring_version() == "v2.1"

    monkeypatch.setenv("STRATSCORER_SCORING_VERSION", "v1.0")
    assert selected_scoring_version() == "v1.0"

    monkeypatch.setenv("STRATSCORER_SCORING_VERSION", "invalid")
    with pytest.raises(ValueError, match="must be one of"):
        selected_scoring_version()


def test_recalculation_covers_every_result_and_is_idempotent(tmp_path, monkeypatch):
    import CONFIG
    import database

    monkeypatch.setattr(CONFIG, "db_dir", str(tmp_path / "db"))
    archive = tmp_path / "archive"
    archive.mkdir()
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(archive))
    database.init_db()
    result_id = database.insert_backtest_result(
        {
            "strategy_name": "FallbackFixture",
            "timeframe": "1h",
            "total_trades": 100,
            "winrate": 0.60,
            "profit_factor": 1.5,
            "max_drawdown_account": 0.20,
            "sharpe": 1.1,
            "sortino": 2.5,
            "calmar": 13.0,
            "cagr": 0.24,
            "expectancy": 25.0,
            "sqn": 3.2,
            "json_file_path": "/missing/result.json",
        }
    )
    valid_path = archive / "valid-result.json"
    valid_path.write_text(
        json.dumps(
            {
                "strategy": {
                    "CompleteFixture": {
                        "trades": [
                            {
                                "profit_ratio": 0.02 if index < 60 else -0.01,
                                "initial_stop_loss_ratio": -0.10,
                            }
                            for index in range(100)
                        ]
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    complete_result_id = database.insert_backtest_result(
        {
            "strategy_name": "CompleteFixture",
            "timeframe": "4h",
            "total_trades": 100,
            "winrate": 0.60,
            "profit_factor": 1.5,
            "max_drawdown_account": 0.20,
            "sharpe": 1.1,
            "sortino": 2.5,
            "calmar": 13.0,
            "cagr": 0.24,
            "expectancy": 25.0,
            "sqn": 3.2,
            "json_file_path": str(valid_path),
        }
    )

    first = recalculate_and_verify()
    assert first.recalculated is True
    assert first.total_backtests == 2
    assert first.history_rows == 2
    assert first.complete == 2
    assert first.unavailable == 0
    assert first.active_v2 == 2
    assert first.preserved_fallbacks == 0
    assert first.unresolved == 0

    connection = database.get_db_connection()
    active = connection.execute(
        "SELECT scoring_version, performance_score FROM backtests WHERE id = ?",
        (result_id,),
    ).fetchone()
    history_count = connection.execute(
        "SELECT COUNT(*) FROM backtest_scores WHERE backtest_id = ?",
        (result_id,),
    ).fetchone()[0]
    connection.close()
    assert active["scoring_version"] == "v2.1"
    assert active["performance_score"] is not None
    assert history_count == 1

    second = recalculate_and_verify()
    assert second.recalculated is False
    assert second == first.__class__(**{**first.__dict__, "recalculated": False})

    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtests SET scoring_version = 'v1.0' WHERE id = ?",
        (complete_result_id,),
    )
    connection.commit()
    connection.close()
    repaired = recalculate_and_verify()
    assert repaired.recalculated is True
    assert repaired.unresolved == 0
    assert repaired.active_v2 == 2
