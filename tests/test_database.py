"""Unit tests for database module."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import database
import CONFIG

def test_db_connection(tmp_path):
    """Test that we can establish a database connection."""
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)
    try:
        conn = database.get_db_connection()
        assert conn is not None
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        conn.close()
    finally:
        CONFIG.db_dir = original_db_dir

def test_init_db(tmp_path):
    """Test that init_db creates the backtests table."""
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)
    try:
        database.init_db()
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='backtests'")
        result = cursor.fetchone()
        assert result is not None
        assert result[0] == 'backtests'
        conn.close()
    finally:
        CONFIG.db_dir = original_db_dir

def test_insert_backtest_result(tmp_path):
    """Test inserting a backtest result."""
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)
    test_data = {
        "strategy_name": "UnitTestStrategy",
        "timeframe": "15m",
        "timerange": "20240101-20250101",
        "stoploss": -0.05,
        "trailing_stop": True,
        "total_trades": 250,
        "winrate": 0.55,
        "profit_total": 0.75,
        "profit_total_pct": 75.0,
        "profit_factor": 3.0,
        "max_drawdown_abs": 50.0,
        "max_drawdown_account": 0.05,
        "sharpe": 3.5,
        "sortino": 4.0,
        "calmar": 5.0,
        "cagr": 1.2,
        "expectancy": 3.0,
        "json_file_path": "/unit/test.json",
        "strategy_file_path": "/unit/test.py",
        "config_file_path": "/unit/config.json"
    }
    
    try:
        database.init_db()
        database.insert_backtest_result(test_data)
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backtests WHERE strategy_name = 'UnitTestStrategy'")
        result = cursor.fetchone()
        assert result is not None
        assert result['strategy_name'] == 'UnitTestStrategy'
        assert result['timeframe'] == '15m'
        assert result['total_trades'] == 250
        conn.close()
    finally:
        CONFIG.db_dir = original_db_dir

def test_db_directory_creation():
    """Test that db directory is created automatically."""
    import shutil
    import tempfile
    
    # Temporarily change db_dir to a temp location
    original_db_dir = CONFIG.db_dir
    temp_dir = tempfile.mkdtemp()
    test_db_dir = Path(temp_dir) / "test_db"
    
    CONFIG.db_dir = str(test_db_dir)
    
    # This should create the directory
    conn = database.get_db_connection()
    assert test_db_dir.exists()
    
    conn.close()
    
    # Cleanup
    CONFIG.db_dir = original_db_dir
    shutil.rmtree(temp_dir)


def test_init_db_preserves_backtest_job_id(tmp_path):
    """Repeated init_db calls must not erase backtest/job links."""
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)

    try:
        database.init_db()
        database.insert_backtest_result({
            "strategy_name": "JobLinkedStrategy",
            "job_id": "job-123",
            "timeframe": "4h",
            "json_file_path": "/unit/job-linked.json",
        })

        database.init_db()

        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT job_id FROM backtests WHERE strategy_name = ?", ("JobLinkedStrategy",))
        row = cursor.fetchone()
        conn.close()

        assert row is not None
        assert row["job_id"] == "job-123"
    finally:
        CONFIG.db_dir = original_db_dir


def test_insert_backtest_result_skips_same_result_file(tmp_path):
    """Processing the same Freqtrade JSON twice should return one DB row."""
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)

    try:
        database.init_db()
        test_data = {
            "strategy_name": "DuplicateGuardStrategy",
            "job_id": "first-job",
            "timeframe": "4h",
            "total_trades": 10,
            "json_file_path": "/unit/duplicate-result.json",
        }

        first_id = database.insert_backtest_result(test_data)
        second_id = database.insert_backtest_result({**test_data, "job_id": "second-job"})

        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS cnt FROM backtests WHERE strategy_name = ?", ("DuplicateGuardStrategy",))
        row = cursor.fetchone()
        conn.close()

        assert second_id == first_id
        assert row["cnt"] == 1
    finally:
        CONFIG.db_dir = original_db_dir


def test_comparative_statistics_use_automatic_repeat_medians_and_include_zero(tmp_path):
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)
    try:
        database.init_db()
        connection = database.get_db_connection()
        rows = [
            ("VariantA", "1h", 99.0, 4.0, "family-a", "research", "a"),
            ("VariantA", "1h", 60.0, 0.0, "family-a", "holdout", "a"),
            ("VariantB", "1h", 70.0, -0.5, "family-b", "holdout", "b"),
            ("WrongTimeframe", "4h", 100.0, 9.0, "family-c", "holdout", "c"),
        ]
        for index, values in enumerate(rows, start=1):
            connection.execute(
                """
                INSERT INTO backtests (
                    strategy_name, timeframe, performance_score, sharpe,
                    profit_total_pct, max_drawdown_account, total_trades,
                    experiment_family, evaluation_role, trial_id, json_file_path
                ) VALUES (?, ?, ?, ?, ?, 0.10, 100, ?, ?, ?, ?)
                """,
                (*values[:4], values[2], *values[4:], f"/{index}.json"),
            )
        connection.commit()
        excluded_id = connection.execute(
            "SELECT id FROM backtests WHERE strategy_name='VariantB'"
        ).fetchone()[0]
        connection.close()

        stats = database.get_comparative_statistics(timeframe="1h")
        assert stats["raw_backtests"] == 3
        assert stats["total_backtests"] == 2
        assert stats["top_3_strategies"][0]["score"] == 79.5
        assert stats["sharpe"]["median"] == 0.75
        assert stats["sample_composition"] == {"stored_runs": 3}

        excluded = database.get_comparative_statistics(
            timeframe="1h", exclude_backtest_id=excluded_id
        )
        assert excluded["raw_backtests"] == 2
        assert excluded["total_backtests"] == 1
        assert excluded["top_3_strategies"][0]["score"] == 79.5
    finally:
        CONFIG.db_dir = original_db_dir


def test_atomic_replacement_preserves_old_results_when_activation_fails(tmp_path):
    original_db_dir = CONFIG.db_dir
    CONFIG.db_dir = str(tmp_path)
    try:
        database.init_db()
        old_id = database.insert_backtest_result({
            "strategy_name": "ReplaceMe",
            "timeframe": "1h",
            "json_file_path": "/old.json",
        })
        replacement_id = database.insert_backtest_result({
            "strategy_name": "ReplaceMe",
            "timeframe": "1h",
            "job_id": "missing-replacement-job",
            "json_file_path": "/new.json",
        }, reuse_existing=False)
        connection = database.get_db_connection()
        connection.execute(
            "INSERT INTO backtest_scores ("
            "backtest_id, scoring_version, metric_schema, config_hash, data_hash, "
            "status, recommendation, components_json"
            ") VALUES (?, 'v2.0', 'test', 'config', 'data', 'complete', 'test', '{}')",
            (old_id,),
        )
        connection.commit()
        connection.close()

        import pytest
        with pytest.raises(ValueError, match="Replacement job not found"):
            database.replace_backtests(
                [old_id], "missing-replacement-job", [replacement_id]
            )

        connection = database.get_db_connection()
        assert connection.execute(
            "SELECT COUNT(*) FROM backtests WHERE id = ?", (old_id,)
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM backtest_scores WHERE backtest_id = ?", (old_id,)
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM backtest_deletion_authorizations"
        ).fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        connection.close()

        database.create_job("replacement-job", "ReplaceMe", "1h")
        connection = database.get_db_connection()
        connection.execute(
            "UPDATE backtests SET job_id = 'replacement-job' WHERE id = ?",
            (replacement_id,),
        )
        connection.commit()
        connection.close()
        artifacts = database.replace_backtests(
            [old_id], "replacement-job", [replacement_id]
        )
        assert artifacts == ["/old.json"]
        assert database.get_backtest(old_id) is None
        assert database.get_backtest(replacement_id) is not None
        assert database.get_job("replacement-job")["status"] == "completed"
    finally:
        CONFIG.db_dir = original_db_dir
