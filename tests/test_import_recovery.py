"""Isolated result ingestion, including retries at every persistence boundary."""

from contextlib import closing
from pathlib import Path
import json
import sqlite3
import zipfile

import pytest

import CONFIG
import database
import results_manager as manager
from tests.test_simplified_workflow import _write_result_zip


def rewrite(path, *, config=None, multiple=False):
    """Populate actual trades in a synthetic Freqtrade archive."""
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    name = path.stem + ".json"
    result = json.loads(files[name])
    stats = result["strategy"]["WorkflowStrategy"]
    stats.update(total_trades=2, trades=[{"pair": "BTC/USDT", "profit_ratio": 0.1},
                                        {"pair": "ETH/USDT", "profit_ratio": -0.02}])
    if multiple:
        result["strategy"]["SecondStrategy"] = stats
    files[name] = json.dumps(result)
    if config is not None:
        files[path.stem + "_config.json"] = json.dumps(config)
    with zipfile.ZipFile(path, "w") as archive:
        for key, data in files.items():
            archive.writestr(key, data)


@pytest.fixture
def sample(test_db, tmp_path, monkeypatch):
    """Keep all test artifacts and source archives outside the installation."""
    for name in ("freqtrade_results_dir", "trade_data_jsons_dir", "strategy_and_config_dir"):
        folder = tmp_path / name
        folder.mkdir()
        monkeypatch.setattr(CONFIG, name, str(folder))
    path = _write_result_zip(Path(CONFIG.freqtrade_results_dir), "sample", "class WorkflowStrategy: pass")
    rewrite(path)
    return path


def evidence():
    """Compare persisted rows including IDs but ignoring wall clock timestamps."""
    with closing(database.get_db_connection()) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        return [[{k: row[k] for k in row.keys() if k not in ("created_at", "run_date")}
                 for row in db.execute(f"SELECT * FROM {table} ORDER BY id")]
                for table in ("backtests", "backtest_scores", "trades")]


def artifacts():
    return {p: p.read_bytes() for root in (CONFIG.trade_data_jsons_dir, CONFIG.strategy_and_config_dir)
            for p in Path(root).iterdir()}


@pytest.mark.parametrize("module,step,number", [
    *[(manager, "_store_content_addressed", i) for i in (1, 2, 3)],
    (database, "insert_backtest_result", 1), (database, "_write_backtest_score", 1),
    (database, "score_imported_backtest", 1), (database, "insert_trades", 1),
    (database, "insert_trades", 2),
])
def test_retry_import(sample, tmp_path, monkeypatch, module, step, number):
    """A retry after any write must match an uninterrupted multi-strategy run."""
    rewrite(sample, multiple=True)
    before = evidence()
    with closing(database.get_db_connection()) as db, closing(sqlite3.connect(tmp_path / "stratscorer.db")) as copy:
        db.backup(copy)
    with monkeypatch.context() as patch:
        patch.setattr(CONFIG, "db_dir", str(tmp_path))
        ids = manager.process_latest_result(sample.name)
        assert len(ids) == 2
        expected, files = evidence(), artifacts()
    for path in files:
        path.unlink()
    original = getattr(module, step)
    calls = 0

    def interrupt(*args, **kwargs):
        nonlocal calls
        value = original(*args, **kwargs)
        calls += 1
        if calls == number:
            raise RuntimeError("interrupted")
        return value

    with monkeypatch.context() as patch:
        patch.setattr(module, step, interrupt)
        assert manager.process_latest_result(sample.name) == []
        assert calls == number
    assert evidence() == before
    for _ in range(2):
        assert manager.process_latest_result(sample.name) == ids
        assert evidence() == expected
        assert artifacts() == files


def test_repair_legacy_partial_import(sample):
    """Repair a previously committed row with a missing score and one trade."""
    with closing(database.get_db_connection()) as db, db:
        key = database.insert_backtest_result({
            "strategy_name": "WorkflowStrategy", "timeframe": "1h",
            "origin_zip_hash": manager._sha256_file(sample),
        }, conn=db)
        database.insert_trades(key, [{"pair": "BTC/USDT"}], conn=db)
    assert manager.process_latest_result(sample.name) == [key]
    assert len(database.get_trades(key)) == 2
    assert database.get_backtest(key)["scoring_version"]


def test_archived_config(sample):
    """Unknown provider fields and nested values cannot reach analysis settings."""
    marker = "CANARY_PRIVATE"
    config = {
        "exchange": {"name": "binance", "key": marker, "secret": marker, "password": marker,
                     "ccxt_config": {"headers": [marker]}, "Key-ID": marker,
                     "pair_whitelist": ["BTC/USDT", marker, {"name": marker}, "ETH/USDT:USDT"]},
        "api_server": {"ws_token": marker}, "openrouter_api_key": marker,
        "unknown": [marker, {"nested": marker}], "Api-Key": marker,
        "timeframe": "1h", "timeframe_detail": marker, "fee": 0.001,
        "minimal_roi": {"0": 0.02, "10": [marker], marker: 0.1},
        "stake_currency": "USDT", "stake_amount": "unlimited", "margin_mode": "isolated",
        "trading_mode": "futures", "max_open_trades": {"other": marker},
    }
    rewrite(sample, config=config)
    key, = manager.process_latest_result(sample.name)
    row = database.get_backtest(key)
    path = Path(row["config_file_path"])
    assert marker not in path.read_text()
    assert manager._sha256_file(path) == row["config_artifact_hash"]
    assert json.loads(path.read_text()) == {
        "exchange": {"name": "binance", "key": "<redacted>", "secret": "<redacted>",
                     "password": "<redacted>", "pair_whitelist": ["BTC/USDT", "ETH/USDT:USDT"],
                     "pair_whitelist_partial": True},
        "minimal_roi": {"0": 0.02}, "timeframe": "1h", "fee": 0.001,
        "stake_currency": "USDT", "stake_amount": "unlimited", "margin_mode": "isolated",
        "trading_mode": "futures",
    }
    assert manager._analysis_config({"fee": None, "exchange": [marker]}) == {}
    assert manager._analysis_config(None) == {}


