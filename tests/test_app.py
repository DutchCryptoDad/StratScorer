"""Integration tests for Flask web application."""
import sys
from pathlib import Path
from io import BytesIO
from unittest.mock import MagicMock, Mock
import json
from datetime import datetime, timedelta
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

def test_home_page(client):
    """Test that the home page loads."""
    response = client.get('/')
    assert response.status_code == 200
    assert b'StratScorer2026' in response.data
    assert b'v20261215i' in response.data
    assert b'id="serviceHealth"' in response.data
    assert response.data.index(b'id="serviceHealth"') < response.data.index(b'class="header-actions"')
    assert b'not a claim of future or live profitability' in response.data


def test_favicon_assets(client):
    """Serve the versioned SVG and ICO linked by the shared template."""
    page = client.get("/").data
    for extension in ("svg", "ico"):
        url = f"/static/favicon.{extension}?v=v20261215i"
        assert f'href="{url}"'.encode() in page
        with client.get(url) as response:
            assert response.status_code == 200
            assert response.mimetype.startswith("image/")
            asset = Path(__file__).parents[1] / "static" / f"favicon.{extension}"
            assert response.data == asset.read_bytes()


def test_healthz_exposes_release_version(client):
    response = client.get('/healthz')
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "version": "v20261215i"}


@pytest.mark.parametrize(
    ("command", "config_name"),
    [("list-spot-data", "spot_cfg"), ("list-futures-data", "futures_cfg")],
)
def test_list_candles_uses_configured_freqtrade_user_directory(
    client, monkeypatch, tmp_path, command, config_name
):
    """Send the selected market config and explicit user directory to Freqtrade."""
    import subprocess
    import threading

    import app as app_module

    monkeypatch.setattr(app_module.CONFIG, "user_data_dir", str(tmp_path))
    monkeypatch.setattr(app_module, "redis_conn", MagicMock())
    from maintenance_commands import run_command as run_maintenance
    monkeypatch.setattr(app_module.maintenance, "start",
                        lambda *args: run_maintenance(*args, threading.Event()) is None)
    real_popen = subprocess.Popen
    popen = Mock(side_effect=lambda *a, **kw: real_popen(["/bin/true"], **kw))
    monkeypatch.setattr(subprocess, "Popen", popen)

    response = client.post("/api/freqtrade/command", json={"command": command})

    assert response.status_code == 200
    assert response.get_json()["success"]
    args = popen.call_args.args[0]
    assert args[1] == "list-data"
    assert args[args.index("-c") + 1] == getattr(app_module.CONFIG, config_name)
    assert args[args.index("--userdir") + 1] == str(tmp_path)
    assert args[args.index("--datadir") + 1] == (
        f"{app_module.CONFIG.data_dir}/{app_module.CONFIG.crypto_exch}"
    )


