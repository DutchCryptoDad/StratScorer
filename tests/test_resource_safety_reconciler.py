"""Fail-closed tests for orphaned backtest reconciliation."""

import json
from unittest.mock import Mock

import pytest

import backtest_processes
import database
import resource_safety_reconciler as reconciler


def test_reconciler_marks_missing_started_job_cut_off(test_db, monkeypatch, tmp_path):
    monkeypatch.setattr(reconciler.CONFIG, "logs_dir", str(tmp_path))
    database.create_job("orphan-job", "Orphan", "1h")
    database.update_job_status("orphan-job", "started")
    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtest_jobs SET started_at=datetime('now', '-2 hours') WHERE id='orphan-job'"
    )
    connection.commit()
    connection.close()
    redis = Mock()
    redis.ping.return_value = True
    monkeypatch.setattr(reconciler, "_rq_status", lambda _redis, _job: "missing")

    outcomes = reconciler.reconcile_orphaned_work(
        min_age_seconds=60, redis_connection=redis
    )

    row = database.get_job("orphan-job")
    assert outcomes == [{"type": "job", "id": "orphan-job", "rq_status": "missing"}]
    assert row["status"] == "cut_off"
    assert row["terminal_reason_code"] == "worker_disappeared"


def test_reconciler_fails_closed_when_redis_is_unavailable(test_db):
    database.create_job("still-safe", "Safe", "1h")
    database.update_job_status("still-safe", "started")
    redis = Mock()
    redis.ping.side_effect = ConnectionError("redis unavailable")

    try:
        reconciler.reconcile_orphaned_work(min_age_seconds=0, redis_connection=redis)
    except ConnectionError:
        pass
    else:
        raise AssertionError("Redis failure must propagate")

    assert database.get_job("still-safe")["status"] == "started"


@pytest.mark.parametrize(
    ("state", "db_status", "rq_status", "should_stop"),
    [
        ("orphaned", "failed", "missing", True),
        ("orphaned", "failed", "started", False),
        ("orphaned", "started", "missing", False),
        ("active", "failed", "missing", False),
        ("uncertain", "failed", "missing", False),
    ],
)
def test_reconciler_only_signals_verified_unowned_terminal_groups(
    test_db, monkeypatch, tmp_path, state, db_status, rq_status, should_stop,
):
    """Process cleanup requires verified ownership and agreement from RQ and SQLite."""
    database.create_job("owned", "Strategy", "1h")
    database.update_job_status("owned", db_status)
    monkeypatch.setattr(reconciler.CONFIG, "logs_dir", tmp_path)
    records = tmp_path / "backtest-processes"
    records.mkdir()
    path = records / "record.json"
    path.write_text(json.dumps({"job_id": "owned", "group": 10101}))
    monkeypatch.setattr(reconciler, "_rq_status", lambda *_: rq_status)
    monkeypatch.setattr(reconciler, "process_record_state", lambda _: state)
    terminate = Mock(return_value=True)
    monkeypatch.setattr(reconciler, "terminate_process_group", terminate)

    reconciler._reconcile_processes(Mock())

    assert terminate.call_count == int(should_stop)
    assert path.exists() != should_stop


def test_process_record_with_reused_pid_is_stale(monkeypatch):
    """A new process with the same PID cannot inherit a prior record."""
    monkeypatch.setattr(backtest_processes, "_process_stat", lambda _: {"start": 200})
    record = {"pid": 1, "start": 100, "boot_id": backtest_processes._BOOT_ID.read_text().strip()}
    assert backtest_processes.process_record_state(record) == "stopped"

