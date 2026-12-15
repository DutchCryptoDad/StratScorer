"""Integration checks for bounded worker logs on a dedicated Redis socket."""

from pathlib import Path
import subprocess
import sys
import time

import pytest
from redis.exceptions import OutOfMemoryError
from rq import Queue, SimpleWorker

import app as web
import database
import job_logs
import tasks


@pytest.fixture
def worker(test_db, tmp_path, monkeypatch, private_redis):
    """Keep worker output, queue data and API reads in the test environment."""
    monkeypatch.setattr(tasks.CONFIG, "logs_dir", tmp_path / "logs")
    monkeypatch.setattr(tasks, "Redis", lambda **kwargs: private_redis)
    monkeypatch.setattr(tasks, "get_current_job", lambda: None)
    monkeypatch.setattr(web, "redis_conn", private_redis)
    return private_redis


def test_batch_log_ttl(worker, monkeypatch):
    """Check the first and final writes of a registered empty batch."""
    database.create_batch("test", [])
    key = "job_logs:test"
    assert worker.dbsize() == 0
    append = job_logs.LogTail.append
    lifetimes = []

    def observe(tail, line):
        append(tail, line)
        lifetimes.append(worker.ttl(key))
        if len(lifetimes) == 1:
            worker.expire(key, 5)

    monkeypatch.setattr(job_logs.LogTail, "append", observe)
    assert tasks.run_backtest_batch_task("test", [])["success"]
    assert len(lifetimes) >= 2 and min(lifetimes) >= 3599
    assert b"queued 0" in worker.lindex(key, -1)


def test_batch_log_failure(worker, monkeypatch):
    """Keep the last error visible with a finite lifetime."""
    database.create_batch("error", [])

    def fail(_):
        raise RuntimeError("synthetic dispatch failure")

    monkeypatch.setattr(database, "get_pending_batch_items", fail)
    assert not tasks.run_backtest_batch_task("error", [])["success"]
    assert b"FAILED: synthetic" in worker.lindex("job_logs:error", -1)
    assert worker.ttl("job_logs:error") > 0


@pytest.mark.parametrize("exit_code", [0, 1])
def test_single_job_output(worker, tmp_path, monkeypatch, exit_code):
    """Stream real subprocess output for success and failure without Freqtrade."""
    monkeypatch.setattr(tasks.CONFIG, "freqtrade_results_dir", tmp_path / "results")
    monkeypatch.setattr(tasks.CONFIG, "ft_dir", tmp_path)
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(tasks.main, "analyze_strategy", lambda _: {
        "strategy_name": "TestStrategy", "strategy_source_hash": "test",
        "can_short": True, "has_informative": False, "trailing_stop": False,
        "resolver": "test", "resolver_version": "test", "effective_market_type": "futures",
        "timeframe": "1h",
    })
    result_id = database.find_backtests("TestStrategy", ["1h"])[0]["id"]
    monkeypatch.setattr(tasks.results_manager, "process_latest_result", lambda *a, **kw: [result_id])
    popen = subprocess.Popen
    command = [sys.executable, "-c", f"print('first'); print('last'); raise SystemExit({exit_code})"]
    captured = []

    def launch(args, **kw):
        captured.append(args)
        return popen(command, **kw)

    monkeypatch.setattr(tasks.subprocess, "Popen", launch)
    settings = dict(bt_tf=["1h"], bt_tr="20240101-20261201", use_timeframe_detail=True,
                    timeframe_detail="5m", data_download_timerange="20231101-20261201")
    monkeypatch.setattr(tasks.CONFIG, "bt_tr", "20250101-")
    result = tasks.run_backtest_task("TestStrategy", strategy_metadata={"backtest_settings": settings})
    args, = captured
    assert args[args.index("--timerange") + 1] == settings["bt_tr"]
    assert args[args.index("--timeframe-detail") + 1] == "5m"
    assert args[args.index("--timeframe") + 1] == "1h"
    assert result["success"] == (exit_code == 0)
    lines = worker.lrange("job_logs:unknown", 0, -1)
    assert lines[:2] == [b"first", b"last"]
    assert lines[-1].startswith(b"FAILED:" if exit_code else b"last")
    assert worker.ttl("job_logs:unknown") > 0


