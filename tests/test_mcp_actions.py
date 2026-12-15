"""Operator approval, isolation, replay and queue integration."""

from concurrent.futures import ThreadPoolExecutor
import shutil
import subprocess
import time

import pytest
from redis import Redis
from rq import Queue, SimpleWorker

import mcp_control as control

TOKEN = "test-only" * 6
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def operator(test_db, monkeypatch, tmp_path):
    """Enable test-only permissions with isolated operator storage."""
    import CONFIG

    monkeypatch.setenv("STRATSCORER_DB_DIR", CONFIG.db_dir)
    monkeypatch.setenv("STRATSCORER_OPERATOR_TOKEN", TOKEN)
    monkeypatch.setattr(CONFIG, "strategies_dir", str(tmp_path / "empty"))
    with control.store() as db:
        control.configure(db, enabled=True, writes=True)
        control.grant(db, "tester", control.SCOPES)


def _propose(action, args, key="request1", subject="one"):
    return control.propose("tester", subject, action, key, args)["proposal_id"]


def _decide(client, uid, approve=True, headers=HEADERS):
    return client.post("/api/admin/mcp/proposals/" + uid, json={"approve": approve}, headers=headers)


def test_one_shot_decision(operator, app, client):
    """Check operator authentication, replay, revocation and concurrent approval."""
    import database

    args = {"name": "Synthetic", "description": "study"}
    uid = _propose("create_campaign", args)
    assert _decide(client, uid, headers={}).status_code == 403
    assert _decide(client, uid, headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert not database.get_all_campaigns()
    with control.store() as db:
        control.grant(db, "tester", [])
    assert _decide(client, uid).status_code == 403
    with control.store() as db:
        control.grant(db, "tester", control.SCOPES)
    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda _: _decide(app.test_client(), uid).status_code, range(2)))
    assert sorted(codes) == [200, 409]
    assert len(database.get_all_campaigns()) == 1
    repeat = control.propose("tester", "one", "create_campaign", "request1", args)
    assert repeat["receipt"]["campaign_id"] == 1
    other = _propose("create_campaign", args, subject="two")
    assert other != uid
    assert _decide(client, other, False).json["state"] == "rejected"
    assert _decide(client, other).status_code == 409
    expired = _propose("create_campaign", args, "request2")
    with control.store() as db:
        db.execute("UPDATE proposals SET expires=0 WHERE id=?", (expired,))
    assert _decide(client, expired).status_code == 409
    failure = _propose("create_campaign", args, "request3")
    assert _decide(client, failure).json["state"] == "failed"
    assert _decide(client, failure).status_code == 409


def test_note_and_upload(operator, client):
    """Keep earlier notes and store untrusted source outside the loader."""
    import CONFIG
    import database
    from pathlib import Path

    database.save_backtest_note(1, "personal")
    uid = _propose("add_result_note", {"result_id": 1, "note": "new-note"})
    assert _decide(client, uid).json["receipt"]["saved"]
    assert database.get_backtest_note(1) == "personal\n\nnew-note"
    invalid = _propose("add_result_note", {"result_id": 999, "note": "unknown"}, "unknown1")
    assert _decide(client, invalid).status_code == 409
    args = {"filename": "Demo.py", "source": "raise Exception('never execute')"}
    upload = _propose("upload_strategy", args, "example2")
    assert _decide(client, upload).json["receipt"]["status"] == "quarantined"
    assert _decide(client, upload).status_code == 409
    assert not (Path(CONFIG.strategies_dir) / "Demo.py").exists()
    assert (Path(CONFIG.db_dir) / "mcp/uploads" / upload / "Demo.py").read_text() == args["source"]
    with control.store() as db:
        events = str([dict(row) for row in db.execute("SELECT * FROM audit")])
        assert "new-note" not in events and "never execute" not in events
        assert not db.execute("SELECT 1 FROM proposals WHERE payload IS NOT NULL").fetchone()


