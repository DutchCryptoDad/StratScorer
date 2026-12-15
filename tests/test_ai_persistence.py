"""Regression tests for AI narrative persistence and cache provenance."""

from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

import pytest

import analysis_service
import database
from migrations.run_migrations import LATEST_SCHEMA_VERSION


def valid_analysis():
    return {
        "narrative": "# Strategy review\n\nThis is a complete backtest-only interpretation.",
        "response_format": "markdown",
        "strategy_name": "ProvenanceStrategy",
        "timeframe": "1h",
        "evidence_stage": "backtest_only",
        "model_used": "test-model",
        "provider": "local",
        "tokens_used": 10,
        "cost_usd": 0.0,
        "generated_at": "2026-08-17T12:00:00",
        "validation_schema_version": analysis_service.validation.VALIDATION_SCHEMA_VERSION,
        "validation_method_version": analysis_service.validation.VALIDATION_METHOD_VERSION,
        "evidence_packet": {
            "schema_version": "stratscorer.ai-evidence.v4-activity-context", "evidence_stage": "backtest_only",
            "packet_hash": "a" * 64,
            "facts": [
                {"id": "result.strategy_name", "value": "ProvenanceStrategy", "available": True},
                {"id": "result.total_trades", "value": 100, "available": True},
                {"id": "result.max_drawdown_pct", "value": 12, "available": True},
                {"id": "result.sharpe", "value": 1.2, "available": True},
                {"id": "score.performance", "value": 50, "available": True}
            ]
        },
    }


def test_cache_key_changes_for_result_evidence_cohort_and_model(tmp_path, monkeypatch):
    result_file = tmp_path / "result.json"
    result_file.write_text('{"version": 1}', encoding="utf-8")
    backtest = {
        "id": 7,
        "strategy_name": "ProvenanceStrategy",
        "timeframe": "1h",
        "profit_total_pct": 10.0,
        "json_file_path": str(result_file),
        "scoring_version": "v2.0",
        "scoring_data_hash": "score-a",
    }
    model = {"provider": "local", "model": "model-a", "base_url": "http://localhost"}
    baseline = analysis_service.CostOptimizer.create_cache_key(
        backtest, {"median": 1}, model
    )

    changed_result = {**backtest, "id": 8}
    assert analysis_service.CostOptimizer.create_cache_key(changed_result, {"median": 1}, model) != baseline
    assert analysis_service.CostOptimizer.create_cache_key(backtest, {"median": 2}, model) != baseline
    assert analysis_service.CostOptimizer.create_cache_key(
        backtest, {"median": 1}, {**model, "model": "model-b"}
    ) != baseline
    result_file.write_text('{"version": 2}', encoding="utf-8")
    assert analysis_service.CostOptimizer.create_cache_key(backtest, {"median": 1}, model) != baseline


def test_cache_round_trip_revalidates_output_and_rejects_tampering(test_db):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    key, provenance, _ = analysis_service.CostOptimizer.build_cache_context(row)
    analysis = valid_analysis()

    analysis_service.CostOptimizer.save_to_cache(key, analysis, "local", "test-model", provenance)
    cached = analysis_service.CostOptimizer.get_cached_analysis(key, provenance)
    assert cached["narrative"] == analysis["narrative"]
    assert cached["model_used"] == analysis["model_used"]
    assert cached["narrative_verification"]["schema_version"] == (
        "stratscorer.narrative-verification.v3-strategy-code"
    )

    connection = database.get_db_connection()
    connection.execute(
        "UPDATE analysis_cache SET result_json = ? WHERE cache_key = ?",
        ('{"overall_verdict":"<img src=x onerror=alert(1)>"}', key),
    )
    connection.commit()
    connection.close()
    assert analysis_service.CostOptimizer.get_cached_analysis(key, provenance) is None
    connection = database.get_db_connection()
    assert connection.execute(
        "SELECT COUNT(*) FROM analysis_cache WHERE cache_key = ?", (key,)
    ).fetchone()[0] == 0
    connection.close()