def test_rollover_and_expiry(worker, client, monkeypatch):
    """Resume both API streams after trimming and wait for actual expiry."""
    database.create_batch("stream", [])
    tail = job_logs.LogTail(worker, "stream")
    key, offset = job_logs.keys("stream")
    for n in range(job_logs.MAX_LINES * 3):
        tail.append(str(n))
    count = job_logs.MAX_LINES * 3
    assert worker.llen(key) == job_logs.MAX_LINES
    assert worker.ttl(offset) > 0
    endpoints = ["/api/backtest/logs/stream", "/api/backtest/batch/stream/logs"]
    for url in endpoints:
        page = client.get(url).get_json()
        assert page["logs"][0] == str(count - job_logs.MAX_LINES)
        assert page["next_start"] == count
    monkeypatch.setattr(job_logs, "TTL_SECONDS", 1)
    tail.append("€" * job_logs.MAX_BYTES)
    assert len(worker.lindex(key, -1)) <= job_logs.MAX_BYTES
    for url in endpoints:
        page = client.get(url, query_string={"start": count}).get_json()
        assert len(page["logs"]) == 1 and page["logs"][0].endswith("...")
        assert page["next_start"] == count + 1
    deadline = time.monotonic() + 4
    while worker.exists(key, offset) and time.monotonic() < deadline:
        time.sleep(.05)
    assert not worker.exists(key, offset)


def test_queue_survives_memory_pressure(worker, caplog, tmp_path, client, monkeypatch):
    """Exercise soft and hard limits while retaining runnable RQ jobs."""
    config = Path(__file__).resolve().parents[1] / "deployment/config/redis.conf"
    policy, = [line.split()[1] for line in config.read_text().splitlines()
               if line.startswith("maxmemory-policy ")]
    assert policy == "noeviction"
    worker.config_set("maxmemory-policy", policy)
    queue = Queue("backtests", connection=worker)
    jobs = [queue.enqueue(sum, [n, 1]) for n in range(12)]
    worker.config_set("maxmemory", 4 * 1024 * 1024)
    for n in range(12000):
        tail = job_logs.LogTail(worker, f"pressure-{n // 500}")
        tail.append("x" * job_logs.MAX_BYTES)
        if tail.disabled:
            break
    assert "memory threshold" in caplog.text
    # Redis can release command buffers between the script and INFO.
    assert 0.70 < worker.info("memory")["used_memory"] / (4 * 1024 * 1024) < 0.80
    assert queue.enqueue(sum, [1]).id
    ids = queue.job_ids
    assert ids[:-1] == [job.id for job in jobs]
    with pytest.raises(OutOfMemoryError):
        for i in range(100):
            worker.set(f"fill:{i}", b"x" * 32768)
    # Keep Redis above its hard limit even as command buffers are released.
    worker.config_set("maxmemory", 3 * 1024 * 1024)
    database.create_batch("full", [])
    assert tasks.run_backtest_batch_task("full", [])["success"]
    assert "Redis log disabled for job full" in caplog.text
    monkeypatch.setattr(web, "task_queue", queue)
    monkeypatch.setattr(web, "get_strategy_inventory", lambda: [{"name": "First"}])
    batch = "batch-1234567890ab"
    response = client.post("/api/backtest/start-batch", json={
        "batch_id": batch, "strategies": ["First"], "timeframes": ["1h"],
    })
    assert response.status_code == 503
    assert database.get_batch(batch)["status"] == "failed"
    assert "queued 0" in (tmp_path / "logs/full.log").read_text()
    assert worker.info("stats")["evicted_keys"] == 0
    assert queue.job_ids == ids
    worker.config_set("maxmemory", 0)
    runner = SimpleWorker([queue], connection=worker)
    monkeypatch.setattr(runner, "subscribe", lambda: None)
    assert runner.work(burst=True)
    assert all(queue.fetch_job(job_id).is_finished for job_id in ids)