def test_list_strategies_isolates_relative_log_files(client, monkeypatch, tmp_path):
    """Run strategy imports in a temporary directory and retain config discovery."""
    import subprocess
    import threading

    import app as app_module

    checkout_config = tmp_path / "config.json"
    checkout_config.touch()
    monkeypatch.setattr(app_module.CONFIG, "ft_dir", str(tmp_path))
    monkeypatch.setattr(app_module.CONFIG, "user_data_dir", str(tmp_path / "user_data"))
    redis = MagicMock()
    monkeypatch.setattr(app_module, "redis_conn", redis)
    from maintenance_commands import run_command as run_maintenance
    monkeypatch.setattr(app_module.maintenance, "start",
                        lambda *args: run_maintenance(*args, threading.Event()) is None)
    working_dirs = []

    real_popen = subprocess.Popen

    def run_command(args, *, cwd, **kwargs):
        assert args[1] == "list-strategies"
        assert args[args.index("--config") + 1] == str(checkout_config)
        working_dir = Path(cwd)
        assert working_dir.is_dir()
        assert working_dir != tmp_path
        (working_dir / "strategy.log").write_text("import")
        working_dirs.append(working_dir)
        return real_popen(["/bin/true"], cwd=cwd, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", run_command)

    response = client.post("/api/freqtrade/command", json={"command": "list-strategies"})

    assert response.status_code == 200
    assert response.get_json()["success"]
    redis.pipeline.return_value.__enter__.return_value.rpush.assert_any_call(
        f"freqtrade_output:{response.get_json()['job_id']}", "Command completed successfully.", "__EXIT_CODE__:0"
    )
    assert len(working_dirs) == 1
    assert not working_dirs[0].exists()
    assert not (tmp_path / "strategy.log").exists()


def test_service_health_endpoint_returns_component_reasons(client, monkeypatch):
    import app as app_module

    payload = {
        "overall": "orange",
        "checked_at": "2026-09-27T14:00:00+00:00",
        "services": [{
            "name": "Worker",
            "status": "orange",
            "reason": "Worker queue is under pressure.",
        }],
    }
    monkeypatch.setattr(app_module, "collect_service_health", lambda *_args: payload)

    response = client.get('/api/service-health')

    assert response.status_code == 200
    assert response.get_json() == {**payload, "app_version": app_module.APP_VERSION}
    assert response.headers["Cache-Control"] == "no-store"


def test_batch_admission_rejects_ambiguous_inventory_before_queue(client, monkeypatch):
    import app as app_module

    monkeypatch.setattr(app_module, "get_strategy_inventory", lambda: [{
        "name": "Duplicate",
        "class_name": "Duplicate",
        "coverage_name": "Duplicate",
        "filename": "One.py",
        "path": "One.py",
        "selectable": False,
        "availability_status": "ambiguous_class",
        "availability_reason": "Cannot backtest: duplicate class",
        "conflicting_files": ["One.py", "Two.py"],
    }])
    monkeypatch.setattr(
        app_module.task_queue, "enqueue",
        lambda *_args, **_kwargs: pytest.fail("ambiguous strategy must not queue"),
    )

    response = client.post(
        '/api/backtest/start-batch',
        json={"strategies": ["Duplicate"], "timeframes": ["1h"], "mode": "add"},
    )

    assert response.status_code == 409
    assert response.get_json()["rejected"][0]["code"] == "ambiguous_class"


def test_rewritten_documentation_set_is_available_and_ordered(client):
    listing = client.get('/api/docs/list')
    assert listing.status_code == 200
    documents = listing.get_json()
    filenames = [item['filename'] for item in documents]
    assert filenames[0] == 'START_HERE.md'
    assert set(filenames) == {
        'START_HERE.md',
        *{f'{number:02d}_{name}.md' for number, name in (
            (1, 'INSTALLATION'),
            (2, 'UPDATING'),
            (3, 'ARCHITECTURE'),
            (4, 'CONFIGURATION'),
            (5, 'USING_STRATSCORER'),
            (6, 'RESULTS_AND_INDICATORS'),
            (7, 'CHARTS_AND_ROBUSTNESS'),
            (8, 'SCORING_V2'),
            (9, 'AI_ANALYSIS'),
            (10, 'STRATEGY_ANALYSIS'),
            (11, 'ADMINISTRATION'),
            (12, 'BACKUP_AND_RESTORE'),
            (13, 'OPERATIONS_AND_TROUBLESHOOTING'),
            (14, 'RESEARCH_EVIDENCE_AND_RANKINGS'),
            (15, 'TRADING_ACTIVITY'),
            (16, 'OPENROUTER_SETUP_AND_TESTING'),
            (17, 'AI_QUALITY_EVALUATION'),
            (18, 'REGIME_STRESS_AND_BTC_COMPARISON'),
            (19, 'MCP_SERVER'),
        )},
    }
    assert next(item for item in documents if item['filename'] == '08_SCORING_V2.md')['title'] == 'Scoring v2'

    for document in documents:
        rendered_document = client.get(f"/api/docs/content/{document['filename']}")
        assert rendered_document.status_code == 200
        assert document['title'] in rendered_document.get_json()['html']

    content = client.get('/api/docs/content/08_SCORING_V2.md')
    assert content.status_code == 200
    rendered = content.get_json()['html']
    assert 'Scoring v2' in rendered
    assert '0.08 R/trade' in rendered
    assert 'Recommended workflow' in rendered
    assert 'does <strong>not</strong> prove' in rendered

    openrouter = client.get('/api/docs/content/16_OPENROUTER_SETUP_AND_TESTING.md')
    assert openrouter.status_code == 200
    openrouter_html = openrouter.get_json()['html']
    assert 'OPENROUTER_API_KEY' in openrouter_html
    assert 'Explicit acknowledgement required' in openrouter_html
    assert 'migrations.run_migrations --check' in openrouter_html
    assert 'Refresh Model Capabilities' in openrouter_html

    using_html = client.get('/api/docs/content/05_USING_STRATSCORER.md').get_json()['html']
    assert 'three independently loaded sections' in using_html
    assert '<strong>Spot pairs</strong>' in using_html
    assert '<strong>Futures pairs</strong>' in using_html
    assert '<strong>All Results → Browse &amp; Manage</strong>' in using_html
    assert '<strong>Confirmation phrase</strong>' in using_html

    admin_html = client.get('/api/docs/content/11_ADMINISTRATION.md').get_json()['html']
    assert 'Result Cleanup Maintenance' in admin_html
    assert 'Run Backtest → Activity' in admin_html
    assert '<strong>Scan for stale batches</strong>' in admin_html
    assert 'one atomic database update' in admin_html

    strategy_analysis_html = client.get(
        '/api/docs/content/10_STRATEGY_ANALYSIS.md'
    ).get_json()['html']
    assert '<strong>Search by strategy or filename</strong>' in strategy_analysis_html
    assert 'does not load the complete strategy directory' in strategy_analysis_html

    operations_html = client.get(
        '/api/docs/content/13_OPERATIONS_AND_TROUBLESHOOTING.md'
    ).get_json()['html']
    assert '<strong>Delete previewed results</strong> remains disabled' in operations_html
    assert '<strong>Scan for stale batches</strong>' in operations_html


def test_admin_exposes_guarded_stale_batch_recovery_controls(client):
    """Stale batch recovery must require an explicit scan and reconciliation."""
    response = client.get('/admin')

    assert response.status_code == 200
    assert b'id="scanStaleBatches"' in response.data
    assert b'Scan for stale batches' in response.data
    assert b'Completed results will be preserved.' in response.data
    assert b'/api/admin/stale-batches' in response.data


def test_league_explains_best_timeframe_and_hides_repeat_median(client):
    response = client.get('/league')
    assert response.status_code == 200
    assert b'The highest Overall score selects' in response.data
    assert b'Repeat Median' not in response.data
    assert b'Score Expectancy' in response.data
    assert b'R/trade' in response.data
    assert b'legacy account units' in response.data


def test_backtest_form_has_no_research_administration_fields(client):
    response = client.get('/run')
    assert response.status_code == 200
    assert b'Research Evidence' not in response.data
    assert b'experimentFamily' not in response.data
    assert b'evaluationRole' not in response.data
    assert b'trialId' not in response.data


def test_strategy_analysis_uses_bounded_search_instead_of_full_dropdown(client):
    """Strategy Analysis must not load the complete strategy directory on page load."""
    response = client.get('/strategy-analysis')

    assert response.status_code == 200
    assert b'id="strategyAnalysisSearch"' in response.data
    assert b'role="combobox"' in response.data
    assert b'id="strategyAnalysisSuggestions"' in response.data
    assert b'/api/strategies?q=${encodeURIComponent(query)}&limit=20' in response.data
    assert b'/api/strategies/info' in response.data
    assert b'/api/strategies/list' not in response.data
    assert b'id="strategySelect"' not in response.data


def test_backtest_form_shows_pair_context_without_duplicate_admin_link(
    client, monkeypatch, tmp_path
):
    """Show both possible pair lists while keeping Admin in global navigation only."""
    import CONFIG

    spot_config = tmp_path / 'spot.json'
    futures_config = tmp_path / 'futures.json'
    spot_config.write_text(json.dumps({
        'exchange': {'pair_whitelist': ['BTC/USDT', 'ETH/USDT']},
    }))
    futures_config.write_text(json.dumps({
        'exchange': {'pair_whitelist': ['BTC/USDT:USDT']},
    }))
    monkeypatch.setattr(CONFIG, 'spot_cfg', str(spot_config))
    monkeypatch.setattr(CONFIG, 'futures_cfg', str(futures_config))

    response = client.get('/run')

    assert response.status_code == 200
    assert response.data.count(b'href="/admin"') == 1
    assert b'>Configuration</a>' not in response.data
    assert b'Spot pairs' in response.data
    assert b'2 configured pairs' in response.data
    assert b'BTC/USDT' in response.data
    assert b'ETH/USDT' in response.data
    assert b'Futures pairs' in response.data
    assert b'1 configured pair' in response.data
    assert b'BTC/USDT:USDT' in response.data


def test_backtest_form_handles_unavailable_pair_config(client, monkeypatch, tmp_path):
    """A missing pair config must not prevent the backtest form from loading."""
    import CONFIG

    monkeypatch.setattr(CONFIG, 'spot_cfg', str(tmp_path / 'missing-spot.json'))
    monkeypatch.setattr(CONFIG, 'futures_cfg', str(tmp_path / 'missing-futures.json'))

    response = client.get('/run')

    assert response.status_code == 200
    assert response.data.count(b'Pair list unavailable') == 2


def test_backtests_workspace_routes_load_only_their_view_script(client):
    routes = {
        '/run': b'backtest-batch.js',
        '/run/batch': b'backtest-batch.js',
        '/run/activity': b'backtest-activity.js',
        '/run/coverage': b'strategy-coverage.js',
    }
    for route, expected_script in routes.items():
        response = client.get(route)
        assert response.status_code == 200
        assert expected_script in response.data
        for other_script in set(routes.values()) - {expected_script}:
            assert other_script not in response.data

    new_page = client.get('/run').data
    assert b'/api/strategies/coverage' not in new_page
    assert b'/api/backtest/jobs' not in new_page
    assert b'/api/config/overview' not in new_page
    assert b'cdn.jsdelivr.net/npm/chart.js' not in new_page

    preselected = client.get('/run?strategy=Arcane').data
    assert b'"preselectedStrategy": "Arcane"' in preselected
    assert b'"jobId": "job-stable-url"' in client.get('/run/activity/job-stable-url').data
    assert b'"batchId": "batch-stable-url"' in client.get('/run/batch/batch-stable-url').data


def test_single_and_batch_share_backtest_selector(client, test_db, monkeypatch):
    """Both entry points show the same upload, inventory, and submission controls."""
    import app as app_module

    monkeypatch.setattr(app_module, 'get_strategy_inventory', lambda: [
        {'coverage_name': 'NewStrategy', 'filename': 'forgotten_upload.py'},
    ])

    for path in ('/run', '/run/batch'):
        response = client.get(path)
        assert response.status_code == 200
        assert response.data.count(b'aria-current="page">Run Backtest') == 1
        assert b'id="batchStrategyFiles"' in response.data
        assert b'id="batchStrategiesTable"' in response.data
        assert b'value="overwrite"' in response.data
        assert b'value="skip_existing"' in response.data

    for query in ('', '&q=NewStrategy', '&q=forgotten_upload.py'):
        response = client.get(f'/api/strategies/coverage?status=not_tested{query}')
        assert response.status_code == 200
        assert [row['name'] for row in response.json['strategies']] == ['NewStrategy']
    assert client.get('/api/strategies/coverage?status=invalid').status_code == 400
    assert b'id="batchStrategiesTable"' not in client.get('/run/batch/example').data


def test_job_status_exposes_live_timeframes_and_supports_old_jobs(client, test_db, monkeypatch):
    """Report unstarted, active, stopped, and historical jobs with ordered timeframes."""
    from types import SimpleNamespace
    import app as app_module
    import database

    metadata = {"strategy_source_hash": "source", "config_hash": "config"}
    database.create_job("with-progress", "TestStrategy", "1d,4h,1h", strategy_metadata=metadata)
    database.create_job("previous-run", "TestStrategy", "1d,4h,1h", strategy_metadata=metadata)
    result = database.find_backtests("TestStrategy", ["1h"])[0]
    with database.get_db_connection() as conn:
        conn.execute("""
            UPDATE backtest_jobs SET status = 'completed', result_id = ?,
                started_at = '2026-12-01 10:00:00', completed_at = '2026-12-01 10:01:00'
            WHERE id = 'previous-run'
        """, (result["id"],))
    monkeypatch.setattr(app_module.CONFIG, "bt_tr", result["timerange"])
    database.create_job("legacy-job", "TestStrategy", "1h")
    database.update_job_status("legacy-job", "completed")
    live_job = SimpleNamespace(
        get_status=lambda: "started",
        is_finished=False,
        is_failed=False,
        meta={},
    )

    def fetch_job(job_id, **kwargs):
        if job_id == "legacy-job":
            raise LookupError("RQ metadata expired")
        return live_job

    monkeypatch.setattr(app_module.Job, "fetch", fetch_job)

    url = "/api/backtest/status/with-progress"
    queued = client.get(url)
    assert queued.status_code == 200
    assert queued.json["progress"]["planned_timeframes"] == ["1d", "4h", "1h"]
    assert queued.json["progress"]["current_timeframe"] is None

    database.update_job_status("with-progress", "started")
    starting = client.get(url)
    assert starting.json["progress"]["historical_duration_seconds"] == 60

    live_job.meta["backtest_progress"] = {
        "planned_timeframes": ["1d", "4h", "1h"],
        "completed_timeframes": ["1d"],
        "timeframe": "4h",
        "started_epoch": 123.0,
        "durations_seconds": {"1d": 12.5},
    }
    response = client.get(url)
    assert response.status_code == 200
    assert response.json["progress"] == {
        "planned_timeframes": ["1d", "4h", "1h"],
        "completed_timeframes": ["1d"],
        "current_timeframe": "4h",
        "current_started_epoch": 123.0,
        "durations_seconds": {"1d": 12.5},
        "historical_duration_seconds": None,
    }

    database.update_job_status("with-progress", "failed", error_message="example")
    failed = client.get(url)
    assert failed.json["status"] == "failed"
    assert failed.json["progress"]["current_timeframe"] == "4h"

    legacy = client.get("/api/backtest/status/legacy-job")
    assert legacy.status_code == 200
    assert legacy.json["progress"]["completed_timeframes"] == ["1h"]
    assert client.get("/api/backtest/status/missing").status_code == 404


def test_api_strategies_search_is_bounded(client, monkeypatch, tmp_path):
    import app as app_module

    monkeypatch.setattr(app_module.CONFIG, "strategies_dir", str(tmp_path))

    monkeypatch.setattr(
        app_module,
        'get_strategy_inventory',
        lambda: [
            {'name': f'Alpha{index}', 'filename': f'Alpha{index}.py', 'path': f'Alpha{index}.py'}
            for index in range(30)
        ] + [{'name': 'Beta', 'filename': 'Beta.py', 'path': 'Beta.py'}],
    )
    response = client.get('/api/strategies?q=alpha&limit=5')
    assert response.status_code == 200
    assert len(response.get_json()) == 5
    assert all(row['name'].startswith('Alpha') for row in response.get_json())


def test_api_strategy_coverage_is_server_paginated(client, test_db, monkeypatch):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        'get_strategy_inventory',
        lambda: [
            {'coverage_name': 'TestStrategy', 'filename': 'TestStrategy.py'},
            {'coverage_name': 'AnotherStrategy', 'filename': 'AnotherStrategy.py'},
            {'coverage_name': 'NeverRun', 'filename': 'NeverRun.py'},
        ],
    )
    response = client.get('/api/strategies/coverage?status=all&page=1&per_page=1')
    assert response.status_code == 200
    payload = response.get_json()
    assert len(payload['strategies']) == 1
    assert payload['pagination'] == {'page': 1, 'per_page': 1, 'total': 3, 'total_pages': 3}
    assert payload['coverage_summary']['tested'] == 2
    assert payload['coverage_summary']['not_tested'] == 1

    selection = client.get('/api/strategies/coverage/names?status=not_tested')
    assert selection.status_code == 200
    assert selection.get_json() == {'status': 'not_tested', 'names': ['NeverRun'], 'total': 1}


