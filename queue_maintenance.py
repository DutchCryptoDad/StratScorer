"""Cancel known pending StratScorer jobs while producers and workers are offline."""

from redis import Redis
from rq import Queue, Worker

import CONFIG
import database


def cancel_pending(connection):
    """Match both RQ function and database identity. Leave unrelated jobs intact."""
    queue = Queue("backtests", connection=connection)
    if Worker.all(queue=queue) or queue.started_job_registry.count:
        raise RuntimeError("Wait until all backtest workers and active jobs have stopped.")
    canceled = 0
    for job in queue.jobs:
        if job.origin != queue.name or job.get_status() != "queued":
            continue
        if job.func_name == "tasks.run_backtest_task":
            row = database.get_job(job.id)
            if not row or row["status"] != "queued" or row["strategy_name"] != job.args[0]:
                continue
            job.cancel()
            database.update_job_status(job.id, "canceled", "Canceled during maintenance")
        elif job.func_name == "tasks.run_backtest_batch_task":
            batch = database.get_batch(job.args[0])
            if not batch or batch["rq_job_id"] != job.id or batch["status"] != "queued":
                continue
            job.cancel()
            database.abort_batch_atomically(batch["id"], wait_for_running=True)
        elif job.func_name == "tasks.run_backtest_batch_item_task":
            item = database.get_batch_item(job.args[1])
            if (not item or item["batch_id"] != job.args[0] or item["rq_job_id"] != job.id
                    or item["status"] not in ("pending", "queued")):
                continue
            job.cancel()
            database.update_batch_item(item["id"], "aborted", "Canceled during maintenance")
        else:
            continue
        canceled += 1
    return canceled


if __name__ == "__main__":
    database.require_schema_current()
    redis = Redis(host=CONFIG.redis_host, port=CONFIG.redis_port, db=CONFIG.redis_db)
    print(f"Canceled {cancel_pending(redis)} queued StratScorer jobs.")
