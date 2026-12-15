"""Regression coverage for bounded result browsing and safe cleanup previews."""

from __future__ import annotations

import hashlib
from pathlib import Path
from time import monotonic

import pytest


@pytest.fixture
def cleanup_environment(tmp_path, monkeypatch):
    import CONFIG
    import database

    roots = {
        "db": tmp_path / "db",
        "json": tmp_path / "trade_data_jsons",
        "archive": tmp_path / "strategy_and_config_files",
        "strategies": tmp_path / "strategies",
        "retired": tmp_path / "strategies" / "retired",
        "zips": tmp_path / "backtest_results",
        "logs": tmp_path / "logs",
    }
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(CONFIG, "db_dir", str(roots["db"]))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(roots["json"]))
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(roots["archive"]))
    monkeypatch.setattr(CONFIG, "strategies_dir", str(roots["strategies"]))
    monkeypatch.setattr(CONFIG, "retired_strategies_dir", str(roots["retired"]))
    monkeypatch.setattr(CONFIG, "freqtrade_results_dir", str(roots["zips"]))
    monkeypatch.setattr(CONFIG, "logs_dir", str(roots["logs"]))
    database.init_db()
    return roots


def _write(path, content=b"artifact"):
    path.write_bytes(content)
    return str(path)


def _insert_result(database, roots, name, *, timeframe="1h", grade="D", status="complete", source_hash=None, shared_json=None):
    json_path = shared_json or _write(roots["json"] / f"{name}-{timeframe}.json")
    strategy_archive = _write(roots["archive"] / f"{name}-{timeframe}.py", f"class {name}: pass\n".encode())
    config_archive = _write(roots["archive"] / f"{name}-{timeframe}.json", b"{}")
    zip_path = _write(roots["zips"] / f"{name}-{timeframe}.zip", b"zip")
    result_id = database.insert_backtest_result({
        "strategy_name": name, "timeframe": timeframe, "profit_total_pct": -5.0,
        "json_file_path": json_path, "strategy_file_path": strategy_archive,
        "config_file_path": config_archive, "strategy_source_hash": source_hash,
        "effective_market_type": "futures", "origin_zip_path": zip_path,
        "origin_zip_hash": hashlib.sha256(b"zip").hexdigest(),
    }, reuse_existing=False)
    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtests SET performance_score=?, score_grade=?, score_status=? WHERE id=?",
        (50.0 if grade != "N/A" else None, None if grade == "N/A" else grade, status, result_id),
    )
    connection.commit(); connection.close()
    return result_id


def test_results_api_is_bounded_and_filters_d_or_worse(client, cleanup_environment):
    import database
    roots = cleanup_environment
    _insert_result(database, roots, "Delta", grade="D")
    _insert_result(database, roots, "Fail", grade="F")
    _insert_result(database, roots, "Rejected", grade="F", status="rejected")
    _insert_result(database, roots, "Unavailable", grade="N/A", status="unavailable")

    response = client.get("/api/results?per_page=2&grade=D&grade=F&grade=F*")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["per_page"] == 2
    assert payload["total"] == 3
    assert len(payload["results"]) == 2
    assert client.get("/api/results?per_page=101").status_code == 400

    unavailable = client.get("/api/results?grade=N/A").get_json()
    assert unavailable["total"] == 1
    assert unavailable["results"][0]["strategy_name"] == "Unavailable"


def test_preview_and_cleanup_preserve_shared_files_and_active_sources(client, cleanup_environment):
    import CONFIG
    import database
    roots = cleanup_environment
    shared = _write(roots["json"] / "shared.json")
    first = _insert_result(database, roots, "KeepSource", timeframe="1h", shared_json=shared)
    second = _insert_result(database, roots, "KeepSource", timeframe="4h", shared_json=shared)

    preview_response = client.post("/api/results/cleanup/preview", json={"result_ids": [first]})
    assert preview_response.status_code == 201
    preview = preview_response.get_json()
    shared_impact = next(item for item in preview["artifacts"] if item["path"] == shared)
    assert shared_impact["eligible"] is False
    assert shared_impact["retained_references"] == 1
    assert preview["source_retirement"][0]["eligible"] is False

    execute = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"],
        "confirmation": preview["confirmation_phrase"],
    })
    assert execute.status_code == 200
    assert execute.get_json()["status"] == "completed"
    assert database.get_backtest(first) is None
    assert database.get_backtest(second) is not None
    assert Path(shared).exists()
    assert Path(CONFIG.strategies_dir).exists()