def test_api_strategy_coverage_counts_failed_batch_items(client, test_db, monkeypatch):
    import app as app_module
    import database

    database.create_batch('coverage-batch', ['NeedsAttention'])
    item = database.get_pending_batch_items('coverage-batch')[0]
    database.update_batch_item(
        item['id'], 'failed', error_message='Freqtrade rejected strategy'
    )
    database.update_batch_status('coverage-batch', 'completed')
    monkeypatch.setattr(
        app_module,
        'get_strategy_inventory',
        lambda: [{'coverage_name': 'NeedsAttention', 'filename': 'NeedsAttention.py'}],
    )

    response = client.get('/api/strategies/coverage?status=failed')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['coverage_summary']['failed'] == 1
    assert payload['coverage_summary']['not_tested'] == 0
    assert payload['strategies'][0]['name'] == 'NeedsAttention'
    assert payload['strategies'][0]['status'] == 'failed'


def test_api_jobs_filters_by_status_and_strategy(client, test_db):
    import database

    database.create_job('activity-running', 'SearchableStrategy', '1h')
    database.update_job_status('activity-running', 'started')
    database.create_job('activity-failed', 'OtherStrategy', '4h')
    database.update_job_status('activity-failed', 'failed', error_message='expected')

    response = client.get('/api/backtest/jobs?status=started&q=Searchable')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['total'] == 1
    assert payload['jobs'][0]['id'] == 'activity-running'

    assert client.get('/api/backtest/jobs?status=invalid').status_code == 400


def test_activity_jobs_include_batch_item_rows(client, test_db):
    import database

    database.create_batch('activity-batch', ['BatchOne', 'BatchTwo'], timeframes=['1h'])
    database.update_batch_status('activity-batch', 'started')
    for item in database.get_pending_batch_items('activity-batch'):
        if item['strategy_name'] == 'BatchOne':
            database.update_batch_item(
                item['id'], 'failed', error_message='BatchOne failed validation'
            )
        else:
            database.update_batch_item(item['id'], 'completed', result_ids=[])
    database.update_batch_status('activity-batch', 'completed')

    response = client.get('/api/backtest/jobs?status=failed&q=BatchOne')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['total'] == 1
    row = payload['jobs'][0]
    assert row['id'].startswith('activity-batch:')
    assert row['activity_type'] == 'batch_item'
    assert row['batch_id'] == 'activity-batch'
    assert row['strategy_name'] == 'BatchOne'
    assert row['status'] == 'failed'
    assert row['error_message'] == 'BatchOne failed validation'


def test_api_batch_status_includes_result_timeframes(client, test_db, monkeypatch):
    """Persisted timeframe results are visible before an item finishes."""
    import app as app_module
    import database

    result_rows = {
        row['timeframe']: row['id']
        for row in database.find_backtests('TestStrategy', ['1h', '4h'])
    }
    result_ids = [result_rows['1h'], result_rows['4h']]
    database.create_batch('status-batch', ['TestStrategy'], timeframes=['1h', '4h'])
    item = database.get_pending_batch_items('status-batch')[0]
    database.save_batch_item_results(item['id'], result_ids)
    monkeypatch.setattr(app_module, "_backtest_queue_snapshot", lambda: {})

    response = client.get('/api/backtest/batch/status-batch')

    assert response.status_code == 200
    payload = response.get_json()
    row = payload['items'][0]
    assert payload["work_units"]["completed"] == 2
    assert payload["work_units"]["total"] == 2
    assert row['result_ids'] == result_ids
    assert row['results'] == [
        {'id': result_ids[0], 'timeframe': '1h'},
        {'id': result_ids[1], 'timeframe': '4h'},
    ]


def test_api_batch_item_logs_do_not_change_batch_state(client, test_db, tmp_path, monkeypatch):
    """Log polling reads only the selected item's log."""
    import CONFIG
    import database

    monkeypatch.setattr(CONFIG, "logs_dir", str(tmp_path))
    database.create_batch("batch-logs", ["TestStrategy"])
    item = database.get_batch_items("batch-logs")[0]
    database.set_batch_item_rq_job(item["id"], "item-log")
    (tmp_path / "item-log.log").write_text("active timeframe\n")
    response = client.get(f"/api/backtest/batch/batch-logs/logs?item_id={item['id']}")

    assert response.status_code == 200
    assert response.get_json()["logs"] == ["active timeframe"]
    assert database.get_batch("batch-logs")["canceled_at"] is None


def test_queue_status_counts_durable_activity_entries(client, test_db, monkeypatch):
    import app as app_module
    import database

    class FakeQueue:
        name = 'backtests'
        started_job_registry = Mock(get_job_count=Mock(return_value=88))
        finished_job_registry = Mock(get_job_count=Mock(return_value=99))
        failed_job_registry = Mock(get_job_count=Mock(return_value=77))

        def __len__(self):
            return 66

    database.create_job('activity-completed-job', 'CompletedSingle', '1h')
    database.update_job_status('activity-completed-job', 'completed')
    database.create_batch('activity-completed-batch', ['CompletedBatch'])
    for item in database.get_pending_batch_items('activity-completed-batch'):
        database.update_batch_item(item['id'], 'completed', result_ids=[])
    database.update_batch_status('activity-completed-batch', 'completed')

    monkeypatch.setattr(app_module, 'task_queue', FakeQueue())

    response = client.get('/api/queue/status')

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['finished_jobs'] == 2
    assert payload['rq_finished_jobs'] == 99


def test_ai_tab_requires_explicit_button_click():
    script = (Path(__file__).parents[1] / 'static' / 'report.js').read_text()
    tab_override = script.split('window.switchReportTab = function (tabName)', 1)[1]
    tab_override = tab_override.split('// ===== Blog Post Generation =====', 1)[0]
    assert 'runAIAnalysis()' not in tab_override
    assert 'loadAIAnalysis()' not in tab_override


def test_markdown_export_renders_zero_score_and_version(client, test_db):
    import database

    connection = database.get_db_connection()
    connection.execute(
        "UPDATE backtests SET performance_score = 0, score_grade = 'F*', "
        "score_status = 'rejected', scoring_version = 'v2.0', "
        "score_deal_breakers_json = '[\"Trades 12 < 30\"]'"
    )
    connection.commit()
    connection.close()

    response = client.get('/api/league/export/markdown')
    text = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'F* 0.00/100 (v2.0) — Deal-breaker(s): Trades 12 < 30' in text
    assert 'scores do not establish future or live profitability' in text


def test_api_score_presentation_distinguishes_zero_from_unavailable(client, test_db):
    import database

    connection = database.get_db_connection()
    result_ids = [row[0] for row in connection.execute("SELECT id FROM backtests ORDER BY id LIMIT 2")]
    connection.execute(
        "UPDATE backtests SET performance_score = 0, score_grade = 'F*', "
        "score_status = 'rejected', scoring_version = 'v2.0', "
        "score_deal_breakers_json = '[\"DD 60.00% > 50%\"]' WHERE id = ?",
        (result_ids[0],),
    )
    connection.execute(
        "UPDATE backtests SET performance_score = NULL, score_grade = NULL, "
        "score_status = 'unavailable', scoring_version = 'v2.0', "
        "score_unavailable_reasons_json = '[\"expectancy_r_coverage\"]' WHERE id = ?",
        (result_ids[1],),
    )
    connection.commit()
    connection.close()

    rejected = client.get(f"/api/result/{result_ids[0]}").get_json()["score_presentation"]
    unavailable = client.get(f"/api/result/{result_ids[1]}").get_json()["score_presentation"]

    assert rejected["available"] is True
    assert rejected["display_text"] == "F* 0.00/100"
    assert rejected["reason"] == "Deal-breaker(s): DD 60.00% > 50%"
    assert unavailable["available"] is False
    assert unavailable["display_text"] == "N/A"
    assert unavailable["reason"] == "Unavailable: expectancy_r_coverage"

    ranked = client.get("/api/ranked-strategies").get_json()
    ranked_zero = next(item for item in ranked if item["id"] == result_ids[0])
    assert ranked_zero["score_presentation"]["display_text"] == "F* 0.00/100"
    assert ranked_zero["score_presentation"]["reason"] == "Deal-breaker(s): DD 60.00% > 50%"

    timeframe = ranked_zero["timeframe"]
    top = client.get(f"/api/top-strategies/{timeframe}").get_json()
    top_zero = next(item for item in top if item["id"] == result_ids[0])
    assert top_zero["score_presentation"]["display_text"] == "F* 0.00/100"
    assert top_zero["score_presentation"]["reason"] == "Deal-breaker(s): DD 60.00% > 50%"

