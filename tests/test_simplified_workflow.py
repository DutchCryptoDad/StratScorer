import json
import zipfile
from pathlib import Path

import CONFIG
import database
import results_manager


def _write_result_zip(root, timestamp, source_text):
    result_name = f"backtest-result-{timestamp}"
    payload = {
        "strategy": {
            "WorkflowStrategy": {
                "timeframe": "1h",
                "timerange": "20200101-20250101",
                "total_trades": 0,
                "profit_total": 0,
                "profit_total_pct": 0,
                "winrate": 0,
                "profit_factor": 0,
                "max_drawdown_abs": 0,
                "max_drawdown_account": 0,
                "sharpe": 0,
                "sortino": 0,
                "calmar": 0,
                "cagr": 0,
                "expectancy": 0,
                "stoploss": -0.1,
                "trailing_stop": False,
                "minimal_roi": {"0": 0.1},
                "trades": [],
            }
        },
        "strategy_comparison": [
            {"key": "WorkflowStrategy", "profit_total_pct": 0}
        ],
    }
    files = {
        f"{result_name}.json": json.dumps(payload),
        f"{result_name}_WorkflowStrategy.py": source_text,
        f"{result_name}_config.json": json.dumps({
            "exchange": {"name": "binance", "key": "secret-key", "secret": "secret-value"},
            "stake_currency": "USDT",
        }),
    }
    zip_path = root / f"{result_name}.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return zip_path


def test_result_import_automatically_records_immutable_redacted_provenance(
    test_db, tmp_path, monkeypatch
):
    results_dir = tmp_path / "freqtrade-results"
    json_dir = tmp_path / "stored-json"
    artifact_dir = tmp_path / "stored-artifacts"
    results_dir.mkdir()
    monkeypatch.setattr(CONFIG, "freqtrade_results_dir", str(results_dir))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(json_dir))
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(artifact_dir))

    archive = _write_result_zip(
        results_dir, "2026-08-17_12-00-00", "class WorkflowStrategy:\n    pass\n"
    )
    provenance = {
        "strategy_metadata": {
            "strategy_source_hash": "queued-hash",
            "timeframe": "5m",
            "resolver": "freqtrade.StrategyResolver",
            "resolver_version": "test",
        }
    }
    result_ids = results_manager.process_latest_result(
        archive.name, job_id="workflow-job", provenance=provenance
    )

    assert len(result_ids) == 1
    row = database.get_backtest(result_ids[0])
    assert row["effective_timeframe"] == row["timeframe"] == "1h"
    assert row["provenance_identity_hash"]
    assert row["result_artifact_hash"]
    assert row["strategy_artifact_hash"] == row["strategy_source_hash"]
    assert row["config_artifact_hash"]
    assert json.loads(row["parameters_json"])["minimal_roi"] == {"0": 0.1}
    assert row["experiment_family"] == f"source:{row['strategy_artifact_hash']}"
    assert row["evaluation_role"] == "research"
    assert row["trial_id"] is None

    stored_config = Path(row["config_file_path"]).read_text(encoding="utf-8")
    assert "secret-key" not in stored_config
    assert "secret-value" not in stored_config
    assert stored_config.count("<redacted>") == 2

    repeated = results_manager.process_latest_result(
        archive.name, job_id="workflow-job", provenance=provenance
    )
    assert repeated == result_ids
    connection = database.get_db_connection()
    assert connection.execute(
        "SELECT COUNT(*) FROM backtests WHERE strategy_name='WorkflowStrategy'"
    ).fetchone()[0] == 1
    connection.close()

    replacement = results_manager.process_latest_result(
        archive.name,
        job_id="replacement-job",
        provenance=provenance,
        reuse_existing=False,
    )
    assert replacement != result_ids
    replacement_row = database.get_backtest(replacement[0])
    assert replacement_row["job_id"] == "replacement-job"
    assert replacement_row["json_file_path"] == row["json_file_path"]


def test_result_import_can_use_an_isolated_job_directory(
    test_db, tmp_path, monkeypatch
):
    shared_dir = tmp_path / "shared-results"
    isolated_dir = tmp_path / "job-results"
    json_dir = tmp_path / "stored-json"
    artifact_dir = tmp_path / "stored-artifacts"
    shared_dir.mkdir()
    isolated_dir.mkdir()
    monkeypatch.setattr(CONFIG, "freqtrade_results_dir", str(shared_dir))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(json_dir))
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(artifact_dir))
    archive = _write_result_zip(
        isolated_dir, "2026-09-27_17-00-00", "class WorkflowStrategy:\n    pass\n"
    )

    result_ids = results_manager.process_latest_result(
        archive.name, job_id="isolated-job", results_dir=isolated_dir
    )

    assert len(result_ids) == 1
    assert database.get_backtest(result_ids[0])["origin_zip_path"] == str(archive.resolve())


def test_job_effective_timeframe_respects_overrides(test_db):
    metadata = dict(strategy_name="Example", timeframe="1h", has_informative=False,
                    strategy_source_hash="abc", resolver="test", resolver_version="1",
                    effective_market_type="spot")
    for key, frames, informative, expected in (
        ("single", "5m", False, "5m"),
        ("multiple", "5m,1h", False, None),
        ("forced", "5m", True, "1h"),
    ):
        metadata["has_informative"] = informative
        database.create_job(key, "Example", frames, strategy_metadata=metadata)
        assert database.get_job(key)["effective_timeframe"] == expected
        database.update_job_strategy_metadata(key, metadata)
        assert database.get_job(key)["effective_timeframe"] == expected


def test_batch_effective_timeframe_and_activity(test_db):
    """Retain the selection and distinguish informative overrides from multiple runs."""
    metadata = dict(strategy_name="Example", timeframe="1h", has_informative=False,
                    strategy_source_hash="abc", resolver="test", resolver_version="1",
                    effective_market_type="spot")
    for key, frames, expected in (("single", ["5m"], "5m"), ("multiple", ["5m", "1h"], None),
                                  ("all", None, None)):
        database.create_batch(key, ["Example"], frames, strategy_metadata_map={"Example": metadata})
        item, = database.get_batch_items(key)
        assert item["effective_timeframe"] == expected
        database.update_job_strategy_metadata(
            key, dict(metadata, has_informative=True), batch_item_id=item["id"]
        )
        assert database.get_batch_item(item["id"])["effective_timeframe"] == "1h"
        entry, = [r for r in database.get_activity_entries() if r["batch_id"] == key]
        assert entry["timeframe"] == (",".join(frames) if frames else "All")
        assert entry["informative_timeframe"] == "1h"