def test_f_star_cleanup_preserves_same_strategy_a_plus_result_and_source(
    client, cleanup_environment
):
    """Deleting one weak timeframe must preserve a strong sibling timeframe."""
    import database

    roots = cleanup_environment
    source = roots["strategies"] / "MixedGrade.py"
    source.write_text(
        "from freqtrade.strategy import IStrategy\n"
        "class MixedGrade(IStrategy):\n"
        "    pass\n"
    )
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    good_id = _insert_result(
        database, roots, "MixedGrade", timeframe="1d", grade="A+",
        source_hash=source_hash,
    )
    bad_id = _insert_result(
        database, roots, "MixedGrade", timeframe="5m", grade="F*",
        status="rejected", source_hash=source_hash,
    )
    database.insert_trades(good_id, [{"pair": "BTC/USDT", "profit_ratio": 0.1}])
    database.insert_trades(bad_id, [{"pair": "ETH/USDT", "profit_ratio": -0.1}])

    good_row = database.get_backtest(good_id)
    connection = database.get_db_connection()
    try:
        connection.execute(
            "UPDATE backtests SET json_file_path=?, strategy_file_path=?, "
            "config_file_path=?, origin_zip_path=? WHERE id=?",
            (
                good_row["json_file_path"], good_row["strategy_file_path"],
                good_row["config_file_path"], good_row["origin_zip_path"], bad_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    good_artifacts = [
        Path(good_row[column]) for column in (
            "json_file_path", "strategy_file_path", "config_file_path", "origin_zip_path",
        )
    ]

    filtered = client.get("/api/results?grade=F*&per_page=100").get_json()
    assert [row["id"] for row in filtered["results"]] == [bad_id]

    expanded = client.post(
        "/api/results/selection/expand", json={"result_ids": [bad_id]}
    ).get_json()
    assert expanded["result_ids"] == sorted([good_id, bad_id])
    assert expanded["strategies"] == ["MixedGrade"]

    preview_response = client.post("/api/results/cleanup/preview", json={
        "filters": {"grades": ["F*"]},
        # Even an accidental retirement request must be ineligible while A+ remains.
        "retire_sources": True,
    })
    assert preview_response.status_code == 201
    preview = preview_response.get_json()
    assert preview["result_ids"] == [bad_id]
    assert preview["results"] == [{
        "id": bad_id,
        "strategy_name": "MixedGrade",
        "timeframe": "5m",
        "score": 50.0,
        "grade": "F*",
    }]
    assert len(preview["artifacts"]) == 4
    assert all(not item["eligible"] for item in preview["artifacts"])
    assert all(item["retained_references"] == 1 for item in preview["artifacts"])
    assert all(item["reason"] == "shared by retained results" for item in preview["artifacts"])
    assert preview["source_retirement"] == [{
        "strategy_name": "MixedGrade",
        "path": str(source),
        "source_hash": source_hash,
        "eligible": False,
        "reason": "retained results remain",
    }]

    execute = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"],
        "confirmation": preview["confirmation_phrase"],
    })
    assert execute.status_code == 200
    outcome = execute.get_json()
    assert outcome["status"] == "completed"
    assert outcome["deleted_result_ids"] == [bad_id]
    assert outcome["retired_sources"] == []

    retained = database.get_backtest(good_id)
    assert retained is not None
    assert retained["score_grade"] == "A+"
    assert retained["timeframe"] == "1d"
    assert database.get_backtest(bad_id) is None
    assert source.exists()
    assert all(path.exists() for path in good_artifacts)

    connection = database.get_db_connection()
    try:
        assert connection.execute(
            "SELECT COUNT(*) FROM trades WHERE backtest_id=?", (good_id,)
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM trades WHERE backtest_id=?", (bad_id,)
        ).fetchone()[0] == 0
    finally:
        connection.close()


def test_cleanup_blocks_active_job_created_after_preview(client, cleanup_environment):
    import database
    result_id = _insert_result(database, cleanup_environment, "RacingStrategy")
    preview = client.post("/api/results/cleanup/preview", json={"result_ids": [result_id]}).get_json()
    database.create_job("active-job", "RacingStrategy", "1h")

    response = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"],
        "confirmation": preview["confirmation_phrase"],
    })
    assert response.status_code == 409
    assert database.get_backtest(result_id) is not None