def test_api_results_endpoint(client, test_db):
    """Test the /api/results endpoint."""
    response = client.get('/api/results')
    assert response.status_code == 200
    assert response.is_json
    
    payload = response.get_json()
    assert payload["per_page"] <= 100
    assert payload["total"] > 0
    data = payload["results"]
    
    # Check structure of first result
    result = data[0]
    assert 'id' in result
    assert 'strategy_name' in result
    assert 'timeframe' in result

def test_api_result_detail_endpoint(client, test_db):
    """Test the /api/result/<id> endpoint."""
    # First get all results to find an ID
    response = client.get('/api/results')
    results = response.get_json()["results"]
    
    if len(results) > 0:
        result_id = results[0]['id']
        
        # Test fetching that specific result
        response = client.get(f'/api/result/{result_id}')
        assert response.status_code == 200
        assert response.is_json
        
        data = response.get_json()
        assert data['id'] == result_id
        assert 'strategy_name' in data
        assert 'profit_total_pct' in data
        assert data['scoring_version'] == 'v2.1'
        assert data['score_is_backtest_only'] is True


def test_scoring_v2_is_default_and_history_is_preserved(client, test_db):
    results = client.get('/api/results').get_json()["results"]
    result_id = results[0]['id']

    invalid = client.post('/api/calculate-scores', json={"version": "v3.0"})
    assert invalid.status_code == 400

    response = client.post('/api/calculate-scores', json={})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['scoring_version'] == 'v2.1'
    assert payload['activated_count'] == len(results)
    history = client.get(f'/api/result/{result_id}/score-history').get_json()
    assert len(history) == 1
    assert history[0]['scoring_version'] == 'v2.1'
    assert history[0]['status'] == 'complete'
    assert history[0]['total_score'] > 0
    assert 'expectancy_r' in history[0]['score_presentation']['reason']
    detail = client.get(f'/api/result/{result_id}').get_json()
    assert detail['scoring_version'] == 'v2.1'


def test_compare_results_renders_ordered_metrics_and_validates_selection(client, test_db):
    """Compare stored metrics in order, and reject invalid or stale run selections."""
    import database

    first = database.find_backtests("TestStrategy", ["1h"])[0]
    second = database.find_backtests("AnotherStrategy", ["1d"])[0]
    route = "/results/compare"
    response = client.get(route, query_string=[("id", second["id"]), ("id", first["id"])])
    assert response.status_code == 200
    assert response.data.index(b"AnotherStrategy") < response.data.index(b"TestStrategy")
    assert b"55.00%" in response.data
    assert b"50.00%" in response.data
    assert b"12.00%" in response.data
    assert b"Sortino ratio" in response.data
    assert b"Calmar ratio" in response.data
    assert f"/report/{first['id']}".encode() in response.data

    for ids in ([], [first["id"]], [1, 2, 3, 4, 5], [first["id"], first["id"]], ["x", 1]):
        assert client.get(route, query_string=[("id", value) for value in ids]).status_code == 400
    missing = client.get(route, query_string=[("id", first["id"]), ("id", 999999)])
    assert missing.status_code == 404
    assert b"999999" in missing.data

    for page in ("/", "/league"):
        assert b'id="openComparison"' in client.get(page).data


def test_comparison_ranks_higher_and_lower_metrics_and_reads_archive(client, test_db, tmp_path):
    """Compare the archived strategy's values and keep non-directional and tied rows neutral."""
    import re
    import database

    first = database.find_backtests("TestStrategy", ["1h"])[0]
    second = database.find_backtests("AnotherStrategy", ["1d"])[0]
    archive = tmp_path / "comparison.json"
    archive.write_text(json.dumps({
        "strategy": {
            "WrongStrategy": {"final_balance": 9_999_999},
            "TestStrategy": {
                "starting_balance": 1000, "final_balance": 1500, "stake_currency": "USDT",
                "max_consecutive_losses": 0,
                "best_pair": {"key": "BTC/USDT", "profit_total_pct": 12.5},
                "trades": [
                    {"profit_ratio": -0.02, "profit_abs": -2, "close_date": "2024-01-01 10:00:00"},
                    {"profit_ratio": 0.06, "profit_abs": 6, "close_date": "2024-01-01 11:00:00"},
                ],
            },
        },
        "strategy_comparison": [{"key": "TestStrategy", "wins": 1, "draws": 0, "losses": 1}],
    }), encoding="utf-8")
    with database.get_db_connection() as conn:
        conn.execute("UPDATE backtests SET json_file_path = ? WHERE id = ?", (str(archive), first["id"]))
        conn.execute(
            "UPDATE backtests SET winrate = ?, profit_total_pct = 55 WHERE id = ?",
            (first["winrate"], second["id"]),
        )

    response = client.get("/results/compare", query_string=[("id", first["id"]), ("id", second["id"])])
    assert response.status_code == 200

    def metric(label):
        return re.search(fr'<th scope="row">{label}</th>(.*?)</tr>', response.text, re.S).group(1)

    assert re.findall(r"--comparison-rank: (\d+)", metric("Total profit")) == ["0", "100"]
    assert re.findall(r"--comparison-rank: (\d+)", metric("Maximum drawdown")) == ["100", "0"]
    assert "--comparison-rank" not in metric("Win rate")
    assert "--comparison-rank" not in metric("Total trades")
    assert "--comparison-rank" not in metric("Final balance")
    assert "1,500.00 USDT" in metric("Final balance")
    assert "9,999,999" not in response.text
    assert "BTC/USDT (12.50%)" in metric("Best pair")
    assert "6.00%" in metric("Best trade")
    assert "-2.00%" in metric("Worst trade")
    assert "4.00 USDT" in metric(re.escape("Daily average profit (active days)"))
    assert ">0<" in re.sub(r"\s+", "", metric("Draws"))


def test_strategy_favorites_match_only_the_selected_timeframe(client, test_db):
    """Favorites filter the League's existing winner without promoting other timeframes."""
    import database

    rows = database.find_backtests("TestStrategy")
    original_league = client.get("/api/league").json
    winner = next(row for row in original_league if row["strategy_name"] == "TestStrategy")
    other = next(row for row in rows if row["timeframe"] != winner["timeframe"])
    endpoint = f"/api/result/{other['id']}/favorite"
    winner_endpoint = f"/api/result/{winner['id']}/favorite"

    def favorite_ids():
        return {row["id"] for row in client.get("/api/results?favorites=1").json["results"]}

    assert not favorite_ids()
    assert client.put(endpoint, json={"favorite": "true"}).status_code == 400
    assert client.put("/api/result/999999/favorite", json={"favorite": True}).status_code == 404
    for _ in range(2):
        response = client.put(endpoint, json={"favorite": True})
        assert response.status_code == 200
        assert response.json == {
            "strategy_name": "TestStrategy", "timeframe": other["timeframe"], "favorite": True
        }

    assert favorite_ids() == {other["id"]}
    assert client.get(
        "/api/results", query_string={"favorites": "1", "q": "Test", "timeframe": winner["timeframe"]}
    ).json["total"] == 0
    assert client.get("/api/results").json["total"] == 3
    assert not any(row["favorite"] for row in client.get("/api/league").json)

    assert client.put(winner_endpoint, json={"favorite": True}).status_code == 200
    assert favorite_ids() == {winner["id"], other["id"]}
    league = client.get("/api/league").json
    assert [(row["id"], row["ranking_score"]) for row in league] == [
        (row["id"], row["ranking_score"]) for row in original_league
    ]
    assert [row["id"] for row in league if row["favorite"]] == [winner["id"]]

    database.delete_backtests([other["id"]])
    assert favorite_ids() == {winner["id"]}
    assert client.put(endpoint, json={"favorite": False}).status_code == 404
    assert client.put(winner_endpoint, json={"favorite": False}).json["favorite"] is False
    assert not favorite_ids()


def test_report_back_to_list_restores_only_supported_results_parameters(client, test_db):
    """Report links preserve list state and always point to the local results page."""
    from html import unescape
    from urllib.parse import parse_qs, urlsplit
    import re
    import database

    result_id = database.find_backtests("TestStrategy", ["1h"])[0]["id"]
    path = f"/report/{result_id}"
    assert b'href="/" class="btn-primary">Back to List' in client.get(path).data
    filters = {
        "q": "Strategy & name",
        "timeframe": "1h",
        "page": "3",
        "per_page": "25",
        "sort": "profit",
        "direction": "asc",
        "favorites": "1",
    }
    response = client.get(path, query_string={**filters, "next": "https://example.test"})
    assert response.status_code == 200
    href = re.search(r'href="([^"]+)" class="btn-primary">Back to List', response.text).group(1)
    target = urlsplit(unescape(href))
    assert target.path == "/"
    assert not target.netloc
    assert parse_qs(target.query) == {key: [value] for key, value in filters.items()}
    assert b'id="clearResultsFilters"' in client.get("/").data


