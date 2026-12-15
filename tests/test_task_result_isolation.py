"""Tests for per-job Freqtrade output isolation."""


import CONFIG
import tasks


def test_job_result_directory_is_isolated_and_sanitized(tmp_path, monkeypatch):
    monkeypatch.setattr(CONFIG, "freqtrade_results_dir", str(tmp_path))

    result_dir = tasks._job_results_dir("batch/item unsafe")

    assert result_dir == tmp_path / "stratscorer" / "batch_item_unsafe"
    assert result_dir.is_dir()


def test_result_zip_detection_only_reads_selected_job_directory(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "backtest-result-first.zip").touch()
    (second / "backtest-result-second.zip").touch()

    snapshot = tasks._snapshot_result_zips(first)

    assert set(snapshot) == {"backtest-result-first.zip"}
