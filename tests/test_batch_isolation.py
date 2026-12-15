"""Regression tests for independently queued batch items."""

import subprocess
import sys
from types import SimpleNamespace

import pytest
from rq.timeouts import JobTimeoutException

import database
import tasks
from backtest_processes import terminate_process_group


def test_batch_orchestrator_enqueues_one_job_per_item(test_db, monkeypatch, tmp_path):
    monkeypatch.setattr(tasks.CONFIG, "logs_dir", str(tmp_path / "logs"))
    snapshot = {"backtest_settings": {"bt_tr": "20240101-20261201"}}
    database.create_batch("batch-isolated", ["First", "Second"], timeframes=["1h"],
                          strategy_metadata_map={"First": snapshot, "Second": snapshot})
    fake_connection = object()
    fake_job = SimpleNamespace(id="batch-isolated", connection=fake_connection)
    monkeypatch.setattr(tasks, "get_current_job", lambda: fake_job)
    redis = SimpleNamespace(eval=lambda *_args: 1)
    monkeypatch.setattr(tasks, "Redis", lambda **_kwargs: redis)
    enqueued = []

    class FakeQueue:
        def __init__(self, _name, connection):
            assert connection is redis

        def enqueue(self, function, batch_id, item_id, **kwargs):
            assert kwargs["job_timeout"] == "30m"
            assert kwargs["strategy_metadata"] == snapshot
            enqueued.append((function.__name__, batch_id, item_id, kwargs["job_id"]))
            return SimpleNamespace(id=kwargs["job_id"])

    monkeypatch.setattr(tasks, "Queue", FakeQueue)
    monkeypatch.setattr(tasks.CONFIG, "batch_item_job_timeout", "30m")
    monkeypatch.setattr(tasks.CONFIG, "job_timeout", "1h", raising=False)
    monkeypatch.setattr(tasks.CONFIG, "batch_job_timeout", "24h")

    result = tasks.run_backtest_batch_task(
        "batch-isolated", ["First", "Second"], timeframes=["1h"]
    )

    assert result["enqueued_count"] == 2
    assert [entry[0] for entry in enqueued] == [
        "run_backtest_batch_item_task", "run_backtest_batch_item_task"
    ]
    items = database.get_batch_items("batch-isolated")
    assert [item["status"] for item in items] == ["queued", "queued"]
    assert all(item["rq_job_id"].startswith("batch-isolated-item-") for item in items)


def test_batch_item_claim_is_idempotent(test_db):
    database.create_batch("batch-claim", ["Only"])
    item = database.get_batch_items("batch-claim")[0]
    database.set_batch_item_rq_job(item["id"], "child-job")

    assert database.claim_batch_item(item["id"]) is True
    assert database.claim_batch_item(item["id"]) is False


def test_cut_off_item_does_not_prevent_later_item_claim(test_db, monkeypatch):
    database.create_batch("batch-cutoff", ["Heavy", "Light"])
    heavy, light = database.get_batch_items("batch-cutoff")
    database.set_batch_item_rq_job(heavy["id"], "heavy-job")
    database.set_batch_item_rq_job(light["id"], "light-job")
    monkeypatch.setattr(tasks, "run_backtest_task", lambda *_args, **_kwargs: {
        "success": False,
        "status": "cut_off",
        "error": "memory threshold",
        "terminal_reason_code": "memory_soft_limit",
        "resource_telemetry": {"peak_rss_bytes": 123},
    })

    tasks.run_backtest_batch_item_task("batch-cutoff", heavy["id"])

    assert database.get_batch_item(heavy["id"])["status"] == "cut_off"
    assert database.claim_batch_item(light["id"]) is True


