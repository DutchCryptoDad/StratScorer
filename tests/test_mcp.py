"""Integration checks using the isolated MCP interpreter and a temporary Flask API."""

import json
import os
from pathlib import Path
import subprocess
from threading import Thread
from unittest.mock import MagicMock

import pytest
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
PYTHON = Path(os.getenv("MCP_PYTHON", ROOT / ".venv-mcp/bin/python"))


@pytest.mark.skipif(not PYTHON.is_file(), reason="Install requirements-mcp.txt in .venv-mcp")
def test_mcp_stdio_tools(app, test_db, tmp_path, monkeypatch):
    """Exercise all read tools over STDIO against Flask with isolated test data."""
    import app as web
    import database
    from tests.test_btc_benchmark import _strategy, _write_btc

    for key in ("trade_data_jsons_dir", "strategies_dir", "data_dir"):
        monkeypatch.setattr(web.CONFIG, key, str(tmp_path))
    benchmark = tmp_path / "btc.feather"
    _write_btc(benchmark)
    monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", str(benchmark))
    monkeypatch.setattr(web, "collect_service_health", lambda *_: {
        "overall": "green", "services": [{"name": "Web", "status": "green"}],
    })
    queue = MagicMock()
    queue.name = "test"
    for registry in (queue.started_job_registry, queue.finished_job_registry, queue.failed_job_registry):
        registry.get_job_count.return_value = 0
    monkeypatch.setattr(web, "task_queue", queue)
    archive = tmp_path / "private-file.json"
    archive.write_text(json.dumps({"strategy": {"TestStrategy": _strategy()}}))
    db = database.get_db_connection()
    with db:
        db.execute("UPDATE backtests SET json_file_path = ?, personal_note = 'private-note' "
                   "WHERE id IN (1, 2)", (str(archive),))
    database.insert_trades(1, [{"pair": "BTC/USDT", "profit_ratio": .1, "open_date": "2024-01-01"}])
    db.close()
    http = make_server("127.0.0.1", 0, app)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    try:
        run = subprocess.run(
            [str(PYTHON), "tests/mcp_client_check.py", str(http.server_port)],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        assert run.returncode == 0, run.stderr
        assert "tool=get_result" in run.stderr
        assert "private-note" not in run.stderr
    finally:
        http.shutdown()
        thread.join()
        http.server_close()


@pytest.mark.skipif(not PYTHON.is_file(), reason="Install requirements-mcp.txt in .venv-mcp")
def test_mcp_remote(app, test_db, tmp_path, monkeypatch):
    """Verify TLS, OAuth and denial paths with a real MCP client."""
    import CONFIG
    import database

    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(tmp_path))
    db = database.get_db_connection()
    with db:
        for i in [1, 2]:
            source = tmp_path / f"demo{i}.py"
            source.write_text(f"period = {i}")
            db.execute("UPDATE backtests SET strategy_file_path=? WHERE id=?", (str(source), i))
    db.close()
    http = make_server("127.0.0.1", 0, app)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    env = dict(os.environ, STRATSCORER_DB_DIR=str(tmp_path), STRATSCORER_API_PORT=str(http.server_port))
    try:
        for transport in ("bad", "streamable-http"):
            failure = subprocess.run([str(PYTHON), "stratscorer_mcp.py"], cwd=ROOT, timeout=10,
                                     env=dict(env, MCP_TRANSPORT=transport, MCP_RESOURCE="http://bad"),
                                     capture_output=True)
            assert failure.returncode != 0
        subprocess.run([str(PYTHON), "tests/mcp_remote_check.py"], cwd=ROOT, env=env,
                       check=True, timeout=50)
    finally:
        http.shutdown()
        thread.join()
        http.server_close()


