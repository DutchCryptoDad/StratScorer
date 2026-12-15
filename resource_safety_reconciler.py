"""Fail-closed reconciliation for backtests whose RQ worker disappeared."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from redis import Redis
from rq.job import Job
from rq.exceptions import NoSuchJobError

import CONFIG
import database
from backtest_processes import process_record_state, terminate_process_group


ACTIVE_RQ_STATUSES = {"created", "queued", "started", "deferred", "scheduled"}
ACTIVE_DB_STATUSES = {"queued", "started", "running", "pending"}
TERMINAL_DB_STATUSES = {"completed", "failed", "aborted", "canceled", "cut_off"}


def _age_seconds(value) -> float:
    if not value:
        return 0
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    now = datetime.now(parsed.tzinfo) if parsed.tzinfo else datetime.now(timezone.utc).replace(tzinfo=None)
    return max(0, (now - parsed).total_seconds())


def _rq_status(redis_connection, job_id: str) -> str:
    try:
        status = Job.fetch(job_id, connection=redis_connection).get_status(refresh=True)
    except NoSuchJobError:
        return "missing"
    return getattr(status, "value", str(status))


def _reconcile_processes(connection):
    outcomes = []
    db = database.get_db_connection()
    try:
        terminal_ids = {
            row["job_id"] for row in db.execute(
                "SELECT id AS job_id, status FROM backtest_jobs UNION ALL "
                "SELECT rq_job_id AS job_id, status FROM backtest_batch_items"
            )
            if row["status"] in TERMINAL_DB_STATUSES
        }
    finally:
        db.close()
    for path in (Path(CONFIG.logs_dir) / "backtest-processes").glob("*.json"):
        try:
            record = json.loads(path.read_text())
            state = process_record_state(record)
            if state == "stopped":
                path.unlink(missing_ok=True)
            elif state == "uncertain":
                print(f"Process ownership uncertain for {path.name}")
            elif (
                state == "orphaned"
                and record["job_id"] in terminal_ids
                and _rq_status(connection, record["job_id"]) not in ACTIVE_RQ_STATUSES
                and process_record_state(record) == "orphaned"
            ):
                stopped = terminate_process_group(record["group"])
                outcomes.append({"type": "process", "id": record["job_id"], "stopped": stopped})
                print(f"Orphaned Freqtrade group {record['group']} for {record['job_id']}: stopped={stopped}")
                if stopped:
                    path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError) as exc:
            print(f"Could not verify process record {path.name}: {exc}")
    return outcomes


def reconcile_orphaned_work(*, min_age_seconds=600, redis_connection=None):
    """Cut off proven orphaned jobs/items; Redis failure never mutates state."""
    connection = redis_connection or Redis(
        host=CONFIG.redis_host, port=CONFIG.redis_port, db=CONFIG.redis_db
    )
    connection.ping()
    outcomes = []

    db = database.get_db_connection()
    try:
        unconfirmed = db.execute(
            "SELECT id, rq_job_id, created_at FROM backtest_batches WHERE status='enqueue_unknown'"
        ).fetchall()
        jobs = db.execute(
            "SELECT * FROM backtest_jobs WHERE status IN ('queued', 'started', 'running')"
        ).fetchall()
        items = db.execute(
            "SELECT i.*, b.created_at AS batch_created_at FROM backtest_batch_items i "
            "JOIN backtest_batches b ON b.id=i.batch_id "
            "WHERE i.status IN ('queued', 'started', 'running')"
        ).fetchall()
    finally:
        db.close()

    for row in unconfirmed:
        status = _rq_status(connection, row["rq_job_id"])
        accepted = status in ACTIVE_RQ_STATUSES
        if not accepted and (status not in {"missing", "failed", "stopped", "canceled", "finished"}
                             or _age_seconds(row["created_at"]) < min_age_seconds):
            continue
        outcome = database.resolve_batch_enqueue(row["id"], accepted)
        outcomes.append({"type": "batch", "id": row["id"], "rq_status": status, "status": outcome})

    for row in jobs:
        if _age_seconds(row['started_at'] or row['created_at']) < min_age_seconds:
            continue
        status = _rq_status(connection, row['id'])
        if status in ACTIVE_RQ_STATUSES:
            continue
        message = "Backtest cut off: its worker disappeared before completion."
        database.update_job_status(
            row['id'], 'cut_off', error_message=message,
            terminal_reason_code='worker_disappeared',
        )
        outcomes.append({"type": "job", "id": row['id'], "rq_status": status})

    touched_batches = set()
    for row in items:
        if _age_seconds(row['started_at'] or row['batch_created_at']) < min_age_seconds:
            continue
        rq_job_id = row['rq_job_id']
        if not rq_job_id:
            continue
        status = _rq_status(connection, rq_job_id)
        if status in ACTIVE_RQ_STATUSES:
            continue
        database.update_batch_item(
            row['id'], 'cut_off',
            error_message="Backtest cut off: its worker disappeared before completion.",
            terminal_reason_code='worker_disappeared',
        )
        touched_batches.add(row['batch_id'])
        outcomes.append({"type": "batch_item", "id": row['id'], "rq_status": status})

    for batch_id in touched_batches:
        database.recalculate_batch_counts(batch_id)
    return outcomes + _reconcile_processes(connection)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--min-age", type=int,
        default=int(getattr(CONFIG, "stale_batch_min_age_seconds", 600)),
    )
    arguments = parser.parse_args()
    outcomes = reconcile_orphaned_work(min_age_seconds=arguments.min_age)
    print(f"Reconciled {len(outcomes)} orphaned backtest(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