def test_optional_source_retirement_is_hash_checked_and_recoverable(client, cleanup_environment):
    import database
    roots = cleanup_environment
    source = roots["strategies"] / "RetireMe.py"
    source.write_text("from freqtrade.strategy import IStrategy\nclass RetireMe(IStrategy):\n    pass\n")
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    result_id = _insert_result(database, roots, "RetireMe", source_hash=source_hash)

    preview = client.post("/api/results/cleanup/preview", json={
        "result_ids": [result_id], "retire_sources": True,
    }).get_json()
    assert preview["source_retirement"][0]["eligible"] is True
    response = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"], "confirmation": preview["confirmation_phrase"],
    })
    assert response.status_code == 200
    manifest = response.get_json()
    assert manifest["status"] == "completed"
    assert not source.exists()
    retired = client.get("/api/results/retired-sources").get_json()["sources"]
    assert len(retired) == 1
    restore = client.post(f"/api/results/retired-sources/{retired[0]['id']}/restore")
    assert restore.status_code == 200
    assert source.exists()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_hash


def test_cleanup_refuses_artifact_outside_approved_roots(client, cleanup_environment, tmp_path):
    import database
    outside = tmp_path / "outside.json"
    outside.write_text("do not delete")
    result_id = database.insert_backtest_result({
        "strategy_name": "UnsafePath", "timeframe": "1h", "json_file_path": str(outside),
    }, reuse_existing=False)
    preview = client.post("/api/results/cleanup/preview", json={"result_ids": [result_id]}).get_json()
    impact = next(item for item in preview["artifacts"] if item["path"] == str(outside))
    assert impact["eligible"] is False
    assert impact["reason"] == "outside approved root"
    response = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"], "confirmation": preview["confirmation_phrase"],
    })
    assert response.status_code == 200
    assert outside.exists()


def test_partial_filesystem_cleanup_can_be_retried(client, cleanup_environment, monkeypatch):
    import database
    import results_manager
    result_id = _insert_result(database, cleanup_environment, "RetryFiles")
    preview = client.post("/api/results/cleanup/preview", json={"result_ids": [result_id]}).get_json()
    original = results_manager.remove_unreferenced_artifacts
    monkeypatch.setattr(
        results_manager, "remove_unreferenced_artifacts",
        lambda paths: {"removed": [], "errors": ["injected filesystem failure"]},
    )
    first = client.post("/api/results/cleanup", json={
        "operation_id": preview["operation_id"], "confirmation": preview["confirmation_phrase"],
    })
    assert first.get_json()["status"] == "partial"
    monkeypatch.setattr(results_manager, "remove_unreferenced_artifacts", original)
    retry = client.post(f"/api/results/cleanup/operations/{preview['operation_id']}/retry")
    assert retry.status_code == 200
    assert retry.get_json()["status"] == "completed"


def test_cleanup_lock_rejects_single_and_batch_queue_admission(cleanup_environment):
    import database
    result_id = _insert_result(database, cleanup_environment, "LockedStrategy")
    import result_cleanup
    preview = result_cleanup.create_preview(result_ids=[result_id])
    connection = database.get_db_connection()
    connection.execute(
        "INSERT INTO cleanup_strategy_locks(strategy_name, cleanup_operation_id) VALUES (?, ?)",
        ("LockedStrategy", preview["operation_id"]),
    )
    connection.commit(); connection.close()
    with pytest.raises(RuntimeError, match="cleanup is in progress"):
        database.create_job("blocked-job", "LockedStrategy")
    with pytest.raises(RuntimeError, match="cleanup is in progress"):
        database.create_batch("blocked-batch", ["LockedStrategy"])