def test_analysis_guardrails(client, test_db, tmp_path, monkeypatch):
    """Simulate scores without modifying any stored state and confine source reads."""
    import CONFIG
    import database
    from scoring_service import calculate_score, config_with_indicator_weights

    root = tmp_path / "archive"
    root.mkdir()
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(root))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(root))
    archive = root / "example.json"
    archive.write_text(json.dumps({"strategy": {"TestStrategy": {"trades": []}}}))
    outside = tmp_path / "outside.py"
    outside.write_text("external")
    (root / "outside.py").symlink_to(outside)
    db = database.get_db_connection()
    with db:
        db.execute("UPDATE backtests SET json_file_path=?, strategy_file_path=? WHERE id=1",
                   (str(archive), str(outside)))
    row = dict(db.execute("SELECT * FROM backtests WHERE id=1").fetchone())
    history = database.get_backtest_score_history(1)
    profile = database.get_active_scoring_config()
    weights = client.get("/api/admin/scoring-weights").get_json()["weights"]
    names = sorted(weights, key=weights.get)
    weights[names[-1]] -= 1
    weights[names[0]] += 1
    expected = calculate_score({**row, "trades": []}, version="v2.1",
                               config=config_with_indicator_weights(weights))
    url = "/api/mcp/simulate/1"
    assert client.post(url, json=weights).get_json()["simulated_score"] == expected["total_score"]
    assert client.post(url + "99", json=weights).status_code == 404
    weights[names[0]] += 2
    assert client.post(url, json=weights).status_code == 400
    assert database.get_active_scoring_config() == profile
    assert database.get_backtest_score_history(1) == history
    assert dict(db.execute("SELECT * FROM backtests WHERE id=1").fetchone()) == row
    db.close()
    assert client.get("/api/mcp/source/1").status_code == 404
    assert client.get("/api/mcp/source/2").status_code == 404
    assert client.get("/api/mcp/source/1", environ_base={"REMOTE_ADDR": "192.0.2.1"}).status_code == 403
    assert client.get("/api/mcp/correlation/1/1").status_code == 400
    assert client.get("/api/mcp/correlation/1/2").status_code == 404


def test_correlation_coverage():
    """Limit returns to overlap and refuse undefined correlations."""
    from datetime import date
    from comparison_charts import EquityHistory
    from mcp_analysis import correlation

    days = [date(2025, 1, day) for day in range(1, 8)]
    left = EquityHistory(days[0], days[6], 100, {days[3]: 115})
    right = EquityHistory(days[1], days[5], 100, {days[3]: 115})
    result = correlation(left, right)
    assert result["partial"] and result["days"] == 5 and result["pearson"] == pytest.approx(1)
    for other in (None, EquityHistory(days[5], days[6], 100, {}),
                  EquityHistory(days[1], days[5], 100, {})):
        with pytest.raises(ValueError):
            correlation(left, other)


@pytest.mark.skipif(not PYTHON.is_file(), reason="Install requirements-mcp.txt in .venv-mcp")
def test_mcp_lan(app, test_db, tmp_path):
    """Connect from a synthetic workstation and test the LAN transport controls."""
    http = make_server("127.0.0.1", 0, app)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    env = dict(os.environ, STRATSCORER_DB_DIR=str(tmp_path), STRATSCORER_API_PORT=str(http.server_port))
    try:
        subprocess.run([str(PYTHON), "tests/mcp_lan_check.py"], cwd=ROOT, env=env,
                       check=True, timeout=30)
        env.update(MCP_READ_API_PORT=str(http.server_port), STRATSCORER_API_PORT="1")
        subprocess.run([str(PYTHON), "tests/mcp_readonly_check.py"], cwd=ROOT, env=env,
                       check=True, timeout=30)
    finally:
        http.shutdown()
        thread.join()
        http.server_close()