def test_canceling_batch_waits_for_running_item_and_preserves_results(test_db):
    """Only the running worker confirms its item stopped."""
    database.create_batch("cancel-batch", ["TestStrategy", "Pending"])
    active, pending = database.get_batch_items("cancel-batch")
    assert database.claim_batch_item(active["id"])
    result_id = database.find_backtests("TestStrategy", ["1h"])[0]["id"]
    database.save_batch_item_results(active["id"], [result_id])

    cancellation = database.abort_batch_atomically("cancel-batch", wait_for_running=True)
    assert cancellation["cancellation_pending"]
    assert database.get_batch_item(active["id"])["status"] == "started"
    assert not database.claim_batch_item(pending["id"])
    database.update_batch_item(active["id"], "aborted")
    assert database.get_batch("cancel-batch")["status"] == "aborted"
    assert database.get_batch_item(active["id"])["result_ids"] == str(result_id)


def test_retry_reuses_completed_results_and_rejects_duplicate_admission(test_db, monkeypatch):
    """The retry worker receives prior results and only its own job can claim the item."""
    batch_id = "retry-batch"
    database.create_batch(batch_id, ["TestStrategy"], timeframes=["1h", "4h"])
    item = database.get_batch_items(batch_id)[0]
    item_id = item["id"]
    result_id = database.find_backtests("TestStrategy", ["1h"])[0]["id"]
    database.save_batch_item_results(item_id, [result_id])
    database.update_batch_item(item_id, "failed", terminal_reason_code="rq_job_timeout")
    enqueued = []

    assert database.retry_batch_item(batch_id, item_id, "retry-job", lambda: enqueued.append(True))
    assert not database.retry_batch_item(batch_id, item_id, "duplicate-job", lambda: enqueued.append(False))
    assert enqueued == [True]
    assert not database.claim_batch_item(item_id, "original-job")

    def run(_name, **kwargs):
        assert kwargs["completed_result_ids"] == [result_id]
        return {"success": True, "result_ids": [result_id]}

    monkeypatch.setattr(tasks, "get_current_job", lambda: SimpleNamespace(id="retry-job"))
    monkeypatch.setattr(tasks, "run_backtest_task", run)
    assert tasks.run_backtest_batch_item_task(batch_id, item_id)["success"]


def test_silent_process_can_be_aborted_and_ignoring_term_is_escalated():
    """Cancellation works even after the last log line, with KILL as a fallback."""
    with subprocess.Popen(
        [sys.executable, "-c",
         "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
         "print('ready', flush=True); time.sleep(60)"],
        stdout=subprocess.PIPE, start_new_session=True,
    ) as process:
        lines = []
        try:
            with pytest.raises(tasks.BacktestAborted):
                tasks._stream_backtest(process, lambda: bool(lines), lines.append)
            assert lines == ["ready"]
            assert terminate_process_group(process.pid, grace_seconds=0)
            assert process.wait(timeout=2) == -9
        finally:
            if process.poll() is None:
                process.kill()


