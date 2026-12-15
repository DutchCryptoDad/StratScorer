"""Read-only systemd timer check shared by web and deployment commands."""

import subprocess
import sys


def check_reconciler():
    """Report a scheduled or currently executing timer without exposing command output."""
    try:
        check = subprocess.run(
            ["systemctl", "show", "stratscorer-reconciler.timer",
             "--property=ActiveState,SubState,NextElapseUSecMonotonic"],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "orange", "The reconciler timer state could not be checked."
    state = dict(line.split("=", 1) for line in check.stdout.splitlines() if "=" in line)
    if check.returncode or not state.get("ActiveState"):
        return "orange", "The reconciler timer state could not be checked."
    if state["ActiveState"] != "active":
        return "red", "The reconciler timer is inactive. Inspect stratscorer-reconciler.timer."
    if state.get("SubState") == "running":
        return "green", "The orphan reconciler is running."
    next_run = state.get("NextElapseUSecMonotonic", "").strip()
    if state.get("SubState") == "waiting" and next_run not in ("", "0", "infinity", "n/a"):
        return "green", "The next orphan reconciliation is scheduled."
    return "red", "No next run scheduled. Inspect stratscorer-reconciler.timer."


if __name__ == "__main__":
    status, reason = check_reconciler()
    print(f"Safety Monitor [{status}]: {reason}")
    sys.exit(0 if status == "green" else 1)