@pytest.mark.skipif(not PYTHON.is_file(), reason="Install requirements-mcp.txt in .venv-mcp")
def test_shared_web_mcp(app, test_db, tmp_path, monkeypatch):
    """Serve the web UI, original API and read-only SDK on a single HTTP port."""
    import requests
    from flask import Flask
    import mcp_control as control
    from mcp_web import shared_endpoint

    monkeypatch.setenv("STRATSCORER_DB_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_WEB", "1")
    monkeypatch.delenv("MCP_READ_API_PORT", raising=False)
    import app as web
    monkeypatch.setattr(web, "collect_service_health", lambda *_: {"overall": "green", "services": []})
    frontend = Flask(__name__)

    @frontend.route("/<path:path>")
    def original(path):
        with app.test_client() as client:
            from flask import request
            return client.get("/" + path, query_string=request.query_string.decode())

    http = make_server("127.0.0.1", 0, frontend, threaded=True)
    base = f"http://127.0.0.1:{http.server_port}"
    url = base + "/mcp"
    with shared_endpoint(frontend, http.server_port), requests.Session() as session:
        session.trust_env = False
        session.headers.update({"Accept": "application/json, text/event-stream",
                                "X-MCP-Peer": "spoofed"})

        def rpc(method, params, number=1):
            payload = {"jsonrpc": "2.0", "method": method, "params": params}
            if number:
                payload["id"] = number
            reply = session.post(url, json=payload, timeout=10)
            assert reply.status_code == (200 if number else 202), reply.text
            if number:
                return reply.json()["result"]

        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            assert session.get(base + "/healthz").ok
            assert session.get(url).status_code == 405
            assert session.post(url, headers={"Host": "invalid.local"}).status_code == 421
            wrong_port = 5500 if not base.endswith(":5500") else 5501
            assert session.post(url, headers={"Host": f"127.0.0.1:{wrong_port}"}).status_code == 421
            assert session.post(url, headers={"Origin": "http://evil.invalid"}).status_code == 403
            assert session.post(url, data=b"x" * 524289).status_code == 413
            rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "fixture", "version": "1"}})
            rpc("notifications/initialized", {}, None)
            names = {t["name"] for t in rpc("tools/list", {})["tools"]}
            assert len(names) == 20 and not names.intersection(control.ACTIONS)
            result = rpc("tools/call", {"name": "search_results", "arguments": {}})
            assert result["structuredContent"]["total"] == 3
            def search(**kwargs):
                return rpc("tools/call", {"name": "search_results", "arguments": kwargs})

            assert [search(page=n, limit=1, sort="id", direction="asc")[
                "structuredContent"]["results"][0]["id"] for n in (1, 2, 3)] == [1, 2, 3]
            def call(tool, **params):
                return rpc("tools/call", {"name": tool, "arguments": params})

            for key, value in (("sort", "invalidmarker"), ("direction", "bad"), ("limit", 10001), ("page", 0)):
                reply = search(**{key: value})
                assert reply["isError"] and "invalidmarker" not in str(reply)
                error = reply["structuredContent"]
                assert error["error_code"] == "invalid_argument" and error["parameter"] == key
                if key == "direction":
                    assert error["allowed_values"] == ["asc", "desc"]
            missing = call("get_result", result_id=99999999)
            assert missing["isError"] and missing["structuredContent"]["error_code"] == "result_not_found"
            archive = call("get_equity_curve", result_id=1)
            assert archive["isError"] and archive["structuredContent"]["error_code"] == "data_unavailable"
            assert "/test/" not in str(archive)
            empty = search(q="validmarker")["structuredContent"]
            assert empty["availability"] == "empty" and empty["rate_limit"]["remaining"] == 53
            assert call("list_campaigns")["structuredContent"]["availability"] == "empty"
            _verify_ties(base, session, call)
            import database
            from tests.test_btc_benchmark import _strategy, _write_btc
            btc = tmp_path / "short.feather"
            _write_btc(btc)
            monkeypatch.setattr(web, "BTC_BENCHMARK_FILE", str(btc))
            monkeypatch.setattr(web.CONFIG, "trade_data_jsons_dir", str(tmp_path))
            archive_path = tmp_path / "short.json"
            strategy = _strategy()
            strategy.update(timeframe="1h", total_trades=2, final_balance=1050)
            strategy["backtest_start"] = "2023-01-01"
            strategy["backtest_end"] = "2023-08-01"
            for trade in strategy["trades"]:
                for key in ("open_date", "close_date"):
                    trade[key] = trade[key].replace("2024", "2023")
            archive_path.write_text(json.dumps({"strategy": {"TestStrategy": strategy}}))
            db = database.get_db_connection()
            with db:
                db.execute("UPDATE backtests SET json_file_path=?, profit_total=0.00998859986, "
                           "profit_total_pct=1.0 WHERE id=1", (str(archive_path),))
            db.close()
            exact = call("get_result", result_id=1)["structuredContent"]
            assert exact["score_preview"]["risk_basis"] == "daily_only"
            assert exact["score_preview"]["warnings"]
            assert exact["profit_total"] == 0.00998859986
            assert exact["profit_total_pct"] == 1.0
            unavailable = call("get_btc_benchmark", result_id=1)
            assert unavailable["isError"] and unavailable["structuredContent"]["error_code"] == "analysis_unavailable"
            assert call("get_validation", result_id=1)["structuredContent"]["availability"] == "unavailable"
            monkeypatch.setattr(web.CONFIG, "db_dir", str(tmp_path / "empty"))
            database.init_db()
            for tool in ("search_results", "get_rankings"):
                assert call(tool)["structuredContent"]["availability"] == "empty"
            version = session.get(base + "/healthz").json()["version"]
            health = call("get_system_health")["structuredContent"]
            assert health["app_version"] == version
            monkeypatch.setitem(app.view_functions, "api_service_health", lambda: {"services": []})
            assert call("get_system_health")["structuredContent"]["app_version"] == "unknown"
            assert session.get(base + "/league").text.count(version) >= 2
            with control.store() as db:
                events = str([tuple(row) for row in db.execute("SELECT * FROM audit")])
                assert "rejected" in events and "validmarker" not in events
            assert rpc("tools/call", {"name": "start_backtest", "arguments": {}})["isError"]
            with control.store() as db:
                assert db.execute("SELECT 1 FROM audit WHERE client='ip:127.0.0.1'").fetchone()
                control.configure(db, enabled=False)
            assert session.post(url, json={}).status_code == 403
        finally:
            http.shutdown()
            thread.join()
            http.server_close()


