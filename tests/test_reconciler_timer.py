"""Regression coverage for stale systemd timer state after reinstallation."""

from pathlib import Path
import subprocess
import sys

import pytest

import reconciler_health
import service_health


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("active,sub,next_run,expected", [
    ("active", "elapsed", "infinity", "red"),
    ("active", "waiting", "0", "red"),
    ("active", "waiting", "", "red"),
    ("active", "waiting", "infinity", "red"),
    ("active", "waiting", "2h 25min 41.5s", "green"),
    ("active", "running", "infinity", "green"),
    ("inactive", "dead", "0", "red"),
])
def test_monitor_web_and_cli_agree(monkeypatch, tmp_path, active, sub, next_run, expected):
    """Both checks reject active but unscheduled timers and allow a running oneshot."""
    command = tmp_path / "systemctl"
    command.write_text(
        '#!/bin/sh\n[ "$1" = show ] && [ "$2" = stratscorer-reconciler.timer ] || exit 1\n'
        f'echo ActiveState={active}\necho SubState={sub}\necho "NextElapseUSecMonotonic={next_run}"\n'
    )
    command.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    result = service_health._safety_monitor_health()
    assert result["status"] == expected
    cli = subprocess.run([sys.executable, "-IB", str(ROOT / "reconciler_health.py")],
                         capture_output=True, text=True, check=False)
    assert cli.returncode == (0 if expected == "green" else 1)
    assert result["reason"] in cli.stdout


def test_monitor_timeout(monkeypatch):
    """An unreachable system manager cannot produce a green status."""
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("systemctl", 2)

    monkeypatch.setattr(reconciler_health.subprocess, "run", timeout)
    assert service_health._safety_monitor_health()["status"] == "orange"


def test_reconciler_uses_activation_and_completion():
    """Schedules must be relative to this installation, including after a long run."""
    timer = (ROOT / "deployment/systemd/stratscorer-reconciler.timer").read_text()
    assert "OnActiveSec=1min" in timer and "OnUnitInactiveSec=1min" in timer
    assert "OnBootSec=" not in timer and "Persistent=true" not in timer
    for script in ("install", "update", "health-check"):
        assert 'reconciler_health.py' in (ROOT / f"deployment/{script}.sh").read_text()