def test_bulk_failure(sample, monkeypatch):
    """Process valid ZIPs even after an error and keep the RQ state consistent."""
    from unittest.mock import Mock
    import tasks

    old, = manager.process_latest_result(sample.name)
    other = _write_result_zip(sample.parent, "another", "class Other: pass")
    bad = sample.parent / "backtest-result-000.zip"
    bad.write_bytes(b"synthetic unreadable zip")
    summary = tasks.process_all_unprocessed_results()
    assert summary["success"] is False and summary["status"] == "failed"
    assert (summary["processed"], summary["skipped"], summary["failed"]) == (1, 1, 1)
    outcomes = {r["filename"]: r for r in summary["files"]}
    assert outcomes[bad.name]["reason"] == "invalid_zip"
    assert outcomes[sample.name]["result_ids"] == [old]
    assert outcomes[other.name]["status"] == "processed"
    assert str(sample.parent) not in json.dumps(summary)
    expected = evidence()
    job = Mock(meta={})
    monkeypatch.setattr(tasks, "get_current_job", lambda: job)
    with pytest.raises(RuntimeError, match="import_summary"):
        tasks.process_all_unprocessed_results()
    job.save_meta.assert_called_once()
    assert job.meta["import_summary"]["failed"] == 1
    assert job.meta["import_summary"]["skipped"] == 2
    bad.unlink()
    assert tasks.process_all_unprocessed_results()["status"] == "completed"
    assert evidence() == expected


def test_bad_trade_fails_whole_archive(sample, monkeypatch):
    """An error in one child row never publishes partial scores or raw errors."""
    original = evidence()

    def fail(*args, **kwargs):
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(database, "insert_trades", fail)
    summary = manager.process_all_results()
    assert summary["files"][0]["reason"] == "import_failed"
    assert "private diagnostic" not in json.dumps(summary)
    assert original == evidence()


def test_import_scan(sample, monkeypatch):
    """Renaming a completed ZIP does not trigger extraction. New bytes do."""
    key, = manager.process_latest_result(sample.name)
    before = evidence()
    renamed = sample.with_name("backtest-result-renamed.zip")
    renamed.write_bytes(sample.read_bytes())
    with monkeypatch.context() as patch:
        patch.setattr(zipfile, "ZipFile", lambda *a, **kw: pytest.fail("unnecessary extraction"))
        summary = manager.process_all_results()
        assert summary["skipped"] == 2
        assert [item["result_ids"] for item in summary["files"]] == [[key], [key]]
        assert evidence() == before
    rewrite(sample, config={"fee": 0.003})
    summary = manager.process_all_results()
    assert summary["skipped"] == summary["processed"] == 1
    assert summary["files"][1]["result_ids"] != [key]
    assert manager.process_all_results()["skipped"] == 2


def test_scan_repairs_missing_artifact_and_incomplete_trades(sample):
    """An incomplete result never qualifies for the digest shortcut."""
    key, = manager.process_latest_result(sample.name)
    expected = artifacts()
    Path(database.get_backtest(key)["json_file_path"]).unlink()
    with closing(database.get_db_connection()) as db, db:
        db.execute("DELETE FROM trades WHERE backtest_id=?", (key,))
    summary = manager.process_all_results()
    assert summary["processed"] == 1
    assert summary["files"][0]["result_ids"] == [key]
    assert artifacts() == expected
    assert len(database.get_trades(key)) == 2
    assert manager.process_all_results()["skipped"] == 1


def test_parallel_imports_share_one_result(sample):
    """Concurrent readers use independent directories and serialize the write."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(pool.map(manager.process_latest_result, [sample.name] * 3))
    assert ids[0] and ids[0] == ids[1] == ids[2]
    assert len(database.get_trades(ids[0][0])) == 2
    assert len(artifacts()) == 3


def test_scan_retries_after_scoring_failure(sample, monkeypatch):
    """The bulk shortcut requires a committed result, even if artifacts exist."""
    from unittest.mock import Mock
    with monkeypatch.context() as patch:
        patch.setattr(database, "score_imported_backtest", Mock(side_effect=RuntimeError))
        assert manager.process_all_results()["failed"] == 1
    assert manager.process_all_results()["processed"] == 1
    assert manager.process_all_results()["skipped"] == 1


def test_scan_rejects_replaced_source(sample, monkeypatch):
    """Reject a source replaced after hashing, then import the new bytes."""
    original = evidence()
    extract = zipfile.ZipFile.extractall

    def replace(archive, *args, **kwargs):
        extract(archive, *args, **kwargs)
        _write_result_zip(sample.parent, "replacement", "class Other: pass").replace(sample)

    with monkeypatch.context() as patch:
        patch.setattr(zipfile.ZipFile, "extractall", replace)
        assert manager.process_all_results()["failed"] == 1
        assert evidence() == original
    assert manager.process_all_results()["processed"] == 1