@pytest.mark.parametrize("status,body", [(200, b""), (200, b'{"jsonrpc":"2.0","id":1,"error":{}}'),
                                         (403, b""), (503, b"")])
def test_probe_rejects_bad_response(status, body):
    """Treat malformed replies and unexpected denials as failed health checks."""
    from types import SimpleNamespace
    from clients.lan.check_mcp import validate
    with pytest.raises((SystemExit, ValueError)):
        validate(SimpleNamespace(status=status, read=lambda: body), 1, "initialize")


def _verify_ties(base, session, call):
    """Compare every one-item MCP page with the corresponding UI source."""
    import database

    campaign = database.create_campaign("Fixture")
    database.create_job("fixture-run", "TestStrategy")
    db = database.get_db_connection()
    try:
        with db:
            db.execute("UPDATE backtests SET performance_score=10, run_date='2026-01-01', "
                       "score_grade='F', score_status='complete', strategy_source_hash=NULL")
            db.execute("UPDATE backtests SET job_id='fixture-run', campaign_id=? WHERE id IN (1,2)", (campaign,))
            db.execute("UPDATE backtests SET score_status='rejected', score_grade='F*' WHERE id=2")
        before = list(db.iterdump())
        assert database.result_link_counts() == {
            "results": 3, "distinct_job_ids": 1, "unlinked_results": 1, "campaign_results": 2}
        data = call("list_campaigns")["structuredContent"]
        assert data["availability"] == "available" and data["items"][0]["backtest_count"] == 2

        def verify(view, route, expected):
            rows = session.get(base + "/api/" + route).json()
            assert [r["id"] for r in rows] == expected
            for index, row in enumerate(rows, 1):
                page = call("get_rankings", view=view, page=index, limit=1)["structuredContent"]
                assert page["total"] == len(rows)
                assert page["rankings"][0]["id"] == row["id"]
                assert page["rankings"][0]["rank"] == index

        verify("league", "league", [3, 1])
        verify("median", "ranked-strategies", [3, 2, 1])
        for page, expected in enumerate([3, 2, 1], 1):
            values = dict(page=page, sort="score", direction="asc")
            api = session.get(base + "/api/results", params=dict(values, per_page=1)).json()
            mcp = call("search_results", **values, limit=1)["structuredContent"]
            assert mcp["results"][0]["id"] == api["results"][0]["id"] == expected
        assert list(db.iterdump()) == before
        with db:
            db.execute("UPDATE backtests SET timeframe='1h' WHERE id=2")
        verify("median", "ranked-strategies", [3, 2])
        assert call("get_rankings", view="median")["structuredContent"]["rankings"][1]["trial_count"] == 2
    finally:
        db.close()