def test_requested_cached_analysis_is_persisted_with_narrative_and_provenance(test_db):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    key, provenance, _ = analysis_service.CostOptimizer.build_cache_context(row)
    analysis_service.CostOptimizer.save_to_cache(
        key, valid_analysis(), "local", "test-model", provenance
    )

    result = analysis_service.analyze_backtest_with_cache(row)
    stored = database.get_backtest_analysis(row["id"])

    assert result["narrative"] == valid_analysis()["narrative"]
    assert stored["overall_verdict"] == valid_analysis()["narrative"]
    assert stored["strategy_family"] is None
    assert stored["source_identity_hash"] == provenance["source_identity_hash"]


def test_forced_reanalysis_bypasses_stored_result_and_records_selected_model(
    test_db, monkeypatch
):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    database.save_backtest_analysis(row["id"], valid_analysis(), {
        "stale": "existing analysis must survive until replacement succeeds"
    })
    generated = valid_analysis()
    generated["model_used"] = "provider/selected-model:free"
    calls = []

    def fake_analyze(self, backtest, include_robustness=True, comparative_stats=None):
        calls.append((self.model, backtest["id"]))
        return deepcopy(generated)

    monkeypatch.setattr(analysis_service.BacktestAnalyzer, "analyze", fake_analyze)
    base = analysis_service.AIAnalysisConfig.get_model_config()
    selected = {**base, "model": "provider/selected-model:free", "fallback_models": []}
    result = analysis_service.analyze_backtest_with_cache(
        row, model_config=selected, force_refresh=True
    )
    stored = database.get_backtest_analysis(row["id"])
    provenance = __import__("json").loads(stored["provenance_json"])

    assert calls == [("provider/selected-model:free", row["id"])]
    assert result["model_used"] == "provider/selected-model:free"
    assert provenance["model"]["requested_model"] == "provider/selected-model:free"


def test_failed_forced_reanalysis_preserves_previous_stored_analysis(test_db, monkeypatch):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    previous = valid_analysis()
    database.save_backtest_analysis(row["id"], previous, {"version": "previous"})

    def fail_analysis(*_args, **_kwargs):
        raise RuntimeError("provider disconnected")

    monkeypatch.setattr(analysis_service.BacktestAnalyzer, "analyze", fail_analysis)
    with pytest.raises(RuntimeError, match="provider disconnected"):
        analysis_service.analyze_backtest_with_cache(row, force_refresh=True)
    stored = database.get_backtest_analysis(row["id"])
    assert __import__("json").loads(stored["analysis_json"])["model_used"] == previous["model_used"]
    assert __import__("json").loads(stored["provenance_json"]) == {"version": "previous"}


def test_cancelled_forced_reanalysis_preserves_previous_stored_analysis(test_db, monkeypatch):
    from ai_requests import AIRequestCancelled, AIRequestControl

    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    previous = valid_analysis()
    database.save_backtest_analysis(row["id"], previous, {"version": "before-cancel"})

    def cancel_analysis(*_args, **_kwargs):
        raise AIRequestCancelled("AI analysis cancelled by operator")

    monkeypatch.setattr(analysis_service.BacktestAnalyzer, "analyze", cancel_analysis)
    request = AIRequestControl("request_redo_cancelled_0001", row["id"], "analysis", 30)
    with pytest.raises(AIRequestCancelled):
        analysis_service.analyze_backtest_with_cache(
            row, force_refresh=True, request_control=request
        )
    stored = database.get_backtest_analysis(row["id"])
    assert __import__("json").loads(stored["analysis_json"])["model_used"] == previous["model_used"]
    assert __import__("json").loads(stored["provenance_json"]) == {"version": "before-cancel"}