def test_atomic_batch_abort_preserves_completed_results_and_scales(cleanup_environment):
    """Batch recovery must update unfinished items once without deleting results."""
    import database

    roots = cleanup_environment
    retained_result = _insert_result(database, roots, "AlreadyComplete", grade="A+")
    strategies = ["AlreadyComplete", *[f"Pending{index:04d}" for index in range(999)]]
    database.create_batch("large-stale-batch", strategies)
    connection = database.get_db_connection()
    try:
        completed_item = connection.execute(
            "SELECT id FROM backtest_batch_items WHERE batch_id=? AND strategy_name=?",
            ("large-stale-batch", "AlreadyComplete"),
        ).fetchone()[0]
        connection.execute(
            "UPDATE backtest_batch_items SET status='completed', result_ids=?, "
            "completed_at=CURRENT_TIMESTAMP WHERE id=?",
            (str(retained_result), completed_item),
        )
        connection.execute(
            "UPDATE backtest_batches SET status='started', started_at=datetime('now', '-2 days') "
            "WHERE id='large-stale-batch'"
        )
        connection.commit()
    finally:
        connection.close()

    started = monotonic()
    outcome = database.abort_batch_atomically(
        "large-stale-batch", reason="test stale reconciliation"
    )
    elapsed = monotonic() - started

    assert outcome == {
        "batch_id": "large-stale-batch",
        "status": "aborted",
        "unfinished_items_aborted": 999,
        "completed_items_preserved": 1,
        "failed_or_aborted_items": 999,
        "failed_items": 0,
        "aborted_items": 999,
    }
    assert elapsed < 1.0
    assert database.get_backtest(retained_result) is not None
    batch = database.get_batch("large-stale-batch")
    assert batch["completed_count"] == 1
    assert batch["failed_count"] == 0
    assert batch["aborted_count"] == 999
    items = database.get_batch_items("large-stale-batch")
    assert sum(item["status"] == "completed" for item in items) == 1
    assert sum(item["status"] == "aborted" for item in items) == 999
    assert next(item for item in items if item["status"] == "completed")["result_ids"] == str(retained_result)


def test_existing_batch_abort_endpoint_is_atomic(client, cleanup_environment, monkeypatch):
    """Ordinary Abort Batch must not loop through hundreds of item transactions."""
    import app as app_module
    import database

    database.create_batch("abort-without-hang", [f"Queued{index:04d}" for index in range(500)])
    monkeypatch.setattr(
        app_module.Job,
        "fetch",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("not in Redis")),
    )
    monkeypatch.setattr(app_module.redis_conn, "setex", lambda *args, **kwargs: True)

    started = monotonic()
    response = client.post("/api/backtest/batch/abort-without-hang/abort")
    elapsed = monotonic() - started

    assert response.status_code == 200
    assert response.get_json()["unfinished_items_aborted"] == 500
    assert elapsed < 1.0
    assert database.get_batch("abort-without-hang")["status"] == "aborted"
    assert {item["status"] for item in database.get_batch_items("abort-without-hang")} == {"aborted"}


def test_admin_stale_batch_scan_rechecks_rq_and_reconciles(client, cleanup_environment, monkeypatch):
    """Admin may reconcile only old missing-RQ or internally inconsistent batches."""
    import app as app_module
    import database

    database.create_batch("stale-missing", ["StaleOne", "StaleTwo"])
    database.create_batch("still-live", ["LiveOne"])
    database.create_batch("terminal-inconsistent", ["OddOne"])
    connection = database.get_db_connection()
    try:
        connection.execute(
            "UPDATE backtest_batches SET created_at=datetime('now', '-2 days') "
            "WHERE id IN ('stale-missing', 'still-live')"
        )
        connection.execute(
            "UPDATE backtest_batches SET status='aborted', completed_at=CURRENT_TIMESTAMP "
            "WHERE id='terminal-inconsistent'"
        )
        connection.execute(
            "UPDATE backtest_batch_items SET status='started' "
            "WHERE batch_id='terminal-inconsistent'"
        )
        connection.commit()
    finally:
        connection.close()

    monkeypatch.setattr(app_module.redis_conn, "ping", lambda: True)
    monkeypatch.setattr(
        app_module,
        "_rq_batch_job_status",
        lambda job_id: "queued" if job_id == "still-live" else "missing",
    )

    scan = client.get("/api/admin/stale-batches")
    assert scan.status_code == 200
    payload = scan.get_json()
    assert [batch["id"] for batch in payload["batches"]] == [
        "stale-missing", "terminal-inconsistent",
    ]
    assert payload["batches"][0]["unfinished_items"] == 2
    assert payload["batches"][1]["reason"] == "Terminal batch contains unfinished item statuses"

    reconcile = client.post("/api/admin/stale-batches/stale-missing/reconcile")
    assert reconcile.status_code == 200
    assert reconcile.get_json()["unfinished_items_aborted"] == 2
    assert database.get_batch("stale-missing")["status"] == "aborted"
    assert {item["status"] for item in database.get_batch_items("stale-missing")} == {"aborted"}

    live = client.post("/api/admin/stale-batches/still-live/reconcile")
    assert live.status_code == 409
    assert database.get_batch("still-live")["status"] == "queued"


