"""Small, non-sensitive service health checks for the website header."""

from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess

from rq import Worker

import CONFIG
import database


STATUS_RANK = {"green": 0, "orange": 1, "red": 2}


def _result(name, status, reason):
    return {"name": name, "status": status, "reason": reason}


def _database_health():
    try:
        with database.get_db_connection() as connection:
            connection.execute("SELECT 1").fetchone()
        return _result("Database", "green", "SQLite accepted a read-only probe.")
    except Exception:
        return _result("Database", "red", "SQLite is unavailable; inspect the web service logs.")


def _redis_and_worker_health(redis_connection, queue):
    try:
        if not redis_connection.ping():
            raise RuntimeError("Redis ping failed")
        queued = len(queue)
        redis_status = _result("Redis", "green", "Redis responded to PING.")
    except Exception:
        return (
            _result("Redis", "red", "Redis is unavailable; inspect stratscorer-redis.service."),
            _result("Worker", "orange", "Worker state is unknown because Redis is unavailable."),
        )

    try:
        # Worker.all() repairs stale registrations. Status requests must never write.
        active = []
        for key in Worker.all_keys(connection=redis_connection, queue=queue):
            state = redis_connection.hget(key, "state")
            if isinstance(state, bytes):
                state = state.decode()
            if state and state not in {"stopped", "suspended"}:
                active.append(state)
        if not active:
            worker_status = _result(
                "Worker", "red", "No active RQ worker is registered for the backtests queue."
            )
        elif queued >= 10:
            worker_status = _result(
                "Worker", "orange",
                f"{len(active)} worker(s) active, but {queued} backtests are waiting."
            )
        else:
            states = sorted(set(active))
            worker_status = _result(
                "Worker", "green",
                f"{len(active)} worker(s) active ({', '.join(states)}); {queued} queued."
            )
    except Exception:
        worker_status = _result(
            "Worker", "orange", "Redis is reachable, but RQ worker state could not be read."
        )
    return redis_status, worker_status


def _safety_monitor_health():
    try:
        check = subprocess.run(
            ["systemctl", "is-active", "stratscorer-reconciler.timer"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return _result(
            "Safety Monitor", "orange", "The reconciler timer state could not be checked."
        )
    state = check.stdout.strip()
    if check.returncode == 0 and state == "active":
        return _result("Safety Monitor", "green", "The orphan reconciler timer is active.")
    return _result(
        "Safety Monitor", "red",
        f"The orphan reconciler timer is {state or 'unavailable'}; inspect stratscorer-reconciler.timer."
    )


def _read_mem_available():
    for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    raise RuntimeError("MemAvailable missing")


def _resource_health():
    try:
        disk = shutil.disk_usage(Path(CONFIG.db_dir).resolve())
        disk_used_pct = round((disk.used / disk.total) * 100)
        available_memory = _read_mem_available()
        reserve = int(getattr(CONFIG, "backtest_host_memory_reserve_mib", 4096)) * 1024 * 1024
        memory_gib = available_memory / (1024 ** 3)
    except Exception:
        return _result("Host Resources", "orange", "Host memory or disk usage could not be read.")

    if disk_used_pct >= 90 or available_memory < reserve:
        return _result(
            "Host Resources", "red",
            f"Critical resource pressure: disk {disk_used_pct}% used, {memory_gib:.1f} GiB memory available."
        )
    if disk_used_pct >= 80 or available_memory < reserve * 2:
        return _result(
            "Host Resources", "orange",
            f"Resource pressure: disk {disk_used_pct}% used, {memory_gib:.1f} GiB memory available."
        )
    return _result(
        "Host Resources", "green",
        f"Resources are healthy: disk {disk_used_pct}% used, {memory_gib:.1f} GiB memory available."
    )


def collect_service_health(redis_connection, queue):
    """Return header-safe health summaries without exposing exception details."""
    redis_status, worker_status = _redis_and_worker_health(redis_connection, queue)
    services = [
        _result("Web", "green", "The StratScorer web service is responding."),
        _database_health(),
        redis_status,
        worker_status,
        _safety_monitor_health(),
        _resource_health(),
    ]
    overall = max(services, key=lambda item: STATUS_RANK[item["status"]])["status"]
    return {
        "overall": overall,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "services": services,
    }