def test_stored_analysis_endpoint_never_invokes_provider_and_rejects_stale_input(
    client, test_db
):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    _, provenance, _ = analysis_service.CostOptimizer.build_cache_context(row)
    database.save_backtest_analysis(row["id"], valid_analysis(), provenance)

    current = client.get(f"/api/analysis/backtest/{row['id']}/stored")
    assert current.status_code == 200
    assert current.get_json()["narrative"] == valid_analysis()["narrative"]
    assert current.get_json()["narrative_verification"]["schema_version"] == (
        "stratscorer.narrative-verification.v3-strategy-code"
    )

    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtests SET profit_total_pct = profit_total_pct + 1 WHERE id = ?",
        (row["id"],),
    )
    connection.commit()
    connection.close()
    stale = client.get(f"/api/analysis/backtest/{row['id']}/stored")
    assert stale.status_code == 404

    status = client.get(f"/api/analysis/backtest/{row['id']}/stored/status")
    assert status.status_code == 200
    metadata = status.get_json()
    assert metadata["available"] is True
    assert metadata["current"] is False
    assert metadata["status"] == "stale"
    assert "stored result fields" in metadata["stale_reasons"]

    fetched = client.get(
        f"/api/analysis/backtest/{row['id']}/stored?include_stale=true"
    )
    assert fetched.status_code == 200
    payload = fetched.get_json()
    assert payload["narrative"] == valid_analysis()["narrative"]
    assert payload["stored_analysis"]["status"] == "stale"
    assert payload["stored_analysis"]["current"] is False
    assert payload["stored_analysis"]["provider"] == valid_analysis()["provider"]


def test_stored_analysis_status_reports_none_without_generating_ai(client, test_db):
    response = client.get("/api/analysis/backtest/1/stored/status")
    assert response.status_code == 200
    assert response.get_json() == {
        "available": False, "current": False, "status": "none",
    }


def test_invalid_stale_fetch_flag_is_rejected(client, test_db):
    response = client.get("/api/analysis/backtest/1/stored?include_stale=perhaps")
    assert response.status_code == 400
    assert response.get_json()["error"] == "include_stale must be true or false"


def test_cache_rejects_provenance_mismatch(test_db):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    key, provenance, _ = analysis_service.CostOptimizer.build_cache_context(row)
    analysis_service.CostOptimizer.save_to_cache(
        key, valid_analysis(), "local", "test-model", provenance
    )
    changed = deepcopy(provenance)
    changed["prompt_version"] = "different"
    assert analysis_service.CostOptimizer.get_cached_analysis(key, changed) is None


def test_concurrent_identical_cache_writes_converge_to_one_valid_row(test_db):
    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests ORDER BY id LIMIT 1").fetchone())
    connection.close()
    key, provenance, _ = analysis_service.CostOptimizer.build_cache_context(row)

    def write_cache(_):
        analysis_service.CostOptimizer.save_to_cache(
            key, valid_analysis(), "local", "test-model", provenance
        )

    with ThreadPoolExecutor(max_workers=6) as executor:
        list(executor.map(write_cache, range(18)))

    connection = database.get_db_connection()
    rows = connection.execute(
        "SELECT COUNT(*), MIN(hit_count), MAX(hit_count) FROM analysis_cache WHERE cache_key = ?",
        (key,),
    ).fetchone()
    connection.close()
    assert tuple(rows) == (1, 0, 0)
    assert analysis_service.CostOptimizer.get_cached_analysis(key, provenance) is not None


def test_cache_connections_close_on_miss_and_error(monkeypatch):
    class ConnectionProbe:
        def __init__(self, fail=False):
            self.fail = fail
            self.closed = False

        def execute(self, *_args, **_kwargs):
            if self.fail:
                raise RuntimeError("injected database error")
            return self

        def fetchone(self):
            return None

        def close(self):
            self.closed = True

    miss = ConnectionProbe()
    monkeypatch.setattr(analysis_service, "get_db_connection", lambda: miss)
    assert analysis_service.CostOptimizer.get_cached_analysis("missing") is None
    assert miss.closed is True

    failure = ConnectionProbe(fail=True)
    monkeypatch.setattr(analysis_service, "get_db_connection", lambda: failure)
    assert analysis_service.CostOptimizer.get_cached_analysis("broken") is None
    assert failure.closed is True


def test_ai_readiness_endpoint_reports_current_schema(client, test_db):
    response = client.get("/api/analysis/readiness")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ready"] is True
    assert payload["schema_version"] == payload["required_schema_version"] == LATEST_SCHEMA_VERSION