def test_admin_stale_batch_scan_fails_closed_when_redis_is_unavailable(
    client, cleanup_environment, monkeypatch
):
    """Redis failure must never be interpreted as proof that a batch is stale."""
    import app as app_module
    import database

    database.create_batch("unknown-rq-state", ["UnknownOne"])
    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtest_batches SET created_at=datetime('now', '-2 days') "
        "WHERE id='unknown-rq-state'"
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        app_module.redis_conn, "ping", lambda: (_ for _ in ()).throw(ConnectionError("offline"))
    )

    response = client.get("/api/admin/stale-batches")

    assert response.status_code == 503
    assert response.get_json()["code"] == "stale_batch_scan_unavailable"
    assert database.get_batch("unknown-rq-state")["status"] == "queued"


def test_modified_active_source_is_retained_and_reported(client, cleanup_environment):
    import database
    roots = cleanup_environment
    source = roots["strategies"] / "Changed.py"
    source.write_text("from freqtrade.strategy import IStrategy\nclass Changed(IStrategy):\n    pass\n")
    old_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    result_id = _insert_result(database, roots, "Changed", source_hash=old_hash)
    source.write_text(source.read_text() + "# modified\n")
    preview = client.post("/api/results/cleanup/preview", json={
        "result_ids": [result_id], "retire_sources": True,
    }).get_json()
    assert preview["source_retirement"][0]["eligible"] is False
    assert "modified or ambiguous" in preview["source_retirement"][0]["reason"]


def test_results_api_stays_bounded_with_1500_rows(client, cleanup_environment):
    import database
    connection = database.get_db_connection()
    connection.executemany(
        "INSERT INTO backtests(strategy_name, timeframe, performance_score, score_grade, "
        "score_status, profit_total_pct, effective_market_type) VALUES (?, '1h', ?, ?, 'complete', ?, 'futures')",
        [(f"ScaleStrategy{index:04d}", float(index % 100), "D" if index % 2 else "B", float(index % 20) - 10)
         for index in range(1500)],
    )
    connection.commit(); connection.close()
    started = monotonic()
    response = client.get("/api/results?grade=D&per_page=100&sort=score&direction=desc")
    elapsed = monotonic() - started
    assert response.status_code == 200
    payload = response.get_json()
    print(
        f"scale_results=1500 matching={payload['total']} returned={len(payload['results'])} "
        f"api_seconds={elapsed:.6f} max_page_size=100"
    )
    assert payload["total"] == 750
    assert len(payload["results"]) == 100
    assert elapsed < 1.0

    connection = database.get_db_connection()
    plan = connection.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM backtests WHERE score_grade='D' ORDER BY run_date DESC LIMIT 100"
    ).fetchall()
    connection.close()
    assert any("idx_backtest_score_grade_date" in str(row[3]) for row in plan)


def test_partial_multitimeframe_job_is_retained_until_all_results_are_selected(client, cleanup_environment):
    import database
    roots = cleanup_environment
    first = _insert_result(database, roots, "MultiJob", timeframe="1h")
    second = _insert_result(database, roots, "MultiJob", timeframe="4h")
    database.create_job("multi-job", "MultiJob", "1h,4h")
    connection = database.get_db_connection()
    connection.execute("UPDATE backtests SET job_id='multi-job' WHERE id IN (?, ?)", (first, second))
    connection.execute("UPDATE backtest_jobs SET status='completed', result_id=? WHERE id='multi-job'", (first,))
    connection.commit(); connection.close()

    partial = client.post("/api/results/cleanup/preview", json={"result_ids": [first]}).get_json()
    assert [item["id"] for item in partial["partial_jobs_retained"]] == ["multi-job"]
    assert partial["terminal_jobs"] == []
    response = client.post("/api/results/cleanup", json={
        "operation_id": partial["operation_id"], "confirmation": partial["confirmation_phrase"],
    })
    assert response.status_code == 200
    assert database.get_job("multi-job") is not None

    final = client.post("/api/results/cleanup/preview", json={"result_ids": [second]}).get_json()
    assert [item["id"] for item in final["terminal_jobs"]] == ["multi-job"]


def test_confirmation_panel_is_visible_theme_aware_and_match_gated():
    root = Path(__file__).parents[1]
    script = (root / "static" / "manage-results.js").read_text(encoding="utf-8")
    styles = (root / "static" / "style.css").read_text(encoding="utf-8")
    assert "Final confirmation required" in script
    assert "Do not include quotation marks" in script
    assert "input.value === data.confirmation_phrase" in script
    assert "cleanup-confirmation-submit" in script
    assert ':root[data-theme="dark"] .cleanup-confirmation' in styles
    assert ".cleanup-confirmation input" in styles
    assert "min-height: 48px" in styles
