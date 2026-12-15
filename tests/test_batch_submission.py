"""Check batch admission and reconciliation against a private Redis socket."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from rq import Queue, SimpleWorker

import app as web
import database
from resource_safety_reconciler import reconcile_orphaned_work
import tasks


BATCH = "batch-1234567890ab"
REQUEST = {"batch_id": BATCH, "strategies": ["First", "Second"], "timeframes": ["1h"]}
START = "/api/backtest/start-batch"


@pytest.fixture
def queue(test_db, monkeypatch, tmp_path, private_redis):
    """Run an isolated RQ queue without access to the normal Redis port."""
    redis = private_redis
    queue = Queue("backtests", connection=redis)
    monkeypatch.setattr(web, "redis_conn", redis)
    monkeypatch.setattr(web, "task_queue", queue)
    monkeypatch.setattr(web, "get_strategy_inventory", lambda: [{"name": n} for n in REQUEST["strategies"]])
    monkeypatch.setattr(tasks.CONFIG, "logs_dir", str(tmp_path / "logs"))
    monkeypatch.setattr(tasks, "Redis", lambda **kw: redis)
    return queue


def check_status(client, status, item_status):
    """Compare SQLite with batch detail and filtered Activity."""
    parent = database.get_batch(BATCH)
    assert parent["status"] == status and parent["rq_job_id"] == BATCH
    assert [item["status"] for item in database.get_batch_items(BATCH)] == [item_status] * 2
    detail = client.get("/api/backtest/batch/" + BATCH).get_json()
    assert detail["batch"]["status"] == status
    visible = "enqueue_unknown" if status == "enqueue_unknown" else item_status
    assert [item["status"] for item in detail["items"]] == [visible] * 2
    activity = "queued" if visible == "pending" else visible
    jobs = client.get("/api/backtest/jobs?status=" + activity).get_json()
    assert jobs["total"] == 2 and all(row["status"] == activity for row in jobs["jobs"])
    if activity != "queued":
        assert client.get("/api/backtest/jobs?status=queued").get_json()["total"] == 0
        assert detail["work_units"]["queued"] == 0


def test_enqueue_failure(queue, client, monkeypatch):
    """A confirmed refusal fails the complete batch and fences delayed delivery."""
    enqueue = Mock(side_effect=ConnectionError("private diagnostic"))
    monkeypatch.setattr(queue, "enqueue", enqueue)
    for _ in range(2):
        response = client.post(START, json=REQUEST)
        assert response.status_code == 503 and response.json["batch_id"] == BATCH
        assert "private diagnostic" not in response.text
        check_status(client, "failed", "failed")
    enqueue.assert_called_once()
    assert database.get_batch(BATCH)["failed_count"] == 2
    assert all(i["terminal_reason_code"] == "enqueue_failed" and i["completed_at"]
               for i in database.get_batch_items(BATCH))
    assert not tasks.run_backtest_batch_task(BATCH, REQUEST["strategies"])["success"]
    assert queue.count == 0
    check_status(client, "failed", "failed")


@pytest.mark.parametrize("lookup_down", [False, True])
def test_lost_acknowledgement(queue, client, monkeypatch, lookup_down):
    """Lose the reply after a real Redis write and dispatch each child once."""
    enqueue = queue.enqueue

    def lose_reply(*args, **kwargs):
        enqueue(*args, **kwargs)
        raise TimeoutError

    with monkeypatch.context() as patch:
        patch.setattr(queue, "enqueue", lose_reply)
        if lookup_down:
            patch.setattr(web, "_rq_batch_job_status", Mock(side_effect=ConnectionError))
        response = client.post(START, json=REQUEST)
        assert response.status_code == (503 if lookup_down else 200)
        check_status(client, "enqueue_unknown" if lookup_down else "queued", "pending")
    reconcile_orphaned_work(min_age_seconds=0, redis_connection=queue.connection)
    check_status(client, "queued", "pending")
    assert client.post(START, json=REQUEST).status_code == 200
    assert client.post(START, json={**REQUEST, "timeframes": ["4h"]}).status_code == 409
    assert queue.job_ids == [BATCH]
    worker = SimpleWorker([queue], connection=queue.connection)
    monkeypatch.setattr(worker, "subscribe", lambda: None)
    worker.work(burst=True, max_jobs=1)
    check_status(client, "started", "queued")
    ids = queue.job_ids
    assert len(set(ids)) == 2
    assert not tasks.run_backtest_batch_task(BATCH, REQUEST["strategies"])["success"]
    assert queue.job_ids == ids
    monkeypatch.setattr(web, "STALE_BATCH_MIN_AGE_SECONDS", 0)
    assert client.get("/api/admin/stale-batches").json["count"] == 0


@pytest.mark.parametrize("manual", [True, False])
def test_unknown_without_queue_entry(queue, client, monkeypatch, manual):
    """An outage remains unresolved until Redis and the age check permit a decision."""
    with monkeypatch.context() as patch:
        patch.setattr(queue, "enqueue", Mock(side_effect=TimeoutError))
        patch.setattr(web, "_rq_batch_job_status", Mock(side_effect=ConnectionError))
        assert client.post(START, json=REQUEST).status_code == 503
    with pytest.raises(ConnectionError):
        reconcile_orphaned_work(redis_connection=Mock(ping=Mock(side_effect=ConnectionError)))
    reconcile_orphaned_work(min_age_seconds=600, redis_connection=queue.connection)
    check_status(client, "enqueue_unknown", "pending")
    if manual:
        monkeypatch.setattr(web, "STALE_BATCH_MIN_AGE_SECONDS", 0)
        assert client.post(f"/api/admin/stale-batches/{BATCH}/reconcile").json["failed_items"] == 2
    else:
        reconcile_orphaned_work(min_age_seconds=0, redis_connection=queue.connection)
    check_status(client, "failed", "failed")


def test_concurrent_replay(queue):
    """Only one request can reserve the same ID."""
    def submit(_):
        with web.app.test_client() as client:
            return client.post(START, json=REQUEST).json["batch_id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(submit, range(3))) == [BATCH] * 3
    assert queue.job_ids == [BATCH]
    assert len(database.get_batch_items(BATCH)) == 2


def test_worker_claim_precedes_queue_confirmation(queue, client, monkeypatch):
    """Late confirmation or failure must not overwrite work already started."""
    def started(*args, **kwargs):
        assert database.claim_batch_start(BATCH, "synthetic.log")
        raise TimeoutError

    monkeypatch.setattr(queue, "enqueue", started)
    response = client.post(START, json=REQUEST)
    assert response.status_code == 200 and response.json["status"] == "started"
    check_status(client, "started", "pending")
    assert database.resolve_batch_enqueue(BATCH, True) == "started"
    assert not database.claim_batch_start(BATCH, "duplicate.log")


def test_confirmation_does_not_revive_cancelled_batch(queue, client, monkeypatch):
    """A cancellation during submission fences an already accepted job."""
    enqueue = queue.enqueue

    def cancel(*args, **kwargs):
        job = enqueue(*args, **kwargs)
        database.abort_batch_atomically(BATCH)
        return job

    monkeypatch.setattr(queue, "enqueue", cancel)
    assert client.post(START, json=REQUEST).json["status"] == "aborted"
    check_status(client, "aborted", "aborted")
    assert not database.claim_batch_start(BATCH, "late.log")
