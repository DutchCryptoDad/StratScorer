"""Regression tests for controlled backtest resource termination."""

import signal
from unittest.mock import Mock

import backtest_resources


def test_sigkill_is_reported_as_probable_memory_cutoff():
    telemetry = backtest_resources.ResourceTelemetry(peak_rss_bytes=123)

    status, reason, message = backtest_resources.classify_process_failure(
        -signal.SIGKILL, telemetry
    )

    assert status == "cut_off"
    assert reason == "process_sigkill_probable_oom"
    assert "SIGKILL/-9" in message
    assert "probably" in message
    assert "did not retry" in message


def test_monitor_reason_takes_precedence_over_raw_exit_code():
    telemetry = backtest_resources.ResourceTelemetry(
        cutoff_reason="memory_soft_limit",
        cutoff_message="controlled cutoff",
    )

    assert backtest_resources.classify_process_failure(-signal.SIGTERM, telemetry) == (
        "cut_off", "memory_soft_limit", "controlled cutoff"
    )


def test_monitor_requires_sustained_breach(monkeypatch):
    process = Mock(pid=1234)
    process.poll.side_effect = [None, None, None, 0]
    monkeypatch.setattr(backtest_resources.os, "getpgid", lambda _pid: 1234)
    readings = iter([150, 150, 10])
    monkeypatch.setattr(
        backtest_resources, "_process_group_rss_bytes", lambda _group: next(readings)
    )
    monkeypatch.setattr(backtest_resources, "_memory_available_bytes", lambda: 1000)
    terminated = []

    monitor = backtest_resources.BacktestResourceMonitor(
        process,
        max_rss_bytes=100,
        min_available_bytes=1,
        interval_seconds=0.001,
        breach_samples=3,
    )
    monkeypatch.setattr(monitor, "_terminate_process_group", lambda: terminated.append(True))
    monitor.start()
    monitor._thread.join(timeout=1)

    assert terminated == []
    assert monitor.telemetry.peak_rss_bytes == 150