def test_batch_timeout_stops_process_and_preserves_prior_timeframe(test_db, monkeypatch, tmp_path):
    """A later RQ timeout retains the earlier timeframe and reaps the process."""
    database.create_batch("timeout-batch", ["TestStrategy"], timeframes=["1h", "4h"])
    item = database.get_batch_items("timeout-batch")[0]
    database.set_batch_item_rq_job(item["id"], "timeout-job")
    first_result = database.find_backtests("TestStrategy", ["1h"])[0]["id"]
    job = SimpleNamespace(id="timeout-job", timeout=60, meta={}, save_meta=lambda: None)
    monkeypatch.setattr(tasks, "get_current_job", lambda: job)
    redis = SimpleNamespace(exists=lambda *_: False, eval=lambda *_: 1)
    monkeypatch.setattr(tasks, "Redis", lambda **_: redis)
    monkeypatch.setattr(tasks.CONFIG, "logs_dir", tmp_path / "logs")
    monkeypatch.setattr(tasks.CONFIG, "freqtrade_results_dir", tmp_path / "results")
    monkeypatch.setattr(tasks.CONFIG, "ft_dir", tmp_path)
    python = tmp_path / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(tasks.main, "analyze_strategy", lambda _: {
        "strategy_name": "TestStrategy", "strategy_source_hash": "test",
        "timeframe": "1h", "can_short": False, "has_informative": False,
        "trailing_stop": False, "resolver": "test", "resolver_version": "test",
        "effective_market_type": "spot",
    })
    monkeypatch.setattr(tasks.results_manager, "process_latest_result", lambda *_, **__: [first_result])

    popen = subprocess.Popen
    processes = []

    def start_process(_command, **kwargs):
        assert kwargs["cwd"] == tmp_path / "results/stratscorer/timeout-job"
        code = (
            "from pathlib import Path; Path('strategy.log').write_text('started')"
            if not processes else "import time; time.sleep(60)"
        )
        process = popen([sys.executable, "-c", code], **kwargs)
        processes.append(process)
        return process

    stream = tasks._stream_backtest

    def output(process, should_abort, write_line):
        if len(processes) == 1:
            return stream(process, should_abort, write_line)
        assert database.get_batch_item(item["id"])["result_ids"] == str(first_result)
        raise JobTimeoutException("test timeout")

    monkeypatch.setattr(tasks.subprocess, "Popen", start_process)
    monkeypatch.setattr(tasks, "_stream_backtest", output)
    try:
        result = tasks.run_backtest_batch_item_task("timeout-batch", item["id"], ["1h", "4h"])
        assert len(processes) == 2 and processes[-1].poll() is not None
        assert result["terminal_reason_code"] == "rq_job_timeout"
        assert "on 4h" in result["error"]
        assert "Completed: 1h" in result["error"]
        saved_item = database.get_batch_item(item["id"])
        assert (tmp_path / "results/stratscorer/timeout-job/strategy.log").is_file()
        assert saved_item["result_ids"] == str(first_result)
        assert saved_item["strategy_source_hash"] == "test"
        assert saved_item["effective_market_type"] == "spot"
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)


@pytest.mark.parametrize(
    ("message", "exit_code", "expected"),
    [
        (
            'Configuration error: Market entry orders require entry_pricing.price_side = "other".',
            0, "Configuration error: Market entry orders require",
        ),
        ("No data found. Terminating.", 2, "No futures candle data available for TestStrategy on 1d"),
    ],
)
def test_backtest_reports_freqtrade_error_without_importing_results(
    test_db, monkeypatch, tmp_path, message, exit_code, expected
):
    """Show the cause for rejected configurations or missing history."""
    monkeypatch.setattr(tasks, "get_current_job", lambda: None)
    redis = SimpleNamespace(exists=lambda *_: False, eval=lambda *_: 1)
    monkeypatch.setattr(tasks, "Redis", lambda **_: redis)
    monkeypatch.setattr(tasks.CONFIG, "logs_dir", tmp_path / "logs")
    monkeypatch.setattr(tasks.CONFIG, "freqtrade_results_dir", tmp_path / "results")
    monkeypatch.setattr(tasks.CONFIG, "ft_dir", tmp_path)
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(tasks.main, "analyze_strategy", lambda _: {
        "strategy_name": "TestStrategy", "strategy_source_hash": "test",
        "can_short": True, "has_informative": False, "trailing_stop": False,
        "resolver": "test", "resolver_version": "test", "effective_market_type": "futures",
        "timeframe": "1d",
    })
    monkeypatch.setattr(tasks.results_manager, "process_latest_result",
                        lambda *args, **kwargs: pytest.fail("A failed run must not import results"))
    popen = subprocess.Popen
    output = f"2026-11-26 10:34:02,409 - freqtrade - ERROR - {message}"
    monkeypatch.setattr(tasks.subprocess, "Popen", lambda _, **kwargs:
                        popen([sys.executable, "-c", f"print({output!r}); raise SystemExit({exit_code})"],
                              **kwargs))

    result = tasks.run_backtest_task("TestStrategy", timeframe="1d")

    assert result["status"] == "failed"
    assert result["error"].startswith(expected)
    assert "Backtest completed successfully" not in (tmp_path / "logs/unknown.log").read_text()
