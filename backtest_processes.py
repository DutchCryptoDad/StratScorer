"""Track and terminate Freqtrade process groups owned by backtest workers."""

import json
import os
import signal
import time
from pathlib import Path


_BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def _process_stat(pid):
    fields = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
    return {
        "state": fields[0],
        "parent": int(fields[1]),
        "group": int(fields[2]),
        "cpu_ticks": int(fields[11]) + int(fields[12]),
        "start": int(fields[19]),
    }


def _group_is_running(group):
    for path in Path("/proc").iterdir():
        if path.name.isdecimal():
            try:
                stat = _process_stat(path.name)
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
            if stat["group"] == group and stat["state"] != "Z":
                return True
    return False


def terminate_process_group(group, grace_seconds=5):
    """Send TERM then KILL to an owned group and confirm it has stopped."""
    for sig, grace in ((signal.SIGTERM, grace_seconds), (signal.SIGKILL, 2)):
        try:
            os.killpg(group, sig)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + grace
        while _group_is_running(group):
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        else:
            return True
    return False


def record_process(logs_dir, job_id, pid, strategy, timeframe, results_dir):
    """Persist process identity for reconciliation after abnormal worker exit."""
    try:
        stat = _process_stat(pid)
        worker = _process_stat(os.getpid())
    except (FileNotFoundError, ProcessLookupError):
        return None
    directory = Path(logs_dir) / "backtest-processes"
    directory.mkdir(mode=0o770, exist_ok=True)
    record = directory / f"{pid}-{stat['start']}.json"
    temporary = record.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "job_id": job_id, "pid": pid, "group": stat["group"], "start": stat["start"],
        "boot_id": _BOOT_ID.read_text().strip(),
        "worker": os.getpid(), "worker_start": worker["start"],
        "strategy": strategy, "timeframe": timeframe, "results_dir": str(results_dir),
    }))
    temporary.replace(record)
    return record


def process_record_state(record):
    """Classify a process record before any operation can signal its group."""
    pid = record["pid"]
    if record["boot_id"] != _BOOT_ID.read_text().strip():
        return "stopped"
    try:
        stat = _process_stat(pid)
        command = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
    except (FileNotFoundError, ProcessLookupError):
        return "uncertain" if _group_is_running(pid) else "stopped"
    if stat["start"] != record["start"]:
        return "stopped"
    if stat["state"] == "Z":
        return "uncertain" if _group_is_running(pid) else "stopped"
    if (
        pid != stat["group"] or pid != record["group"]
        or b"backtesting" not in command
        or os.fsencode(record["results_dir"]) not in command
        or os.fsencode(record["strategy"]) not in command
    ):
        return "uncertain"
    try:
        worker = _process_stat(record["worker"])
    except (FileNotFoundError, ProcessLookupError):
        return "orphaned"
    if worker["start"] != record["worker_start"] or worker["state"] == "Z":
        return "orphaned"
    return "active" if stat["parent"] == record["worker"] else "uncertain"


def read_process_status(logs_dir, record_name, job_id):
    """Report verified process identity and average CPU usage for a job."""
    if not record_name or Path(record_name).name != record_name:
        return None
    try:
        path = Path(logs_dir) / "backtest-processes" / record_name
        record = json.loads(path.read_text())
        if record["job_id"] != job_id:
            return None
        state = process_record_state(record)
        status = {"state": state}
        if state in ("active", "orphaned"):
            stat = _process_stat(record["pid"])
            if stat["start"] != record["start"]:
                return {"state": "stopped"}
            ticks_per_second = os.sysconf("SC_CLK_TCK")
            uptime = float(Path("/proc/uptime").read_text().split()[0])
            elapsed = max(0, uptime - stat["start"] / ticks_per_second)
            status.update({
                "pid": record["pid"],
                "elapsed_seconds": round(elapsed),
                "average_cpu_percent": round(100 * stat["cpu_ticks"] / ticks_per_second / elapsed) if elapsed else 0,
            })
        return status
    except (OSError, ValueError, KeyError):
        return None