def harmless_job(*args, **kwargs):
    """Stand in for Freqtrade after the job reaches a real worker."""
    return "test-only"


@pytest.mark.skipif(not shutil.which("redis-server"), reason="requires local redis-server")
def test_approved_queue(operator, client, tmp_path, monkeypatch):
    """Enqueue and cancel with a private Redis socket and run the test worker."""
    import app as web
    import database
    import tasks

    sock = str(tmp_path / "rq.sock")
    process = subprocess.Popen(["redis-server", "--port", "0", "--unixsocket", sock,
                                "--save", "", "--appendonly", "no", "--dir", str(tmp_path)],
                               stdout=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if (tmp_path / "rq.sock").exists():
                break
            time.sleep(.02)
        redis = Redis(unix_socket_path=sock)
        queue = Queue("development", connection=redis)
        monkeypatch.setattr(web, "redis_conn", redis)
        monkeypatch.setattr(web, "task_queue", queue)
        monkeypatch.setattr(web, "resolve_strategy", lambda name: {
            "strategy_name": name, "strategy_source_hash": "b" * 64})
        monkeypatch.setattr(web, "get_strategy_inventory", lambda: [{"name": "Demo"}])
        monkeypatch.setattr(tasks, "run_backtest_task", harmless_job)
        monkeypatch.setattr(tasks, "run_backtest_batch_task", harmless_job)
        run = _propose("start_backtest", {"strategy": "Demo", "timeframes": ["1h"]})
        assert len(queue) == 0
        job = _decide(client, run).json["receipt"]["job_id"]
        assert queue.job_ids == [job] and database.get_job(job)["status"] == "queued"
        assert _decide(client, run).status_code == 409
        abort = _propose("abort_backtest", {"job_id": job}, "request2")
        assert _decide(client, abort).json["receipt"]["status"] == "aborted"
        assert database.get_job(job)["status"] == "aborted"
        batch = _propose("start_batch", {"strategies": ["Demo"], "timeframes": ["1h"]}, "request3")
        receipt = _decide(client, batch).json["receipt"]
        assert database.get_batch(receipt["batch_id"])["rq_job_id"] == receipt["job_id"]
        assert queue.job_ids == [receipt["job_id"]]
        worker = SimpleWorker([queue], connection=redis)
        # No worker-control channel for this one-shot, in-process test.
        monkeypatch.setattr(worker, "subscribe", lambda: None)
        worker.work(burst=True, max_jobs=1)
        assert queue.fetch_job(receipt["job_id"]).return_value() == "test-only"
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_console_access(client, operator):
    """Lock the console API to authenticated local operators and validate policy edits."""
    url = "/api/admin/mcp"
    page = client.get("/admin/mcp")
    assert b"mcpConsole" in page.data and TOKEN.encode() not in page.data
    assert page.data.count(b"v20261215i") >= 2
    assert client.get(url).status_code == 403
    assert client.get(url, headers=HEADERS, environ_base={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    response = client.get(url, headers=HEADERS)
    assert response.headers["Cache-Control"] == "no-store"
    assert not response.json["running"]
    config = dict(enabled=True, port=5105, writes=False, source=False)
    for invalid in [dict(port=1), dict(port=65536), dict(enabled="yes"), dict(extra=True)]:
        assert client.put(url + "/policy", headers=HEADERS, json={**config, **invalid}).status_code == 400
    assert client.put(url + "/policy", headers=HEADERS, json=config).status_code == 200
    for bad in [["source"], ["read", "unknown"], "read"]:
        assert client.put(url + "/clients", headers=HEADERS,
                          json={"id": "demo", "scopes": bad}).status_code == 400
    for scopes in (["read", "note"], []):
        assert client.put(url + "/clients", headers=HEADERS,
                          json={"id": "demo", "scopes": scopes}).status_code == 200
        with control.store() as db:
            assert control.permissions(db, "demo") == ({"read"} if scopes else set())
    with control.store() as db:
        control.configure(db, heartbeat=int(time.time()), active_port=5002)
        for i in range(2010):
            control.record(db, "demo", "get_result", i, "ok")
        assert db.execute("SELECT COUNT(*) FROM audit").fetchone()[0] == 2000
    data = client.get(url, headers=HEADERS).json
    assert data["running"] and data["port"] == 5105 and data["active_port"] == 5002
    assert len(data["events"]) == 100
    assert data["clients"][0]["calls"] == 2000
    with control.store() as db:
        control.configure(db, heartbeat=int(time.time()) - 31)
    assert not client.get(url, headers=HEADERS).json["running"]


def test_console_defaults(client, tmp_path, monkeypatch):
    """Default-deny sensitive access for a new console installation."""
    monkeypatch.setenv("STRATSCORER_DB_DIR", str(tmp_path))
    monkeypatch.setenv("STRATSCORER_OPERATOR_TOKEN", TOKEN)
    data = client.get("/api/admin/mcp", headers=HEADERS).json
    assert not any(data[key] for key in ("enabled", "writes", "source", "running"))
    assert not data["clients"] and not data["proposals"]


def test_console_lan_token(operator, client):
    """Show tokens only at creation and invalidate them when revoked."""
    url = "/api/admin/mcp"
    payload = {"id": "lan:codex-office"}
    assert client.post(url + "/lan-token", json=payload).status_code == 403
    assert client.post(url + "/lan-token", json={"id": "oauth"}, headers=HEADERS).status_code == 400
    reply = client.post(url + "/lan-token", json=payload, headers=HEADERS)
    assert reply.headers["Cache-Control"] == "no-store"
    secret = reply.json["token"]
    assert secret.startswith("ss26_") and len(secret) == 48
    with control.store() as db:
        assert control.permissions(db, payload["id"]) == {"read"}
        assert secret not in str(list(db.iterdump()))
        control.configure(db, active_host="10.77.1.7", active_port=5002)
    status = client.get(url, headers=HEADERS)
    assert secret not in status.text
    assert status.json["lan_url"] == "http://10.77.1.7:5002/mcp"
    assert client.put(url + "/clients", json={**payload, "scopes": []}, headers=HEADERS).status_code == 200
    with control.store() as db:
        assert not db.execute("SELECT * FROM lan_tokens").fetchone()


@pytest.mark.skipif(not shutil.which("redis-server"), reason="Redis unavailable")
def test_status_preserves_registries(client, test_db, tmp_path, monkeypatch):
    """Status reads never reap jobs or remove stale workers."""
    import app as web
    import database

    sock = tmp_path / "status.sock"
    proc = subprocess.Popen(["redis-server", "--port", "0", "--unixsocket", str(sock),
                             "--save", "", "--appendonly", "no", "--dir", str(tmp_path)],
                            stdout=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if sock.exists():
                break
            time.sleep(.02)
        redis = Redis(unix_socket_path=str(sock))
        queue = Queue("development", connection=redis)
        monkeypatch.setattr(web, "redis_conn", redis)
        monkeypatch.setattr(web, "task_queue", queue)
        for reg in (queue.started_job_registry, queue.finished_job_registry, queue.failed_job_registry):
            redis.zadd(reg.key, {"expired": 1, "future": 4000000000})
        redis.sadd("rq:workers:development", "rq:worker:gone")
        before = {key: redis.dump(key) for key in redis.keys()}
        db = database.get_db_connection()
        try:
            rows = list(db.iterdump())
            status = client.get("/api/queue/status").get_json()
            assert all(status[f"rq_{key}_jobs"] == 2 for key in ("started", "finished", "failed"))
            assert client.get("/api/service-health").status_code == 200
            assert rows == list(db.iterdump())
            assert before == {key: redis.dump(key) for key in redis.keys()}
        finally:
            db.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
