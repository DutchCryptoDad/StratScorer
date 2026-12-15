"""Use isolated local processes to exercise the maintenance stream and shutdown."""

from pathlib import Path
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock

import pytest

import maintenance_commands as commands


def _lines(redis):
    return [line for call in redis.pipeline.return_value.__enter__.return_value.rpush.call_args_list for line in call.args[1:]]


@pytest.mark.parametrize("script", [
    "import time; time.sleep(20)",
    "import time; print('started', flush=True); time.sleep(20)",
    "import time; print('partial', end='', flush=True); time.sleep(20)",
    "import os,time; os.close(1); os.close(2); time.sleep(20)",
    "import subprocess; subprocess.Popen(['sleep', '20'])",
])
def test_command_deadline(script, monkeypatch, tmp_path):
    """Output state and helper processes must never extend the command limit."""
    monkeypatch.setattr(commands, "COMMAND_SECONDS", 0.5)
    redis = MagicMock()
    process = []
    real_popen = subprocess.Popen

    def track(*args, **kwargs):
        process.append(real_popen(*args, **kwargs))
        return process[-1]

    monkeypatch.setattr(subprocess, "Popen", track)
    start = time.monotonic()
    commands.run_command(redis, "key", [sys.executable, "-c", script],
                         tmp_path, "status", threading.Event())
    assert 0.5 <= time.monotonic() - start < 5
    lines = _lines(redis)
    assert "timed out" in lines[-2]
    assert [line for line in lines if line.startswith("__EXIT_CODE__:")] == ["__EXIT_CODE__:-1"]
    assert process[0].stdout.closed and process[0].returncode is not None


def test_download_gets_longer_budget_and_streams(tmp_path, monkeypatch):
    """Preserve progress and prevent stdout from injecting an early exit marker."""
    assert commands.DOWNLOAD_SECONDS == 7200 and commands.COMMAND_SECONDS == 30
    monkeypatch.setattr(commands, "COMMAND_SECONDS", 0.05)
    redis = MagicMock()
    script = "import time; time.sleep(0.2); print('__EXIT_CODE__:7'); print('done', end='')"
    commands.run_command(redis, "key", [sys.executable, "-c", script],
                         tmp_path, "download-spot-data", threading.Event())
    assert _lines(redis) == [" __EXIT_CODE__:7", "done", "Command completed successfully.", "__EXIT_CODE__:0"]


def test_shutdown_cancels_inflight_download(tmp_path):
    """Shutting down the service cancels active maintenance and rejects new work."""
    redis = MagicMock()
    progress = threading.Event()
    redis.pipeline.return_value.__enter__.return_value.rpush.side_effect = lambda *args: progress.set()
    command = [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(20)"]
    manager = commands.Maintenance()
    assert manager.start(redis, "key", command, tmp_path, "download-futures-data")
    try:
        assert progress.wait(timeout=5)
        assert _lines(redis) == ["ready"]
    finally:
        manager.shutdown()
    assert not manager.active
    assert not manager.start(redis, "key", command, tmp_path, "status")
    assert _lines(redis) == ["ready", "Command cancelled.", "__EXIT_CODE__:-1"]


def test_missing_executable(tmp_path):
    """A failed spawn produces one safe status without internal paths."""
    redis = MagicMock()
    commands.run_command(redis, "key", [str(tmp_path / "missing")], tmp_path, "version", threading.Event())
    assert _lines(redis) == ["Command failed.", "__EXIT_CODE__:-1"]


def test_output_and_redis_retention_are_bounded(tmp_path, private_redis):
    """High output volume leaves room for the terminal status."""
    script = "for i in range(1200): print('x' * 3000)"
    commands.run_command(private_redis, "key", [sys.executable, "-c", script],
                         tmp_path, "version", threading.Event())
    lines = private_redis.lrange("key", 0, -1)
    assert len(lines) == commands.MAX_LINES and max(map(len, lines)) <= commands.MAX_BYTES
    assert lines[-3] == b"Additional output omitted." and lines[-1] == b"__EXIT_CODE__:0"
    assert 0 < private_redis.ttl("key") <= commands.OUTPUT_TTL


def test_slow_redis_cannot_hold_command_open(tmp_path, monkeypatch):
    """The watchdog remains independent of the Redis transport."""
    monkeypatch.setattr(commands, "COMMAND_SECONDS", 1.5)
    redis = MagicMock()
    release = threading.Event()
    entered = threading.Event()
    pipe = redis.pipeline.return_value.__enter__.return_value

    def stall():
        entered.set()
        release.wait(10)

    pipe.execute.side_effect = stall
    pidfile = tmp_path / "pid"
    script = "echo $$ > pid; echo started; exec sleep 20"
    thread = threading.Thread(target=commands.run_command, args=(
        redis, "key", ["/bin/sh", "-c", script], tmp_path, "status", threading.Event()))
    thread.start()
    try:
        assert entered.wait(5)
        assert pidfile.is_file()
        deadline = time.monotonic() + 5
        child = Path("/proc", pidfile.read_text().strip())
        while child.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not child.exists()
    finally:
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert _lines(redis)[-1] == "__EXIT_CODE__:-1"


def test_success_does_not_leave_detached_output_helpers(tmp_path):
    """A helper with redirected output must stop when its group leader exits."""
    script = ("import subprocess; print(subprocess.Popen(['sleep', '10'],"
              " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).pid)")
    redis = MagicMock()
    commands.run_command(redis, "key", [sys.executable, "-c", script],
                         tmp_path, "version", threading.Event())
    lines = _lines(redis)
    assert lines[-1] == "__EXIT_CODE__:0"
    try:
        # A terminated orphan can briefly await collection by the system reaper.
        assert Path("/proc", lines[0], "stat").read_text().split()[2] == "Z"
    except FileNotFoundError:
        pass