def test_report_chart_and_validation_apis_share_versioned_portfolio_contract(
    client, test_db, monkeypatch, tmp_path
):
    """Browser endpoints expose the same portfolio inputs used by Word export."""
    import CONFIG
    import database

    archive = tmp_path / "trade_data_jsons"
    archive.mkdir()
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(archive))
    strategy = {
        "strategy_name": "PortfolioFixture",
        "starting_balance": 5_000.0,
        "final_balance": 5_350.0,
        "stake_currency": "USDT",
        "backtest_start": "2024-01-31T00:00:00+00:00",
        "daily_profit": [["2024-01-31", 500.0], ["2024-02-01", -250.0], ["2024-02-29", 100.0]],
        "trades": [
            {
                "open_date": "2024-01-30T00:00:00+00:00",
                "close_date": "2024-01-31T00:00:00+00:00",
                "profit_abs": 500.0,
                "profit_ratio": 0.50,
            },
            {
                "open_date": "2024-01-31T00:00:00+00:00",
                "close_date": "2024-02-01T00:00:00+00:00",
                "profit_abs": -250.0,
                "profit_ratio": -0.10,
            },
            {
                "open_date": "2024-02-20T00:00:00+00:00",
                "close_date": "2024-02-29T00:00:00+00:00",
                "profit_abs": 100.0,
                "profit_ratio": 0.20,
            },
        ],
        "max_relative_drawdown": 250.0 / 5_500.0,
    }
    result_file = archive / "portfolio-fixture.json"
    result_file.write_text(
        json.dumps({"strategy": {"PortfolioFixture": strategy}}), encoding="utf-8"
    )
    result_id = database.insert_backtest_result(
        {
            "strategy_name": "PortfolioFixture",
            "timeframe": "1h",
            "json_file_path": str(result_file),
        }
    )

    chart_response = client.get(f"/api/result/{result_id}/equity-curve")
    assert chart_response.status_code == 200
    chart = chart_response.get_json()
    assert chart["schema_version"] == "stratscorer.chart.v2"
    assert chart["starting_balance"] == 5_000.0
    assert chart["final_balance"] == 5_350.0
    assert chart["monthly_returns"][1]["return_pct"] == pytest.approx(
        -150.0 / 5_500.0 * 100
    )

    validation_response = client.get(f"/api/result/{result_id}/validation")
    assert validation_response.status_code == 200
    validation_payload = validation_response.get_json()
    assert validation_payload["schema_version"] == "stratscorer.validation.v2"
    assert validation_payload["inputs"]["starting_balance"] == 5_000.0
    assert validation_payload["status"] in {"complete", "unavailable"}


def test_activity_periods_api_filters_trades_and_enriches_market_context(
    client, test_db, monkeypatch, tmp_path
):
    import CONFIG
    import app as app_module
    import database

    archive = tmp_path / "trade_data_jsons"
    archive.mkdir()
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(archive))
    start = datetime(2024, 1, 1)
    trades = []
    for week in range(12):
        for offset in range(1 + (6 if week >= 10 else 0)):
            trades.append({
                "pair": "BTC/USDT:USDT",
                "open_date": (start + timedelta(days=week * 7, hours=offset)).isoformat(),
                "is_short": offset % 2 == 0,
                "profit_ratio": 0.02 if week == 10 else -0.01,
                "profit_abs": 2.0 if week == 10 else -1.0,
            })
    strategy = {
        "backtest_start": start.isoformat(),
        "backtest_end": (start + timedelta(days=84)).isoformat(),
        "timeframe": "15m",
        "trading_mode": "futures",
        "trades": trades,
    }
    result_file = archive / "activity-fixture.json"
    result_file.write_text(json.dumps({"strategy": {"ActivityFixture": strategy}}), encoding="utf-8")
    result_id = database.insert_backtest_result({
        "strategy_name": "ActivityFixture",
        "timeframe": "15m",
        "json_file_path": str(result_file),
    })

    def fake_enrichment(analysis, **kwargs):
        analysis["market_context"] = {"status": "complete", "source": "fixture", "method": "fixture"}
        for period in analysis["periods"]:
            period["market_context"] = {"status": "available", "trend_regime": "ranging"}
        return analysis

    monkeypatch.setattr(app_module, "enrich_with_market_context", fake_enrichment)
    response = client.get(
        f"/api/result/{result_id}/activity-periods?window_days=7&direction=short&market_context=true"
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["schema_version"] == "stratscorer.activity.v1"
    assert payload["filters"]["direction"] == "short"
    assert payload["market_context"]["status"] == "complete"
    assert payload["thresholds"]["minimum_windows"] == 8
    assert {item["classification"] for item in payload["periods"]} >= {
        "normal", "busy_profitable", "busy_unprofitable"
    }

    mismatch = client.get(f"/api/result/{result_id}/activity-periods?timeframe=1h")
    assert mismatch.status_code == 400


def test_api_result_strategy_file_download_uses_active_environment(client, test_db, monkeypatch, tmp_path):
    """Strategy downloads fall back to this environment's configured archive dir."""
    import CONFIG
    import database

    archive_dir = tmp_path / "strategy_and_config_files"
    archive_dir.mkdir()
    strategy_file = archive_dir / "backtest-result-2026-01-03_10-47-37_TestStrategy.py"
    strategy_file.write_text("class TestStrategy:\n    pass\n", encoding="utf-8")
    other_install_dir = tmp_path / "stratscorer" / "strategy_and_config_files"
    other_install_dir.mkdir(parents=True)
    old_strategy_file = other_install_dir / strategy_file.name
    old_strategy_file.write_text("class OldStrategy:\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(archive_dir))

    result_id = database.insert_backtest_result({
        "strategy_name": "TestStrategy",
        "timeframe": "5m",
        "strategy_file_path": str(old_strategy_file),
    })

    response = client.get(f"/api/result/{result_id}/strategy-file")

    assert response.status_code == 200
    assert response.mimetype == "text/x-python"
    assert response.data == strategy_file.read_bytes()
    assert strategy_file.name in response.headers["Content-Disposition"]


def test_api_result_strategy_file_missing_reference(client, test_db):
    """Missing strategy_file_path returns 404."""
    import database

    result_id = database.insert_backtest_result({
        "strategy_name": "NoFileStrategy",
        "timeframe": "5m",
    })

    response = client.get(f"/api/result/{result_id}/strategy-file")

    assert response.status_code == 404
    assert response.is_json
    assert "No strategy file" in response.get_json()["error"]


def test_api_result_strategy_file_missing_file(client, test_db, monkeypatch, tmp_path):
    """Missing stored file and missing active-environment fallback returns 404."""
    import CONFIG
    import database

    archive_dir = tmp_path / "strategy_and_config_files"
    archive_dir.mkdir()
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(archive_dir))

    result_id = database.insert_backtest_result({
        "strategy_name": "MissingFileStrategy",
        "timeframe": "5m",
        "strategy_file_path": "/opt/stratscorer/strategy_and_config_files/missing.py",
    })

    response = client.get(f"/api/result/{result_id}/strategy-file")

    assert response.status_code == 404
    assert response.is_json
    assert "Strategy file not found" in response.get_json()["error"]


def test_api_result_not_found(client, test_db):
    """Test that requesting a non-existent result returns 404."""
    response = client.get('/api/result/999999')
    assert response.status_code == 404
    assert response.is_json
    
    data = response.get_json()
    assert 'error' in data

def test_api_results_json_structure(client, test_db):
    """Test that API returns correctly structured JSON."""
    response = client.get('/api/results')
    data = response.get_json()["results"]
    
    expected_fields = [
        'id', 'strategy_name', 'run_date', 'timeframe', 'timerange',
        'total_trades', 'winrate', 'profit_total_pct', 'sharpe',
        'max_drawdown_account'
    ]
    
    if len(data) > 0:
        result = data[0]
        for field in expected_fields:
            assert field in result, f"Missing field: {field}"


def test_league_page(client):
    """Test that the Strategy League page loads."""
    response = client.get('/league')
    assert response.status_code == 200
    assert b'Strategy League' in response.data
    assert b'>Trials<' not in response.data
    assert b'colspan="21"' in response.data
    assert b'>Score</th>' in response.data and b'Score V2' not in response.data
    assert b'StratScorerScore.createElement(result)' not in response.data
    assert b'StratScorerScore.badgeClass(stored.grade)' in response.data
    assert b'stored.score.toFixed(2)' in response.data
    assert b'storedLink.title = stored.reason' in response.data
    assert b'StratScorerDOM.cell(row, result.strategy_name' in response.data


def test_results_page_displays_only_overall(client):
    """Browse displays the League composite instead of a stored grade."""
    response = client.get('/')
    assert response.status_code == 200
    assert b'results-browser.js' in response.data
    script = (Path(__file__).parents[1] / 'static' / 'results-browser.js').read_text()
    assert b'data-sort="overall">Overall' in response.data
    assert b'data-sort="score"' not in response.data
    assert 'ScorePreview.createOverallCell(row, result)' in script
    assert 'StratScorerScore.createElement(result)' not in script


def test_activity_tab_resizes_hidden_chart_when_opened(client):
    """The activity chart must remeasure after its initially hidden tab is shown."""
    report_script = (Path(__file__).parents[1] / 'static' / 'report.js').read_text()
    assert "tabName === 'activity'" in report_script
    assert 'new ResizeObserver' in report_script
    assert 'requestAnimationFrame(() => requestAnimationFrame' in report_script


def test_api_league_shows_only_best_scoring_timeframe_per_strategy(
    client, test_db
):
    """League shows one winner while All Results retains every timeframe."""
    import database

    response = client.get('/api/league')
    assert response.status_code == 200
    assert response.is_json

    data = response.get_json()
    assert isinstance(data, list)

    assert [row['strategy_name'] for row in data].count('TestStrategy') == 1
    expected = max(
        database.find_backtests('TestStrategy'),
        key=lambda row: (row['performance_score'], row['run_date'], row['id']),
    )
    league_row = next(row for row in data if row['strategy_name'] == 'TestStrategy')
    assert league_row['id'] == expected['id']
    assert league_row['timeframe'] == expected['timeframe']
    assert league_row['ranking_method'] == 'stored_fallback'

    scores = [row['performance_score'] for row in data]
    assert scores == sorted(scores, reverse=True)

    all_results = client.get('/api/results').get_json()["results"]
    test_timeframes = {
        row['timeframe'] for row in all_results
        if row['strategy_name'] == 'TestStrategy'
    }
    assert test_timeframes == {'1h', '4h'}


def test_api_upload_strategies_batch_reports_mixed_results(client, monkeypatch, tmp_path):
    """Batch upload saves valid strategies and reports invalid files independently."""
    import CONFIG
    import app as app_module
    from strategy_resolver import StrategyResolutionError

    monkeypatch.setattr(CONFIG, "strategies_dir", str(tmp_path))

    def resolve_uploaded(filename):
        if filename == "NoClass.py":
            raise StrategyResolutionError("Unknown or unloadable strategy")
        return {
            "strategy_name": Path(filename).stem,
            "strategy_source_hash": "a" * 64,
            "resolver_version": "test",
        }

    monkeypatch.setattr(app_module, "resolve_strategy", resolve_uploaded)

    response = client.post(
        "/api/strategies/upload-batch",
        data={
            "files": [
                (BytesIO(b"from freqtrade.strategy import IStrategy\nclass BatchOne(IStrategy):\n    pass\n"), "BatchOne.py"),
                (BytesIO(b"not python strategy"), "Bad.txt"),
                (BytesIO(b"class NoClass:\n    pass\n"), "NoClass.py"),
            ]
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["uploaded_count"] == 1
    assert payload["failed_count"] == 2
    assert (tmp_path / "BatchOne.py").exists()
    statuses = {item["filename"]: item["status"] for item in payload["results"]}
    assert statuses["BatchOne.py"] == "uploaded"
    assert statuses["Bad.txt"] == "invalid"
    assert statuses["NoClass.py"] == "invalid"
    assert not (tmp_path / "NoClass.py").exists()


def test_api_upload_batch_restores_strategy_when_validation_cannot_start(client, monkeypatch, tmp_path):
    """A failed resolver launch rolls back an overwritten upload."""
    import CONFIG
    import strategy_resolver

    existing = tmp_path / "Existing.py"
    original = b"class Existing:\n    pass\n"
    existing.write_bytes(original)
    monkeypatch.setattr(CONFIG, "strategies_dir", str(tmp_path))
    monkeypatch.setattr(strategy_resolver, "_resolver_command", lambda _values: ["python"])

    def fail_launch(*args, **kwargs):
        raise PermissionError("resolver unavailable")

    monkeypatch.setattr(strategy_resolver.subprocess, "run", fail_launch)
    response = client.post(
        "/api/strategies/upload-batch",
        data={
            "overwrite": "true",
            "files": (BytesIO(b"class Replacement:\n    pass\n"), existing.name),
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    result = response.get_json()["results"][0]
    assert result["status"] == "invalid"
    assert result["error"] == "Could not start Freqtrade strategy validation"
    assert existing.read_bytes() == original


def test_api_start_backtest_batch_queues_seven_without_loading_strategies(client, monkeypatch):
    """Batch start creates records and enqueues a single parent RQ job."""
    import app as app_module
    import database

    created = {}
    enqueued = {}

    def fake_create_batch(
        batch_id, strategies, timeframes=None, mode="add", rq_job_id=None, **kwargs
    ):
        created.update({
            "batch_id": batch_id,
            "strategies": strategies,
            "timeframes": timeframes,
            "mode": mode,
            "rq_job_id": rq_job_id,
            **kwargs,
        })

    fake_job = Mock()
    fake_job.id = "batch-test"

    def fake_enqueue(func, batch_id, strategies, **kwargs):
        enqueued.update({
            "func": func.__name__,
            "batch_id": batch_id,
            "strategies": strategies,
            "kwargs": kwargs,
        })
        fake_job.id = kwargs.get("job_id")
        return fake_job

    monkeypatch.setattr(database, "create_batch", fake_create_batch)
    monkeypatch.setattr(database, "resolve_batch_enqueue", lambda batch_id, accepted: "queued")
    monkeypatch.setattr(app_module.task_queue, "enqueue", fake_enqueue)

    names = [f"BatchStrategy{number}" for number in range(7)]
    monkeypatch.setattr(
        app_module,
        "get_strategy_inventory",
        lambda: [
            {"name": name, "coverage_name": name, "filename": f"{name}.py"}
            for name in names
        ],
    )
    monkeypatch.setattr(
        app_module,
        "resolve_strategies",
        lambda names: pytest.fail("batch submission must leave resolution to the worker"),
        raising=False,
    )

    response = client.post(
        "/api/backtest/start-batch",
        json={"strategies": [*names, names[0]], "timeframes": ["1h"], "mode": "add"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["success"] is True
    assert payload["strategies"] == names
    assert created["strategies"] == names
    assert enqueued["func"] == "run_backtest_batch_task"
    assert enqueued["strategies"] == names
    assert enqueued["kwargs"]["timeframes"] == ["1h"]


def test_api_start_backtest_batch_rejects_invalid_mode_before_resolution(
    client, monkeypatch
):
    """Cheap request validation should run before expensive Freqtrade resolution."""
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "get_strategy_inventory",
        lambda: pytest.fail("invalid mode must not read inventory"),
    )
    monkeypatch.setattr(
        app_module.task_queue,
        "enqueue",
        lambda *_args, **_kwargs: pytest.fail("invalid mode must not queue"),
    )

    response = client.post(
        "/api/backtest/start-batch",
        json={"strategies": ["BatchOne", "BatchTwo"], "timeframes": ["1h"], "mode": "invalid"},
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Invalid batch mode"


def test_api_start_backtest_persists_resolved_identity_before_enqueue(
    client, test_db, monkeypatch
):
    import app as app_module
    import database

    manifest = {
        "strategy_name": "ResolvedStrategy",
        "strategy_file": "/opt/user_data/strategies/ResolvedStrategy.py",
        "strategy_source_hash": "a" * 64,
        "resolver": "freqtrade.StrategyResolver",
        "resolver_version": "2026.8",
        "effective_market_type": "futures",
        "timeframe": "15m",
        "can_short": True,
        "config_file": "/opt/user_data/futures.json",
        "has_informative": True,
        "trailing_stop": False,
    }
    monkeypatch.setattr(app_module, "resolve_strategy", lambda _name: manifest)
    fake_job = Mock(id=None)

    def enqueue(_func, _strategy, **kwargs):
        fake_job.id = kwargs["job_id"]
        job = database.get_job(kwargs["job_id"])
        assert job is not None
        assert job["strategy_source_hash"] == "a" * 64
        assert job["evaluation_role"] == "research"
        assert job["experiment_family"] == f"source:{'a' * 64}"
        return fake_job

    monkeypatch.setattr(app_module.task_queue, "enqueue", enqueue)
    response = client.post(
        "/api/backtest/start",
        json={
            "strategy": "Alias.py",
            "timeframes": ["1h"],
            "evaluation_role": "holdout",
            "experiment_family": "breakout-family",
            "trial_id": "variant-a",
        },
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["strategy"] == "ResolvedStrategy"
    assert "experiment_family" not in payload
    assert "evaluation_role" not in payload


def test_api_start_backtest_rejects_unknown_before_queue_or_job(
    client, test_db, monkeypatch
):
    import app as app_module
    import database
    from strategy_resolver import StrategyResolutionError

    monkeypatch.setattr(
        app_module,
        "resolve_strategy",
        lambda _name: (_ for _ in ()).throw(StrategyResolutionError("Unknown strategy")),
    )
    monkeypatch.setattr(
        app_module.task_queue,
        "enqueue",
        lambda *_args, **_kwargs: pytest.fail("queue must not be called"),
    )
    before = database.count_jobs()
    response = client.post("/api/backtest/start", json={"strategy": "Missing"})
    assert response.status_code == 400
    assert response.get_json()["code"] == "strategy_resolution_failed"
    assert database.count_jobs() == before


def test_api_check_backtest_uses_cached_inventory_without_freqtrade_resolution(
    client, test_db, monkeypatch
):
    import app as app_module

    monkeypatch.setattr(
        app_module,
        "find_strategy_inventory",
        lambda _name: {"coverage_name": "TestStrategy"},
    )
    monkeypatch.setattr(
        app_module,
        "resolve_strategy",
        lambda _name: pytest.fail("advisory check must not run Freqtrade resolution"),
    )

    response = client.post(
        "/api/backtest/check",
        json={"strategy": "TestStrategy.py", "timeframes": ["1h"]},
    )

    assert response.status_code == 200
    assert response.get_json()["strategy"] == "TestStrategy"


def test_overwrite_keeps_old_results_until_replacement_task_succeeds(
    client, test_db, monkeypatch
):
    import app as app_module
    import database

    old_results = database.find_backtests("TestStrategy")
    old_ids = sorted(row["id"] for row in old_results)
    database.create_job("old-completed", "TestStrategy", "1h,4h")
    database.update_job_status("old-completed", "completed", result_id=old_ids[0])

    manifest = {
        "strategy_name": "TestStrategy",
        "strategy_file": "/strategies/TestStrategy.py",
        "strategy_source_hash": "a" * 64,
        "resolver": "test",
        "resolver_version": "test",
        "effective_market_type": "spot",
        "timeframe": "1h",
        "can_short": False,
        "config_file": "/config.json",
    }
    monkeypatch.setattr(app_module, "resolve_strategy", lambda _name: manifest)
    captured = {}
    queued = Mock(id=None)

    def enqueue(_func, _strategy, **kwargs):
        captured.update(kwargs)
        queued.id = kwargs["job_id"]
        return queued

    monkeypatch.setattr(app_module.task_queue, "enqueue", enqueue)
    response = client.post(
        "/api/backtest/start",
        json={"strategy": "TestStrategy", "timeframes": ["1d", "4h"], "mode": "overwrite", "confirmed_result_ids": old_ids},
    )

    assert response.status_code == 200
    assert captured["replace_result_ids"] == old_ids
    assert captured["replace_job_ids"] == ["old-completed"]
    assert all(database.get_backtest(result_id) for result_id in old_ids)
    assert database.get_job("old-completed") is not None
    assert "remain available" in response.get_json()["message"]


def test_overwrite_rejects_concurrent_job_without_deleting_results(
    client, test_db, monkeypatch
):
    import app as app_module
    import database

    old_ids = sorted(row["id"] for row in database.find_backtests("TestStrategy"))
    database.create_job("old-running", "TestStrategy", "30m")
    database.update_job_status("old-running", "started")
    monkeypatch.setattr(
        app_module,
        "resolve_strategy",
        lambda _name: {
            "strategy_name": "TestStrategy",
            "strategy_source_hash": "a" * 64,
        },
    )
    monkeypatch.setattr(
        app_module.task_queue,
        "enqueue",
        lambda *_args, **_kwargs: pytest.fail("replacement must not be queued"),
    )

    response = client.post(
        "/api/backtest/start",
        json={"strategy": "TestStrategy", "timeframes": ["1d"], "mode": "overwrite"},
    )

    assert response.status_code == 409
    assert response.get_json()["active_job_ids"] == ["old-running"]
    assert all(database.get_backtest(result_id) for result_id in old_ids)


def test_delete_completed_job_removes_immutable_scores_safely(client, test_db):
    import database

    result_id = database.find_backtests("AnotherStrategy")[0]["id"]
    database.create_job("delete-completed", "AnotherStrategy", "1d")
    database.update_job_status(
        "delete-completed", "completed", result_id=result_id
    )

    response = client.post(
        "/api/backtest/jobs/delete", json={"job_ids": ["delete-completed"]}
    )

    assert response.status_code == 200
    assert response.get_json()["deleted_results"] == [result_id]
    assert database.get_backtest(result_id) is None
    assert database.get_job("delete-completed") is None
    connection = database.get_db_connection()
    assert connection.execute(
        "SELECT COUNT(*) FROM backtest_scores WHERE backtest_id = ?", (result_id,)
    ).fetchone()[0] == 0
    assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    connection.close()


@pytest.mark.parametrize("count", [1, 2])
def test_empty_timeframe_confirmation_explains_actual_run(count):
    """Deselecting every interval schedules all configured intervals."""
    import subprocess

    script = Path(__file__).resolve().parents[1] / "static" / "backtest-batch.js"
    probe = r"""
        const fs = require('node:fs');
        const assert = require('node:assert/strict');
        const messages = [];
        const window = {confirm(text) { messages.push(text); return false; }};
        const document = {
            addEventListener() {},
            querySelectorAll() { return []; },
            getElementById() { return {value: 'add'}; }
        };
        const source = fs.readFileSync(process.argv[1], 'utf8');
        const expose = 'return {selected, startBacktests};';
        const page = eval(source.replace('document.addEventListener(', expose + 'document.addEventListener('));
        for (let i = 0; i < Number(process.argv[2]); i++) page.selected.add('Test' + i);
        page.startBacktests().then(() => {
            assert.equal(messages.length, 1);
            assert.match(messages[0], /all configured timeframes/i);
            assert.match(messages[0], /informative strategies/i);
        });
    """
    subprocess.run(["node", "-e", probe, str(script), str(count)], check=True)


def test_lan_header_shows_read_only_health_without_operator_data(client, monkeypatch):
    """The results viewer can check status without reading host diagnostics."""
    import app as web

    data = {"overall": "orange", "checked_at": "2026-12-14T12:00:00+00:00",
            "internal": "private",
            "services": [{"name": "Worker", "status": "orange",
                          "reason": "private queue state", "debug": "private"}]}
    monkeypatch.setattr(web, "collect_service_health", lambda *_: data)
    lan = {"environ_base": {"REMOTE_ADDR": "192.0.2.10"},
           "headers": {"X-Forwarded-For": "127.0.0.1"}}
    for options in (lan, {"headers": {"Host": "example.org"}},
                    {"headers": {"Origin": "https://example.org"}}):
        response = client.get("/api/service-health", **options)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json["services"][0]["status"] == "orange"
        assert b"private" not in response.data
        page = client.get("/", **options)
        assert b"Read-only" in page.data
        for path in ("/run", "/admin", "/strategy-analysis", "/results/manage"):
            assert f'href="{path}"'.encode() not in page.data
            assert client.get(path, **options).status_code == 403
    assert client.head("/api/service-health", **lan).status_code == 200
    assert client.post("/api/service-health", **lan).status_code == 403
    assert client.post("/api/backtest/start", **lan).status_code == 403
    assert b'href="/run"' in client.get("/").data
    assert client.get("/api/service-health").json["services"] == data["services"]


@pytest.mark.parametrize("host,mode", [("127.0.0.1", "full"), ("0.0.0.0", "read-only"),
                                      ("0.0.0.0", "invalid"), ("0.0.0.0", None)])
def test_no_implicit_lan_management(client, monkeypatch, host, mode):
    """Older installations, invalid modes and loopback remain restricted."""
    monkeypatch.setenv("WEB_HOST", host)
    if mode is None:
        monkeypatch.delenv("WEB_LAN_ACCESS", raising=False)
    else:
        monkeypatch.setenv("WEB_LAN_ACCESS", mode)
    lan = {"environ_base": {"REMOTE_ADDR": "192.0.2.10"}, "base_url": "http://192.0.2.7:5001"}
    assert client.get("/admin", **lan).status_code == 403
    assert client.get("/run", **lan).status_code == 403
    assert client.post("/api/strategies/upload-batch", **lan).status_code == 403
    assert client.post("/api/backtest/start-batch", **lan).status_code == 403


def test_full_lan_browser_workflow(client, test_db, monkeypatch, tmp_path):
    """Open Admin, upload and submit a backtest from a workstation without login."""
    import app as web
    import CONFIG

    monkeypatch.setenv("WEB_HOST", "0.0.0.0")
    monkeypatch.setenv("WEB_LAN_ACCESS", "full")
    monkeypatch.setattr(CONFIG, "strategies_dir", str(tmp_path))
    monkeypatch.setattr(web, "resolve_strategy", lambda _: {
        "strategy_name": "LanSample", "strategy_source_hash": "b" * 64, "resolver_version": "test"})
    endpoint = "http://192.0.2.7:5001"
    lan = {"base_url": endpoint, "environ_base": {"REMOTE_ADDR": "192.0.2.10"}}
    headers = {"Origin": endpoint, "Sec-Fetch-Site": "same-origin"}
    assert b'href="/run"' in client.get("/", **lan).data
    assert b"uploadBatchButton" in client.get("/run", **lan).data
    assert client.get("/admin", **lan).status_code == 200
    assert client.get("/api/admin/mcp", **lan).status_code == 403
    for bad in [{"Origin": "http://example.org"}, {"Sec-Fetch-Site": "cross-site"}]:
        assert client.post("/api/strategies/upload", headers=bad, **lan).status_code == 403
    upload = client.post("/api/strategies/upload-batch", headers=headers, data={
        "files": (BytesIO(b"class LanSample:\n    pass\n"), "LanSample.py")}, **lan)
    assert upload.json["uploaded_count"] == 1
    assert (tmp_path / "LanSample.py").is_file()
    monkeypatch.setattr(web, "get_strategy_inventory", lambda: [
        {"name": "LanSample", "filename": "LanSample.py", "coverage_name": "LanSample"}])
    queued = Mock()
    queued.side_effect = lambda *args, **kwargs: Mock(id=kwargs["job_id"])
    monkeypatch.setattr(web.task_queue, "enqueue", queued)
    response = client.post("/api/backtest/start-batch", headers=headers, json={
        "strategies": ["LanSample"], "timeframes": ["5m"], "mode": "add"}, **lan)
    assert response.status_code == 200 and response.json["success"]
    queued.assert_called_once()
    assert queued.call_args.kwargs["timeframes"] == ["5m"]


def test_sqlite_and_offset_job_times_share_utc_boundaries():
    """Legacy and offset-aware job timestamps must give identical elapsed times."""
    from app import _parse_timestamp
    from datetime import timezone

    start = datetime(2026, 12, 14, 23, 59, 59, tzinfo=timezone.utc)
    for value in ("2026-12-14 23:59:59", "2026-12-14T23:59:59Z",
                  "2026-12-15T00:59:59+01:00"):
        assert _parse_timestamp(value) == start
        assert _parse_timestamp("2026-12-15 00:00:00") - _parse_timestamp(value) == timedelta(seconds=1)
    assert _parse_timestamp("unknown") is None


def test_live_settings_for_downloads_and_queue(client, test_db, tmp_path, monkeypatch):
    """Use one saved revision for new downloads, a single run and all batch items."""
    import app as web
    import database

    monkeypatch.setattr(web.CONFIG, "settings_file", tmp_path / "settings.json")
    url = "/api/config/file"
    settings = dict(bt_tf=["1h"], bt_tr="20240101-20261201", use_timeframe_detail=True,
                    timeframe_detail="5m", data_download_timerange="20231101-20240401")
    assert "Warning" in client.post(url, json=settings).json["message"]
    settings["data_download_timerange"] = "20231101-20261201"
    assert "Warning" not in client.post(url, json=settings).json["message"]
    start = Mock(return_value=True)
    monkeypatch.setattr(web.maintenance, "start", start)
    for market in ("spot", "futures"):
        response = client.post("/api/freqtrade/command", json={"command": f"download-{market}-data"})
        assert response.status_code == 200
        args = start.call_args.args[2]
        assert args[args.index("--timerange") + 1] == settings["data_download_timerange"]
        assert args[args.index("--timeframes") + 1:args.index("--data-format-ohlcv")] == ["1h", "5m"]
    enqueue = Mock(return_value=Mock(id="test-job"))
    monkeypatch.setattr(web.task_queue, "enqueue", enqueue)
    monkeypatch.setattr(web, "resolve_strategy", lambda _: dict(strategy_name="Demo", strategy_source_hash="a"*64))
    monkeypatch.setattr(web, "get_strategy_inventory", lambda: [{"name": "Demo"}])
    response = client.post("/api/backtest/start", json={"strategy": "Demo"})
    assert response.status_code == 200, response.json
    single = enqueue.call_args.kwargs["strategy_metadata"]["backtest_settings"]
    batch = client.post("/api/backtest/start-batch", json={"strategies": ["Demo"]})
    assert batch.status_code == 200
    assert client.post(url, json=dict(settings, bt_tr="20250101-")).status_code == 200
    item = database.get_batch_items(batch.json["batch_id"])[0]
    assert json.loads(item["strategy_metadata_json"])["backtest_settings"] == single == settings


def test_research_pages_share_heading_and_all_league_columns(client):
    """Keep the stored score and all metrics in the initial League table."""
    for route in ("/", "/run", "/league", "/strategy-analysis"):
        assert b'workspace-heading workspace-intro' in client.get(route).data
    page = client.get("/league").data
    assert all(value not in page for value in (b"showLegacy", b"showMetrics", b"scores-first", b"preview-strip"))
    assert page.count(b"<th ") == 20


def test_ratio_notes_require_confirmed_placeholders():
    """Keep legitimate zeros, negative ratios and incomplete evidence distinct."""
    from score_presentation import ratio_notes

    def notes(*profits):
        return ratio_notes(dict(total_trades=len(profits), profit_factor=0, sortino=-100,
                                calmar=-100, sharpe=-100,
                                trades=[dict(profit_abs=p) for p in profits]))

    row = dict(total_trades=1, expectancy_ratio=100, trades=[dict(profit_abs=2)])
    assert 'expectancy_ratio' in ratio_notes(row)
    assert not ratio_notes(dict(row, trades=[dict(profit_abs=-2)]))
    assert set(notes()) == {'profit_factor', 'sortino', 'calmar', 'sharpe'}
    assert set(notes(0, 3)) == {'profit_factor', 'sortino', 'calmar'}
    assert set(notes(-1, -1)) == {'sortino', 'sharpe'}
    assert set(notes(-1, 2)) == {'sortino'}
    assert notes(-1, -2) == notes(-1, -2, 1) == notes(None, 1) == {}
    assert ratio_notes(dict(total_trades=2, profit_factor=0, trades=[dict(profit_abs=1)])) == {}


def test_league_no_loss_ratio_notes(client, test_db):
    """Expose reasons separately from the original Freqtrade values."""
    import database
    from contextlib import closing

    with closing(database.get_db_connection()) as conn, conn:
        conn.execute("""UPDATE backtests SET total_trades=2, performance_score=99,
                     profit_factor=0, sortino=-100, calmar=-100, max_drawdown_account=0
                     WHERE id=1""")
        database.insert_trades(1, [dict(pair='BTC/USDT', profit_abs=p,
                                       open_date='2024-01-01', close_date='2024-01-02')
                                   for p in (1, 2)], conn=conn)
    for rows in (client.get('/api/league').json, client.get('/api/results').json['results']):
        row = next(item for item in rows if item['id'] == 1)
        assert set(row['ratio_notes']) == {'profit_factor', 'sortino', 'calmar'}
        assert row['ratio_notes']['sortino'].startswith('No losing trades observed.')
        assert row['profit_factor'] == 0 and row['sortino'] == -100 and row['performance_score'] == 99
    markdown = client.get('/api/league/export/markdown').get_data(as_text=True)
    assert '| N/A | 0.00% | 2.00 | N/A | N/A |' in markdown


def test_update_rejects_changed_history(client, test_db, monkeypatch):
    """Only the results shown in the dialog may be replaced."""
    import app as web
    import database

    monkeypatch.setattr(web, "resolve_strategy", lambda name: {
        "strategy_name": name, "strategy_source_hash": "a" * 64})
    monkeypatch.setattr(web.task_queue, "enqueue", lambda *a, **kw: pytest.fail("unexpected job"))
    before = database.find_backtests("TestStrategy")
    ids = [row["id"] for row in before]
    for confirmed, status in ((ids + [99999], 409), ([], 400), ([True], 400)):
        response = client.post("/api/backtest/start", json={
            "strategy": "TestStrategy", "timeframes": ["1d"],
            "mode": "overwrite", "confirmed_result_ids": confirmed})
        assert response.status_code == status
    assert [row["id"] for row in database.find_backtests("TestStrategy")] == ids


def test_single_run_decision_checks_every_interval():
    """Cancel, add and update must apply to the strategy's entire history."""
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "static" / "backtest-batch.js"
    probe = r"""
        const assert = require('node:assert/strict');
        const source = require('node:fs').readFileSync(process.argv[1], 'utf8');
        let choice, close;
        const starts = [];
        const dialog = {
            addEventListener(event, callback) { close = callback; },
            showModal() {
                assert.equal(this.returnValue, 'cancel');
                if (choice) this.returnValue = choice;
                close();
            }
        };
        const document = {
            querySelectorAll() { return [{value:'1d'}]; },
            getElementById(id) {
                if (id === 'selectAllBatchStrategies') return null;
                if (id === 'existingBacktests') return dialog;
                return {classList: {remove(){}, add(){}}};
            }
        };
        const window = { location: {assign(){}}, StratScorerBacktests: {
            async fetchJson(path, options) {
                const data = JSON.parse(options.body);
                if (path === '/api/backtest/check') {
                    assert.deepEqual(data.timeframes, []);
                    return {strategy:'Test', existing_count:1, existing:[{id:7,timeframe:'5m'}]};
                }
                starts.push(data);
                return {job_id:'test'};
            }
        }};
        (async () => {
            for (choice of ['overwrite', null, 'cancel', 'add']) {
                const page = eval(source.replace('document.addEventListener(', 'return {selected, startBacktests};document.addEventListener('));
                page.selected.add('Test');
                await page.startBacktests();
            }
            assert.deepEqual(starts, [
                {strategy:'Test', timeframes:['1d'], mode:'overwrite', confirmed_result_ids:[7]},
                {strategy:'Test', timeframes:['1d'], mode:'add'}
            ]);
        })().catch(error => { console.error(error); process.exitCode = 1; });
    """
    subprocess.run(["node", "-e", probe, str(script)], check=True)

def test_score_summary_keeps_status_without_version_labels():
    """Keep the saved version for matching history without printing it on the card."""
    script = (Path(__file__).parents[1] / 'static' / 'score-preview.js').read_text()
    assert "add(caption, 'span', result.status)" in script
    assert "add(original, 'span', 'Stored score')" in script
    assert "V3 preview" not in script and "Reference only" not in script
    assert "x.scoring_version === result.stored_version" in script
