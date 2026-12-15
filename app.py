from functools import lru_cache
from threading import BoundedSemaphore
from flask import Flask, render_template, jsonify, request, send_file, url_for
from io import BytesIO
from pathlib import Path
from datetime import datetime, timedelta, timezone
import os
import json
import re
import uuid
from redis import Redis
from rq import Queue, Worker
from rq.job import Job
from rq.exceptions import NoSuchJobError
import markdown2
from werkzeug.utils import secure_filename

# Configure matplotlib to use a writable cache directory for system service deployment
# This must be set before importing matplotlib or any libraries that use it.
matplotlib_cache_dir = os.environ.setdefault(
    'MPLCONFIGDIR', str(Path(__file__).resolve().parent / '.matplotlib')
)
# Create the directory if it doesn't exist
os.makedirs(matplotlib_cache_dir, exist_ok=True)

import database
import discord_sender
import job_logs
import web_settings
from mcp_admin import admin as mcp_admin
from mcp_analysis import analysis as mcp_analysis
import CONFIG
from public_guides import PUBLIC_GUIDES
import main
from backtest_processes import read_process_status
from scoring import StrategyScorer
from score_presentation import build_score_presentation, needs_ratio_check, ratio_notes
from result_comparison import build_comparison
from comparison_charts import build_comparison_charts
from period_performance import build_period_performance
import validation
from scoring_preview import scorecard, preview_summary, preview_lines
import report_export
from extended_report_export import comparison_markdown, comparison_word, period_markdown
import results_manager
import result_cleanup
from note_markdown import render_note_markdown
from strategy_coverage import SORT_KEYS, coverage_names, query_coverage
from strategy_inventory import find_strategy_inventory, get_strategy_inventory
from portfolio_equity import build_chart_data, extract_strategy_result
from activity_analysis import build_activity_analysis
from activity_market_context import enrich_with_market_context
from btc_benchmark import benchmark_path, benchmark_status, build_btc_benchmark
from regime_stress import build_regime_stress
from strategy_resolver import (
    StrategyResolutionError,
    resolve_strategy,
    validate_strategy_input,
)
from maintenance_commands import Maintenance, command_timeout
from service_health import collect_service_health

BTC_BENCHMARK_FILE = getattr(
    CONFIG,
    "btc_benchmark_file",
    str(Path(__file__).resolve().parent / "btc-data" / "BTC_USDT-1d.feather"),
)

app = Flask(__name__)
maintenance = Maintenance()
app.register_blueprint(mcp_analysis)
app.register_blueprint(mcp_admin)
# Debugging is never enabled by application configuration. The trusted-LAN
# service uses Waitress without the debugger or reloader.
app.config.update(
    DEBUG=False,
    PROPAGATE_EXCEPTIONS=False,
)

# Initialize Redis connection and RQ queue
redis_conn = Redis(host=CONFIG.redis_host, port=CONFIG.redis_port, db=CONFIG.redis_db)
task_queue = Queue('backtests', connection=redis_conn)

# Shared job timeout so we can detect stale/abandoned jobs
JOB_TIMEOUT = getattr(CONFIG, "job_timeout", "1h")
BATCH_JOB_TIMEOUT = getattr(CONFIG, "batch_job_timeout", "24h")
BATCH_ITEM_JOB_TIMEOUT = getattr(CONFIG, "batch_item_job_timeout", "24h")
STALE_BATCH_MIN_AGE_SECONDS = int(getattr(CONFIG, "stale_batch_min_age_seconds", 600))
ACTIVE_RQ_JOB_STATUSES = {'created', 'queued', 'started', 'deferred', 'scheduled'}
MAX_BACKTEST_NOTE_LENGTH = 100_000
APP_VERSION = "v20261215j"


@app.context_processor
def inject_app_version():
    """Expose the release identifier consistently in every rendered page."""
    return {"app_version": APP_VERSION, "read_only": _management_denial() is not None}


def parse_json_config(filepath):
    """Parse a Freqtrade JSON config with comments and trailing commas."""
    with open(filepath, 'r') as config_file:
        content = config_file.read()

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        content = re.sub(r'//[^\n]*', '', content)
        content = re.sub(r'/\*.*?\*/', '', content, flags=re.DOTALL)
        content = re.sub(r',(\s*[}\]])', r'\1', content)
        return json.loads(content)


def build_run_context():
    """Build the lightweight configuration summary shown before queueing."""
    settings = web_settings.current(CONFIG)
    pair_sets = []
    for label, config_path in (
        ("Spot", getattr(CONFIG, "spot_cfg", None)),
        ("Futures", getattr(CONFIG, "futures_cfg", None)),
    ):
        try:
            config_data = parse_json_config(config_path)
            pairs = config_data.get("exchange", {}).get("pair_whitelist", [])
            if not isinstance(pairs, list):
                raise ValueError("pair_whitelist must be a list")
            pair_sets.append({"label": label, "pairs": pairs, "available": True})
        except Exception as error:
            app.logger.warning("Unable to load %s pair whitelist: %s", label.lower(), error)
            pair_sets.append({"label": label, "pairs": [], "available": False})

    return {
        "timerange": settings["bt_tr"],
        "exchange": CONFIG.crypto_exch,
        "timeframes": settings["bt_tf"],
        "pair_sets": pair_sets,
    }


# ===== Page Routes =====

# Direct HTTP only. Never infer administrative access from forwarding headers.
_READER_ROUTES = {
    "/", "/healthz", "/api/service-health", "/static/<path:filename>", "/results/compare", "/league",
    "/report/<int:result_id>", "/api/results", "/api/league", "/api/ranked-strategies",
    "/api/top-strategies/<timeframe>", "/api/result/<int:result_id>",
    *("/api/result/<int:result_id>/" + suffix for suffix in (
        "json", "validation", "trades", "equity-curve", "trade-stats", "activity-periods", "period-performance",
        "btc-benchmark", "regime-stress", "score-history", "score-preview",
    )),
}


def _management_denial():
    """Keep local administration unless the operator explicitly enabled full LAN."""
    full_lan = (os.getenv("WEB_HOST") == "0.0.0.0"
                and os.getenv("WEB_LAN_ACCESS") == "full")
    if not full_lan:
        if request.remote_addr not in {"127.0.0.1", "::1"}:
            return "Local administration required."
        if request.host.split(":")[0] not in {"localhost", "127.0.0.1"} and not re.fullmatch(
                r"\[::1\](?::[0-9]+)?", request.host):
            return "Use the local management address."
    if (request.headers.get("Origin") not in (None, request.host_url.rstrip("/"))
            or request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}):
        return "Use the management page on this server."
    return None


@app.before_request
def require_management_access():
    """Apply the web access mode independently of MCP policy."""
    if request.endpoint == "web_mcp":
        return
    if request.method in {"GET", "HEAD"} and request.url_rule and request.url_rule.rule in _READER_ROUTES:
        return
    denial = _management_denial()
    if denial:
        return jsonify(error=denial), 403


@app.route('/healthz')
def healthz():
    """Return a minimal, non-sensitive liveness response for the proxy."""
    response = jsonify({"status": "ok", "version": APP_VERSION})
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/api/service-health')
def api_service_health():
    """Return concise component health for the global header indicator."""
    health = collect_service_health(redis_conn, task_queue)
    if _management_denial():
        # Match the read-only MCP fields. Keep diagnostics and host metrics local.
        health = {
            "overall": health["overall"],
            "checked_at": health.get("checked_at"),
            "services": [{"name": item["name"], "status": item["status"]}
                         for item in health["services"]],
        }
    response = jsonify({**health, "app_version": APP_VERSION})
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.errorhandler(500)
def internal_server_error(error):
    """Return a generic response without exposing an exception or traceback."""
    app.logger.error(
        "Unhandled request failure",
        exc_info=(type(error), error, error.__traceback__),
    )
    if request.path.startswith('/api/'):
        return jsonify({"error": "Internal server error"}), 500
    return render_template('error.html', status_code=500,
                           message="An internal error occurred."), 500

@app.route('/')
def index():
    """Main results page."""
    return render_template('index.html')


@app.get('/results/compare')
def compare_results_page():
    """Display saved metrics for two to four distinct backtest runs."""
    ids = request.args.getlist("id")
    if not 2 <= len(ids) <= 4 or any(not re.fullmatch(r"[1-9][0-9]{0,15}", item) for item in ids):
        return render_template('compare_results.html', error="Select two to four valid backtest results."), 400

    result_ids = [int(item) for item in ids]
    if len(set(result_ids)) != len(result_ids):
        return render_template('compare_results.html', error="Select distinct backtest results."), 400

    results = [database.get_backtest(result_id) for result_id in result_ids]
    missing = [str(result_id) for result_id, result in zip(result_ids, results) if result is None]
    if missing:
        return render_template(
            'compare_results.html',
            error=f"Backtest result(s) {', '.join(missing)} are no longer available.",
        ), 404

    archived_strategies = [_comparison_strategy(result) for result in results]
    groups = build_comparison(results, archived_strategies)
    charts = build_comparison_charts(results, archived_strategies)
    export = request.args.get("export")
    if export == "markdown":
        return _send_markdown(comparison_markdown(results, groups, charts), "backtest-comparison.md")
    if export == "word":
        return send_file(
            comparison_word(results, groups, charts), as_attachment=True,
            download_name="backtest-comparison.docx",
            mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    return render_template(
        'compare_results.html', results=results, result_ids=result_ids, groups=groups, charts=charts,
    )


def _comparison_strategy(result, payload=None):
    """Load additional metrics only from the archive for the selected strategy."""
    if payload is None:
        if not result["json_file_path"]:
            return {}
        try:
            path = _resolve_archived_file(result["json_file_path"], CONFIG.trade_data_jsons_dir)
            with path.open(encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return {}
    block = payload.get("strategy") if isinstance(payload, dict) else None
    name = result["strategy_name"]
    strategy = block.get(name) if isinstance(block, dict) else None
    if not isinstance(strategy, dict):
        return {}
    comparisons = payload.get("strategy_comparison")
    summary = next((
        row for row in comparisons if isinstance(row, dict) and row.get("key") == name
    ), {}) if isinstance(comparisons, list) else {}
    return {**{key: value for key, value in summary.items() if key != "trades"}, **strategy}


@app.route('/results/manage')
def manage_results_page():
    """Safe bulk result cleanup workspace."""
    return render_template('manage_results.html')


@app.route('/league')
def strategy_league_page():
    """Strategy League page showing best timeframe per strategy."""
    return render_template('league.html')


@app.route('/report/<int:result_id>')
def report_page(result_id):
    """Full backtest report page."""
    # Verify result exists
    conn = database.get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT strategy_name, timeframe FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return render_template('index.html', error="Result not found")

    return_filters = {
        key: request.args[key]
        for key in ("q", "timeframe", "per_page", "page", "sort", "direction", "favorites")
        if key in request.args
    }
    return render_template(
        'report.html', result_id=result_id, strategy_name=row['strategy_name'],
        timeframe=row['timeframe'], results_url=url_for('index', **return_filters),
    )


@app.route('/run')
def run_backtest_page():
    """Select strategies for a single backtest or a batch."""
    context = build_run_context()
    return render_template(
        'batch_backtest.html',
        timeframes=context["timeframes"],
        backtests_view='run',
        batch_id=None,
        preselected_strategy=request.args.get('strategy', ''),
        run_context=context,
    )


@app.route('/run/batch')
@app.route('/run/batch/<batch_id>')
def batch_backtest_page(batch_id=None):
    """Keep the legacy selector URL and existing batch status links working."""
    if batch_id is None:
        return run_backtest_page()
    return render_template(
        'batch_backtest.html',
        timeframes=web_settings.current(CONFIG)["bt_tf"],
        backtests_view='run',
        batch_id=batch_id,
        preselected_strategy='',
    )


@app.route('/run/activity')
@app.route('/run/activity/<job_id>')
def backtest_activity_page(job_id=None):
    """Page for queue state, recent jobs, and stable job monitoring."""
    return render_template(
        'backtest_activity.html',
        backtests_view='activity',
        job_id=job_id,
    )


@app.route('/run/coverage')
def strategy_coverage_page():
    """Page for paginated strategy test coverage."""
    return render_template('strategy_coverage.html', backtests_view='coverage')


@app.route('/campaigns')
def campaigns_page():
    """Page for campaign management."""
    return render_template('campaigns.html')


@app.route('/admin', defaults={'tab': 'settings'})
@app.route('/admin/scoring', defaults={'tab': 'scoring'})
@app.route("/admin/mcp", defaults={"tab": "mcp"})
def admin_page(tab):
    """Administration page for CONFIG management."""
    return render_template('admin.html', tab=tab,
                           btc_status=benchmark_status(benchmark_path(BTC_BENCHMARK_FILE, CONFIG.db_dir)))


@app.route('/api/admin/scoring-weights', methods=['GET', 'POST'])
def api_admin_scoring_weights():
    """Read or atomically apply indicator weights to the saved backtests."""
    from scoring_service import (
        METRIC_LABELS, canonical_hash, config_with_indicator_weights, indicator_weights,
    )
    from scoring_v2 import load_config

    if request.method == 'GET':
        defaults = load_config()
        active = database.get_active_scoring_config() or defaults
        return jsonify({
            "indicators": [{"key": key, "label": label} for key, label in METRIC_LABELS.items()],
            "weights": indicator_weights(active),
            "defaults": indicator_weights(defaults),
            "config_hash": canonical_hash(active),
        })

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("config_hash"), str):
        return jsonify({"error": "Load the current weights before recalculating."}), 400
    try:
        config = config_with_indicator_weights(payload.get("weights"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    try:
        result = database.apply_scoring_profile(config, payload["config_hash"])
    except database.ScoringProfileChangedError as exc:
        return jsonify({"error": str(exc)}), 409
    return jsonify(result)


@app.route('/docs')
def docs_page():
    """Documentation viewer page."""
    return render_template('docs.html')


@app.route('/strategy-analysis')
def strategy_analysis_page():
    """Strategy analysis page for lookahead and recursive analysis."""
    return render_template('strategy_analysis.html')


# ===== Documentation API =====

def _public_guide(path):
    """Serve only reviewed manuals from the documentation directory."""
    return path.name in PUBLIC_GUIDES and not path.is_symlink()


@app.route('/api/docs/list')
def api_docs_list():
    """Get list of all documentation files."""
    try:
        docs_dir = Path(__file__).parent / 'docs'

        if not docs_dir.exists():
            return jsonify({"error": "Documentation directory not found"}), 404

        # Get published guides and use their first H1 as the navigation label.
        md_files = []
        for file in docs_dir.glob('*.md'):
            if not _public_guide(file):
                continue
            title = file.stem
            with open(file, 'r', encoding='utf-8') as handle:
                for line in handle:
                    if line.startswith('# '):
                        title = line[2:].strip()
                        break
            md_files.append({
                "filename": file.name,
                "name": file.stem,
                "title": title,
                "path": str(file.relative_to(docs_dir))
            })

        # Sort with START_HERE.md first, then alphabetically
        def sort_key(item):
            if item['filename'] == 'START_HERE.md':
                return ('0', item['filename'])  # Ensure START_HERE comes first
            return ('1', item['filename'])

        md_files.sort(key=sort_key)

        return jsonify(md_files)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/docs/content/<filename>')
def api_docs_content(filename):
    """Get rendered HTML content from a markdown file."""
    try:
        # Security: sanitize filename to prevent directory traversal
        safe_filename = secure_filename(filename)

        # Ensure .md extension
        if not safe_filename.endswith('.md'):
            safe_filename += '.md'

        docs_dir = Path(__file__).parent / 'docs'
        file_path = docs_dir / safe_filename
        if not _public_guide(file_path):
            return jsonify({'error': 'Unknown guide'}), 404

        # Verify file exists and is within docs directory
        if not file_path.exists():
            return jsonify({"error": f"Documentation file '{filename}' not found"}), 404

        if not file_path.is_relative_to(docs_dir):
            return jsonify({"error": "Invalid file path"}), 403

        # Read and convert markdown to HTML
        with open(file_path, 'r', encoding='utf-8') as f:
            markdown_content = f.read()

        # Convert markdown to HTML with extras (tables, code blocks, etc.)
        html_content = markdown2.markdown(
            markdown_content,
            extras=[
                "fenced-code-blocks",
                "highlightjs-lang",  # Keep code text stable with optional Pygments installed.
                "tables",
                "code-friendly",
                "break-on-newline",
                "header-ids",
                "task_list"
            ]
        )

        return jsonify({
            "filename": safe_filename,
            "html": html_content
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _parse_timeout_to_seconds(timeout_value):
    """Convert RQ timeout strings like '1h'/'30m' to seconds."""
    if timeout_value is None:
        return None
    if isinstance(timeout_value, (int, float)):
        return int(timeout_value)
    if isinstance(timeout_value, str):
        try:
            return int(timeout_value)
        except ValueError:
            pass

        suffix = timeout_value[-1].lower()
        try:
            amount = float(timeout_value[:-1])
        except ValueError:
            return None

        if suffix == 'h':
            return int(amount * 3600)
        if suffix == 'm':
            return int(amount * 60)
        if suffix == 's':
            return int(amount)
    return None


def _parse_timestamp(ts):
    """Treat naive SQLite values as UTC and normalize explicit offsets."""
    if not ts:
        return None
    try:
        # SQLite stores as 'YYYY-MM-DD HH:MM:SS'
        ts_str = ts.replace(" ", "T")
        value = datetime.fromisoformat(ts_str)
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    except Exception:
        return None



# ===== Backtest Results API =====

def _enrich_score_metadata(row_dict):
    """Expose stored score provenance without silently recalculating another version."""
    raw_deal_breakers = row_dict.get("score_deal_breakers_json")
    if raw_deal_breakers:
        try:
            deal_breakers = json.loads(raw_deal_breakers)
        except (TypeError, json.JSONDecodeError):
            deal_breakers = None
    else:
        # Historical v1 rows predate stored deal-breaker JSON. Recompute only
        # the legacy gates; never substitute v1 calculations for an active v2.
        deal_breakers = (
            StrategyScorer.calculate_score(row_dict).get("deal_breakers")
            if row_dict.get("scoring_version") in (None, "", "unknown", "v1.0")
            else None
        )
    row_dict["score_deal_breakers"] = deal_breakers
    raw_unavailable_reasons = row_dict.get("score_unavailable_reasons_json")
    if raw_unavailable_reasons:
        try:
            unavailable_reasons = json.loads(raw_unavailable_reasons)
        except (TypeError, json.JSONDecodeError):
            unavailable_reasons = []
    else:
        unavailable_reasons = []
    row_dict["score_unavailable_reasons"] = unavailable_reasons
    raw_strategy_metadata = row_dict.get("strategy_metadata_json")
    if raw_strategy_metadata:
        try:
            row_dict["strategy_metadata"] = json.loads(raw_strategy_metadata)
        except (TypeError, json.JSONDecodeError):
            row_dict["strategy_metadata"] = None
    else:
        row_dict["strategy_metadata"] = None
    for legacy_field in ("evaluation_role", "experiment_family", "trial_id"):
        row_dict.pop(legacy_field, None)
    row_dict["score_is_backtest_only"] = True
    row_dict["score_presentation"] = build_score_presentation(row_dict)
    return row_dict


def _annotate_ratios(rows):
    ids = [row["id"] for row in rows if row.get("id") and needs_ratio_check(row)]
    evidence = database.ratio_evidence(ids)
    for row in rows:
        notes = ratio_notes(row, evidence.get(row.get("id")))
        if notes:
            row["ratio_notes"] = notes


@app.route('/api/results')
def api_results():
    """Return one bounded, server-filtered page of backtest results."""
    try:
        filters = {
            "q": request.args.get("q", ""),
            "grades": request.args.getlist("grade") or request.args.get("grades", ""),
            "timeframe": request.args.get("timeframe", ""),
            "market_type": request.args.get("market_type", ""),
            "date_from": request.args.get("date_from", ""),
            "date_to": request.args.get("date_to", ""),
            "min_score": request.args.get("min_score"),
            "max_score": request.args.get("max_score"),
            "profitability": request.args.get("profitability", ""),
        }
        payload = result_cleanup.query_results(
            filters=filters,
            page=request.args.get("page", 1, type=int),
            per_page=request.args.get("per_page", 50, type=int),
            sort=request.args.get("sort", "run_date"),
            direction=request.args.get("direction", "desc"),
            favorites_only=request.args.get("favorites") == "1",
        )
        payload["results"] = [_enrich_score_metadata(row) for row in payload["results"]]
        _annotate_ratios(payload["results"])
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.put('/api/result/<int:result_id>/favorite')
def api_set_strategy_favorite(result_id):
    """Mark or unmark the strategy and timeframe of a backtest result."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("favorite"), bool):
        return jsonify({"error": "favorite must be a boolean"}), 400
    favorite = data["favorite"]
    key = database.set_strategy_favorite(result_id, favorite)
    if key is None:
        return jsonify({"error": "Strategy result not found"}), 404
    strategy_name, timeframe = key
    return jsonify({"strategy_name": strategy_name, "timeframe": timeframe, "favorite": favorite})


def _cleanup_request_filters(data):
    """Return the allowlisted cleanup filters from a JSON request."""
    source = data.get("filters") or {}
    return {
        key: source.get(key)
        for key in (
            "q", "grades", "timeframe", "market_type", "date_from", "date_to",
            "min_score", "max_score", "profitability",
        )
    }


@app.route('/api/results/cleanup/preview', methods=['POST'])
def api_results_cleanup_preview():
    """Persist the exact impact of a proposed result cleanup."""
    data = request.get_json(silent=True) or {}
    try:
        preview = result_cleanup.create_preview(
            result_ids=data.get("result_ids"),
            filters=_cleanup_request_filters(data),
            excluded_ids=data.get("excluded_ids"),
            retire_sources=bool(data.get("retire_sources", False)),
            initiated_by=request.remote_addr,
        )
        return jsonify(preview), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route('/api/results/selection/expand', methods=['POST'])
def api_results_selection_expand():
    """Expand explicit result IDs to every result for the same strategies."""
    data = request.get_json(silent=True) or {}
    try:
        selected = sorted({int(value) for value in data.get("result_ids", [])})
    except (TypeError, ValueError):
        return jsonify({"error": "result_ids must contain integers"}), 400
    if not selected:
        return jsonify({"error": "Select at least one result"}), 400
    connection = database.get_db_connection()
    try:
        placeholders = ",".join("?" for _ in selected)
        strategies = [row[0] for row in connection.execute(
            f"SELECT DISTINCT strategy_name FROM backtests WHERE id IN ({placeholders})", selected
        ).fetchall()]
        if not strategies:
            return jsonify({"error": "Selected results no longer exist"}), 404
        strategy_placeholders = ",".join("?" for _ in strategies)
        ids = [int(row[0]) for row in connection.execute(
            f"SELECT id FROM backtests WHERE strategy_name IN ({strategy_placeholders}) ORDER BY id",
            strategies,
        ).fetchall()]
        if len(ids) > result_cleanup.MAX_SELECTION_SIZE:
            return jsonify({"error": "Expanded selection exceeds the safety limit"}), 400
        return jsonify({"result_ids": ids, "strategies": strategies})
    finally:
        connection.close()


@app.route('/api/results/cleanup', methods=['POST'])
def api_results_cleanup_execute():
    """Execute one immutable cleanup preview after exact confirmation."""
    data = request.get_json(silent=True) or {}
    if not data.get("operation_id"):
        return jsonify({"error": "operation_id is required"}), 400
    try:
        result = result_cleanup.execute_cleanup(
            data["operation_id"], data.get("confirmation", ""), redis_conn
        )
        return jsonify(result)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except result_cleanup.CleanupConflict as exc:
        return jsonify({"error": str(exc)}), 409


@app.route('/api/results/cleanup/operations')
def api_results_cleanup_operations():
    """List recent cleanup operation summaries for Admin."""
    return jsonify({"operations": result_cleanup.list_operations()})


@app.route('/api/results/cleanup/operations/<operation_id>')
def api_results_cleanup_operation(operation_id):
    """Return one cleanup preview and manifest."""
    operation = result_cleanup.get_operation(operation_id)
    if not operation:
        return jsonify({"error": "Cleanup operation not found"}), 404
    return jsonify(operation)


@app.route('/api/results/cleanup/operations/<operation_id>/retry', methods=['POST'])
def api_retry_result_cleanup(operation_id):
    """Retry restart-safe filesystem work for a partial operation."""
    try:
        return jsonify(result_cleanup.retry_cleanup(operation_id))
    except result_cleanup.CleanupConflict as exc:
        return jsonify({"error": str(exc)}), 409


@app.route('/api/results/cleanup/operations/<operation_id>/recover', methods=['POST'])
def api_recover_result_cleanup(operation_id):
    """Reconcile and release an interrupted running cleanup operation."""
    try:
        return jsonify(result_cleanup.recover_interrupted_cleanup(operation_id))
    except result_cleanup.CleanupConflict as exc:
        return jsonify({"error": str(exc)}), 409


@app.route('/api/results/retired-sources')
def api_retired_sources():
    """List recoverably retired strategy sources."""
    return jsonify({"sources": result_cleanup.list_retired_sources()})


@app.route('/api/results/retired-sources/<int:retired_id>/restore', methods=['POST'])
def api_restore_retired_source(retired_id):
    """Restore one unchanged retired strategy source."""
    try:
        return jsonify(result_cleanup.restore_retired_source(retired_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except result_cleanup.CleanupConflict as exc:
        return jsonify({"error": str(exc)}), 409


def _page_bounds():
    page = min(1_000_000, max(1, request.args.get("mcp_page", 1, type=int)))
    size = min(50, max(1, request.args.get("per_page", 20, type=int)))
    return (page - 1) * size, size


def _page_response(rows, transform=dict, **metadata):
    offset, size = _page_bounds()
    return jsonify(**metadata, total=len(rows), items=[transform(row) for row in rows[offset:offset + size]])


@app.route('/api/league')
def api_strategy_league():
    """API endpoint to fetch the best timeframe per strategy."""
    min_score = request.args.get('min_score', type=float)
    results = database.get_best_timeframe_per_strategy(min_score=min_score)

    if "mcp_page" in request.args:
        return _page_response(results, _enrich_score_metadata)
    enriched = []
    for row in results:
        enriched.append(_enrich_score_metadata(row))

    _annotate_ratios(enriched)
    return jsonify(enriched)


@app.route('/api/league/export/markdown')
def api_league_export_markdown():
    """Export Strategy League table as markdown file."""
    from io import StringIO

    # Fetch league data
    results = database.get_best_timeframe_per_strategy()

    results = [dict(row) for row in results]
    _annotate_ratios(results)

    def ratio_text(row, key):
        if key in row.get("ratio_notes", {}) or row.get(key) is None:
            return "N/A"
        return f"{row[key]:.2f}"

    def percentage_text(row, key, scale=1):
        return "N/A" if row.get(key) is None else f"{row[key] * scale:.2f}%"

    # Build markdown content
    md = StringIO()
    md.write("# Strategy League Table\n\n")
    md.write("*Highest Overall per strategy, with stored score fallback when Overall is unavailable; scores do not establish future or live profitability.*\n\n")
    md.write(f"*Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n\n")

    # Table header
    md.write("| Rank | Strategy | TF | Overall | Score | Version | Trades | Win % | Profit % | Profit Factor | Drawdown % | Sharpe | Sortino | Calmar | CAGR | Expectancy R |\n")
    md.write("|------|----------|----|---------|-------|---------|--------|-------|----------|---------------|------------|--------|---------|--------|------|--------------|\n")

    # Table rows
    for rank, row in enumerate(results, 1):
        score_presentation = build_score_presentation(row)
        score_display = score_presentation["export_text"].replace("|", "\\|")

        md.write(f"| {rank} ")
        md.write(f"| {row.get('strategy_name', 'N/A')} ")
        md.write(f"| {row.get('timeframe', 'N/A')} ")
        overall = row.get("overall_score")
        md.write(f"| {overall:.2f} " if overall is not None else "| N/A ")
        md.write(f"| {score_display} ")
        md.write(f"| {row.get('scoring_version', 'unknown')} ")
        md.write(f"| {row.get('total_trades', 0)} ")
        md.write(f"| {percentage_text(row, 'winrate', 100)} ")
        md.write(f"| {percentage_text(row, 'profit_total_pct')} ")
        md.write(f"| {ratio_text(row, 'profit_factor')} ")
        md.write(f"| {percentage_text(row, 'max_drawdown_account', 100)} ")
        md.write(f"| {ratio_text(row, 'sharpe')} ")
        md.write(f"| {ratio_text(row, 'sortino')} ")
        md.write(f"| {ratio_text(row, 'calmar')} ")
        md.write(f"| {percentage_text(row, 'cagr', 100)} ")
        expectancy_r = row.get('score_expectancy_r')
        md.write(f"| {expectancy_r:.4f} " if expectancy_r is not None else "| N/A ")
        md.write("|\n")

    md.write("\n---\n\n")
    md.write("*Score and Overall are research measures. Neither is a live-trading recommendation.*\n")

    # Create response
    content = md.getvalue()
    filename = f"strategy-league-{datetime.now().strftime('%Y-%m-%d')}.md"

    from io import BytesIO
    bio = BytesIO(content.encode('utf-8'))
    bio.seek(0)

    return send_file(
        bio,
        mimetype='text/markdown',
        as_attachment=True,
        download_name=filename
    )


@app.route('/api/result/<int:result_id>')
def api_result_detail(result_id):
    """API endpoint to fetch a single backtest result by ID."""
    conn = database.get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return jsonify({"error": "Result not found"}), 404

    row_dict = dict(row)
    if request.args.get("mcp_detail") == "1":
        from mcp_finance import result_evidence
        from mcp_projection import RESULT_FIELDS

        summary = {k: row_dict[k] for k in RESULT_FIELDS.split() if k in row_dict}
        return jsonify({**summary, **result_evidence(row_dict)})
    return jsonify(_enrich_score_metadata(row_dict))


@app.route('/api/result/<int:result_id>/note', methods=['GET', 'PUT'])
def api_result_note(result_id):
    """Read or replace the personal Markdown note owned by a backtest result."""
    if request.method == 'GET':
        note = database.get_backtest_note(result_id)
        if note is None:
            return jsonify({"error": "Result not found"}), 404
        return jsonify({
            "result_id": result_id,
            "note": note,
            "rendered_html": render_note_markdown(note),
        })

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get('note'), str):
        return jsonify({"error": "JSON body must contain a string note"}), 400

    note = payload['note']
    if len(note) > MAX_BACKTEST_NOTE_LENGTH:
        return jsonify({
            "error": f"Note exceeds the {MAX_BACKTEST_NOTE_LENGTH} character limit"
        }), 413

    if not database.save_backtest_note(result_id, note):
        return jsonify({"error": "Result not found"}), 404
    return jsonify({
        "result_id": result_id,
        "note": note,
        "rendered_html": render_note_markdown(note),
        "saved": True,
    })


def _resolve_archived_file(stored_path, active_dir):
    """Resolve a stored archive path, falling back to this environment's archive dir."""
    file_path = Path(stored_path)
    active_dir_path = Path(active_dir).resolve()

    try:
        if file_path.exists() and file_path.resolve().is_relative_to(active_dir_path):
            return file_path
    except OSError:
        pass

    active_path = active_dir_path / file_path.name
    if active_path.exists():
        return active_path

    if file_path.exists():
        return file_path

    return file_path


@app.route('/api/result/<int:result_id>/json')
def api_result_json(result_id):
    """API endpoint to fetch the raw JSON file for a backtest result."""
    conn = database.get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT json_file_path, strategy_name FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return jsonify({"error": "Result not found"}), 404

    json_path = row['json_file_path']
    if not json_path:
        return jsonify({"error": "No JSON file associated with this result"}), 404

    file_path = _resolve_archived_file(json_path, CONFIG.trade_data_jsons_dir)
    if not file_path.exists():
        return jsonify({"error": f"JSON file not found at {json_path}"}), 404

    if request.args.get("selected") == "1":
        try:
            payload = json.loads(file_path.read_bytes())
            name = row["strategy_name"]
            strategy = extract_strategy_result(payload, name)
            summaries = [item for item in payload.get("strategy_comparison") or []
                         if isinstance(item, dict) and item.get("key") == name]
            if len(summaries) > 1:
                return jsonify(error="Duplicate strategy summaries"), 422
            return jsonify(strategy=strategy, ratio_notes=ratio_notes(strategy),
                           comparison=summaries[0] if summaries else None,
                           strategy_name=name)
        except (ValueError, TypeError, AttributeError):
            return jsonify(error="Invalid archive or missing selected strategy"), 422

    # Return file as download with original filename
    return send_file(
        file_path,
        mimetype='application/json',
        as_attachment=True,
        download_name=file_path.name
    )


@app.route('/api/result/<int:result_id>/strategy-file')
def api_result_strategy_file(result_id):
    """API endpoint to download the archived strategy file for a backtest result."""
    conn = database.get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT strategy_file_path FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return jsonify({"error": "Result not found"}), 404

    strategy_path = row['strategy_file_path']
    if not strategy_path:
        return jsonify({"error": "No strategy file associated with this result"}), 404

    file_path = _resolve_archived_file(strategy_path, CONFIG.strategy_and_config_dir)
    if not file_path.exists():
        return jsonify({"error": f"Strategy file not found at {strategy_path}"}), 404

    return send_file(
        file_path,
        mimetype='text/x-python',
        as_attachment=True,
        download_name=file_path.name
    )


@app.route('/api/result/<int:result_id>/validation')
def api_result_validation(result_id):
    """API endpoint to run robustness validation on a backtest result."""
    conn = database.get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT strategy_name, json_file_path FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()

    if row is None:
        return jsonify({"error": "Result not found"}), 404

    json_path = row["json_file_path"]
    if not json_path:
        return jsonify({"error": "No JSON file associated with this result"}), 404

    file_path = Path(json_path)
    if not file_path.exists():
        return jsonify({"error": f"JSON file not found at {json_path}"}), 404

    try:
        with file_path.open() as f:
            payload = json.load(f)
    except Exception as exc:
        return jsonify({"error": f"Failed to read JSON: {exc}"}), 500

    try:
        strategy_name = row["strategy_name"]
        strategy_result = extract_strategy_result(payload, strategy_name)
        result = validation.run_all(strategy_result, config=None)
        result.update({"result_id": result_id, "strategy": strategy_name})
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error": f"Validation failed: {exc}"}), 500


def _send_markdown(content, filename):
    return send_file(
        BytesIO(content.encode("utf-8")), as_attachment=True,
        download_name=filename, mimetype="text/markdown",
    )


@app.get('/api/result/<int:result_id>/export-markdown')
def api_export_result_markdown(result_id):
    """Export a saved report and its period analysis as Markdown."""
    result = database.get_backtest(result_id)
    if result is None:
        return jsonify({"error": "Result not found"}), 404
    strategy = _comparison_strategy(result)
    periods = _result_period_performance(strategy)
    return _send_markdown(
        period_markdown(result, build_comparison([result], [strategy]), periods)
        + "\n\n## V3 research preview\n\n" + "\n\n".join(preview_lines(strategy)) + "\n",
        f"backtest-{result_id}.md",
    )


@app.route('/api/result/<int:result_id>/export-word')
def api_export_word(result_id):
    """Export backtest report to Word document."""
    try:
        # Get database row
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backtests WHERE id = ?", (result_id,))
        db_row = cursor.fetchone()
        conn.close()

        if db_row is None:
            return jsonify({"error": "Result not found"}), 404

        # Load strategy JSON data
        json_path = db_row["json_file_path"]
        if not json_path:
            return jsonify({"error": "No JSON file associated with this result"}), 404

        file_path = Path(json_path)
        if not file_path.exists():
            return jsonify({"error": f"JSON file not found at {json_path}"}), 404

        with file_path.open() as f:
            strategy_data = json.load(f)

        try:
            extract_strategy_result(strategy_data, db_row["strategy_name"])
        except ValueError:
            return jsonify(error="Missing selected strategy"), 422

        # Load validation data
        strategy_result = _comparison_strategy(db_row, strategy_data)
        try:
            validation_data = validation.run_all(
                extract_strategy_result(strategy_data, db_row["strategy_name"]), config=None
            )
        except Exception as e:
            print(f"Warning: Could not load validation data: {e}")
            validation_data = None

        # Try to load AI analysis data (if available)
        ai_analysis_data = None
        try:
            from analysis_service import CostOptimizer, get_persisted_analysis
            cache_key, provenance, _ = CostOptimizer.build_cache_context(dict(db_row))
            ai_analysis_data = CostOptimizer.get_cached_analysis(cache_key, provenance)
            if not ai_analysis_data:
                ai_analysis_data = get_persisted_analysis(dict(db_row), provenance)
            if ai_analysis_data:
                print(f"Including AI analysis in export for result {result_id}")
            else:
                print(f"No AI analysis found for result {result_id}, skipping AI section")
        except Exception as e:
            print(f"Warning: Could not load AI analysis data: {e}")
            ai_analysis_data = None

        # Generate Word document
        output_filename = f"{db_row['strategy_name']}_{db_row['timeframe']}_report.docx"
        output_path = Path(CONFIG.db_dir) / 'exports' / output_filename

        # Ensure temp directory exists
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Generate report
        report_export.export_strategy_report(
            result_id=result_id,
            strategy_data=strategy_data,
            validation_data=validation_data,
            db_row=dict(db_row),
            output_path=str(output_path),
            ai_analysis_data=ai_analysis_data,
            period_analysis=_result_period_performance(strategy_result),
        )

        # Send file
        return send_file(
            output_path,
            mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            as_attachment=True,
            download_name=output_filename
        )

    except Exception as exc:
        print(f"Export error: {exc}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"Export failed: {str(exc)}"}), 500


@app.route("/api/admin/discord", methods=["GET", "POST", "DELETE"])
def discord_settings():
    """Manage a write-only credential behind the web administration guard."""
    try:
        if request.method == "POST":
            request.max_content_length = 2048
            data = request.get_json(silent=True)
            if data is None:
                return jsonify(error="Expected Discord settings."), 400
            discord_sender.save(data)
        elif request.method == "DELETE":
            discord_sender.save(None)
        response = jsonify(discord_sender.status())
        response.headers["Cache-Control"] = "no-store"
        return response
    except ValueError:
        return jsonify(error="Check the Discord webhook URL and settings."), 400
    except OSError:
        return jsonify(error="Discord settings unavailable."), 503


def _deliver_discord(message, title):
    if not discord_sender.send_to_discord(message, title):
        return jsonify(success=False, error="Delivery failed. Check the webhook and channel permissions."), 502
    return jsonify(success=True, message="Message sent to Discord.")


@app.post("/api/admin/discord/test")
def test_discord_delivery():
    """Send only a fixed test message, with no backtest or system details."""
    try:
        if not discord_sender.status()["enabled"]:
            return jsonify(error="Save and enable the webhook first."), 403
        return _deliver_discord("StratScorer test message", "StratScorer integration test")
    except (ValueError, OSError):
        return jsonify(error="Discord settings unavailable."), 503


@app.post("/api/result/<int:result_id>/send-discord")
def api_send_result_to_discord(result_id):
    """Send a selected report using the same policy as the admin test."""
    try:
        if not discord_sender.status()["enabled"]:
            return jsonify(success=False, error="Enable Discord in Admin settings first."), 403
        row = database.get_backtest(result_id)
        if not row:
            return jsonify(success=False, error="Result not found"), 404
        message = discord_sender.format_backtest_result_for_discord(dict(row))
        return _deliver_discord(message, f"{row['strategy_name']} ({row['timeframe']}) - Results")
    except (ValueError, OSError):
        return jsonify(success=False, error="Discord settings unavailable."), 503


# ===== Strategy Management API =====

def _save_strategy_upload(file, allow_overwrite=False):
    """Validate and save one uploaded strategy file."""
    original_filename = file.filename or ""
    if not original_filename:
        return {"success": False, "status": "invalid", "filename": original_filename, "error": "No file selected"}

    if not original_filename.endswith('.py'):
        return {"success": False, "status": "invalid", "filename": original_filename, "error": "Only .py files are allowed"}

    filename = secure_filename(original_filename)
    if not filename:
        return {"success": False, "status": "invalid", "filename": original_filename, "error": "Invalid filename"}

    try:
        content = file.read().decode('utf-8')
    except UnicodeDecodeError:
        return {"success": False, "status": "invalid", "filename": filename, "error": "File must be valid UTF-8 text"}

    if 'class ' not in content:
        return {"success": False, "status": "invalid", "filename": filename, "error": "File must contain a strategy class definition"}

    strategies_dir = Path(CONFIG.strategies_dir)
    strategies_dir.mkdir(parents=True, exist_ok=True)
    target_path = strategies_dir / filename

    if target_path.exists() and not allow_overwrite:
        class_name = main.get_class_name_from_file(target_path)
        return {
            "success": False,
            "status": "duplicate",
            "filename": filename,
            "class_name": class_name,
            "error": f"Strategy '{filename}' already exists"
        }

    previous_content = target_path.read_bytes() if target_path.exists() else None
    target_path.write_text(content, encoding='utf-8')
    try:
        manifest = resolve_strategy(filename)
    except StrategyResolutionError as exc:
        if previous_content is None:
            target_path.unlink(missing_ok=True)
        else:
            target_path.write_bytes(previous_content)
        app.logger.warning(
            "Strategy upload validation failed for %s. Rollback %s the file.",
            filename,
            "removed" if previous_content is None else "restored",
        )
        return {
            "success": False,
            "status": "invalid",
            "filename": filename,
            "error": str(exc),
        }

    class_name = manifest["strategy_name"]
    print(f"Strategy uploaded: {filename} (class: {class_name})")

    return {
        "success": True,
        "status": "uploaded",
        "filename": filename,
        "class_name": class_name,
        "path": str(target_path),
        "strategy_source_hash": manifest["strategy_source_hash"],
        "resolver_version": manifest["resolver_version"],
        "warning": None,
        "message": f"Strategy '{filename}' uploaded successfully!"
    }


@app.route('/api/strategies')
def api_strategies():
    """Search cached strategy previews while preserving the legacy list shape."""
    try:
        if not Path(CONFIG.strategies_dir).exists():
            return jsonify({"error": f"Strategies directory not found: {CONFIG.strategies_dir}"}), 500
        query = request.args.get('q', '').strip().lower()
        requested_limit = request.args.get('limit', type=int)
        limit = min(max(requested_limit or 50, 1), 100)
        inventory = get_strategy_inventory()
        if query:
            inventory = [
                item for item in inventory
                if query in str(item['name']).lower()
                or query in str(item['filename']).lower()
            ]
        if requested_limit is not None or query:
            inventory = inventory[:limit]
        return jsonify([
            {
                "name": item["name"], "filename": item["filename"], "path": item["path"],
                "selectable": item.get("selectable", True),
                "availability_status": item.get("availability_status", "available"),
                "availability_reason": item.get("availability_reason"),
                "conflicting_files": item.get("conflicting_files", []),
            }
            for item in inventory
        ])

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategies/upload', methods=['POST'])
def api_upload_strategy():
    """Upload a new strategy file."""
    try:
        if 'file' not in request.files:
            return jsonify({"error": "No file uploaded"}), 400

        result = _save_strategy_upload(request.files['file'])
        if not result["success"]:
            status_code = 409 if result["status"] == "duplicate" else 400
            return jsonify({"error": result["error"], **result}), status_code

        return jsonify(result)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategies/upload-batch', methods=['POST'])
def api_upload_strategies_batch():
    """Upload multiple strategy files, reporting failures per file."""
    try:
        files = request.files.getlist('files') or request.files.getlist('file')
        allow_overwrite = str(request.form.get('overwrite', '')).lower() in ('1', 'true', 'yes')

        if not files:
            return jsonify({"error": "No files uploaded"}), 400

        results = []
        for file in files:
            try:
                results.append(_save_strategy_upload(file, allow_overwrite=allow_overwrite))
            except Exception as exc:
                results.append({
                    "success": False,
                    "status": "error",
                    "filename": file.filename,
                    "error": str(exc)
                })

        uploaded = [item for item in results if item.get("success")]
        failed = [item for item in results if not item.get("success")]

        return jsonify({
            "success": True,
            "total": len(results),
            "uploaded_count": len(uploaded),
            "failed_count": len(failed),
            "results": results
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategies/coverage')
def api_strategies_coverage():
    """Return bounded, filterable strategy coverage with global summary counts."""
    try:
        page = max(request.args.get('page', 1, type=int), 1)
        per_page = min(max(request.args.get('per_page', 50, type=int), 1), 200)
        status = request.args.get('status', 'all')
        if status not in {'all', 'succeeded', 'failed', 'in_progress', 'not_tested', 'missing'}:
            return jsonify({"error": "Invalid coverage status"}), 400
        direction = request.args.get('direction', 'asc')
        if direction not in {'asc', 'desc'}:
            return jsonify({"error": "Invalid sort direction"}), 400
        sort = request.args.get('sort', 'name')
        if sort not in SORT_KEYS:
            return jsonify({"error": "Invalid coverage sort"}), 400
        payload = query_coverage(
            get_strategy_inventory(),
            query=request.args.get('q', ''),
            status=status,
            sort=sort,
            direction=direction,
            page=page,
            per_page=per_page,
        )
        return jsonify(payload)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategies/coverage/names')
def api_strategy_coverage_names():
    """Return explicit strategy names for an operator-triggered batch selection."""
    try:
        status = request.args.get('status', 'not_tested')
        if status not in {'succeeded', 'failed', 'in_progress', 'not_tested'}:
            return jsonify({"error": "Invalid coverage status"}), 400
        names = coverage_names(get_strategy_inventory(), status)
        return jsonify({"status": status, "names": names, "total": len(names)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/config/overview')
def api_config_overview():
    """Get an overview of current configuration settings."""
    try:
        config_data = {
            "backtest_timerange": web_settings.current(CONFIG)["bt_tr"],
            "crypto_exchange": getattr(CONFIG, "crypto_exch", "Not configured"),
            "spot_config": getattr(CONFIG, "spot_cfg", "Not configured"),
            "futures_config": getattr(CONFIG, "futures_cfg", "Not configured"),
            "spot_details": {},
            "futures_details": {}
        }
        
        # Parse spot config file
        spot_cfg_path = getattr(CONFIG, "spot_cfg", None)
        if spot_cfg_path and os.path.exists(spot_cfg_path):
            try:
                spot_data = parse_json_config(spot_cfg_path)
                config_data["spot_details"] = {
                    "pair_whitelist": spot_data.get("exchange", {}).get("pair_whitelist", []),
                    "dry_run_wallet": spot_data.get("dry_run_wallet", "Not configured"),
                    "stake_amount": spot_data.get("stake_amount", "Not configured"),
                    "max_open_trades": spot_data.get("max_open_trades", "Not configured"),
                    "stake_currency": spot_data.get("stake_currency", "Not configured"),
                    "trading_mode": spot_data.get("trading_mode", "Not configured")
                }
            except Exception as e:
                config_data["spot_details"] = {"error": str(e)}
        else:
            config_data["spot_details"] = {"error": "File not found"}
        
        # Parse futures config file
        futures_cfg_path = getattr(CONFIG, "futures_cfg", None)
        if futures_cfg_path and os.path.exists(futures_cfg_path):
            try:
                futures_data = parse_json_config(futures_cfg_path)
                config_data["futures_details"] = {
                    "pair_whitelist": futures_data.get("exchange", {}).get("pair_whitelist", []),
                    "dry_run_wallet": futures_data.get("dry_run_wallet", "Not configured"),
                    "stake_amount": futures_data.get("stake_amount", "Not configured"),
                    "max_open_trades": futures_data.get("max_open_trades", "Not configured"),
                    "stake_currency": futures_data.get("stake_currency", "Not configured"),
                    "trading_mode": futures_data.get("trading_mode", "Not configured")
                }
            except Exception as e:
                config_data["futures_details"] = {"error": str(e)}
        else:
            config_data["futures_details"] = {"error": "File not found"}
        
        return jsonify(config_data)
    
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/check', methods=['POST'])
def api_check_backtest():
    """Check cached inventory/history before authoritative queue admission."""
    try:
        data = request.get_json() or {}
        strategy_name = data.get('strategy')
        timeframes = data.get('timeframes') or []

        if not strategy_name:
            return jsonify({"error": "Strategy name is required"}), 400

        strategy_preview = find_strategy_inventory(strategy_name)
        if strategy_preview is None:
            return jsonify({
                "error": f"Strategy not found in the local inventory: {strategy_name}",
                "code": "strategy_resolution_failed",
            }), 400
        if not strategy_preview.get("selectable", True):
            return jsonify({
                "error": strategy_preview.get("availability_reason") or "Strategy is not selectable",
                "code": strategy_preview.get("availability_status") or "strategy_unavailable",
                "conflicting_files": strategy_preview.get("conflicting_files", []),
            }), 409
        strategy_name = strategy_preview["coverage_name"]

        existing = database.find_backtests(strategy_name, timeframes)
        existing_slim = [
            {
                "id": row["id"],
                "timeframe": row["timeframe"],
                "run_date": row["run_date"],
                "profit_total_pct": row["profit_total_pct"],
                "score_grade": row["score_grade"],
            }
            for row in existing
        ]

        return jsonify({
            "strategy": strategy_name,
            "timeframes": timeframes,
            "existing_count": len(existing_slim),
            "existing": existing_slim
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== Backtest Job Control API =====

@app.route('/api/backtest/start', methods=['POST'])
def api_start_backtest():
    """Start a new backtest job."""
    return _start_run(request.get_json(silent=True) or {})


def _start_run(data):
    try:

        if not data:
            return jsonify({"error": "No data provided"}), 400

        strategy_name = data.get('strategy')
        timeframes = data.get('timeframes')  # List of timeframes
        
        # Backward compatibility for single timeframe
        if not timeframes and data.get('timeframe'):
            timeframes = [data.get('timeframe')]

        if not strategy_name:
            return jsonify({"error": "Strategy name is required"}), 400

        try:
            strategy_metadata = resolve_strategy(strategy_name)
            strategy_name = strategy_metadata["strategy_name"]
        except StrategyResolutionError as exc:
            return jsonify({"error": str(exc), "code": "strategy_resolution_failed"}), 400
        automatic_group = f"source:{strategy_metadata['strategy_source_hash']}"

        # Check existing results for this strategy/timeframe set
        timeframes_list = timeframes or []
        mode = data.get('mode', 'add')

        if mode not in ('add', 'overwrite', 'cancel'):
            return jsonify({"error": "Invalid mode"}), 400

        # Determine which prior results to consider based on mode
        if mode == 'overwrite':
            # Overwrite clears all timeframes for this strategy
            existing_results = database.find_backtests(strategy_name)
        else:
            existing_results = database.find_backtests(strategy_name, timeframes_list)

        if existing_results and mode == 'cancel':
            return jsonify({
                "success": False,
                "warning": "Existing backtests found; user cancelled",
                "existing_count": len(existing_results)
            }), 409

        replacement_result_ids = []
        replacement_job_ids = []
        if mode == 'overwrite':
            if 'confirmed_result_ids' in data:
                confirmed = data['confirmed_result_ids']
                if (not isinstance(confirmed, list) or not confirmed
                        or any(type(value) is not int for value in confirmed)):
                    return jsonify(error="Invalid replacement confirmation"), 400
                if sorted(confirmed) != sorted(row['id'] for row in existing_results):
                    return jsonify(error="Saved results changed. Run again to review the new selection."), 409
            prior_jobs = database.find_jobs_by_strategy(strategy_name)
            active_jobs = [
                job['id'] for job in prior_jobs
                if job['status'] in ('queued', 'started')
            ]
            if active_jobs:
                return jsonify({
                    "error": (
                        "Cannot overwrite while an older backtest for this strategy "
                        "is queued or running. Cancel it or wait for it to finish."
                    ),
                    "active_job_ids": active_jobs,
                }), 409
            replacement_result_ids = [row['id'] for row in existing_results]
            result_job_ids = {
                row['job_id'] for row in existing_results if row['job_id']
            }
            replacement_job_ids = [
                job['id'] for job in prior_jobs
                if job['id'] in result_job_ids
                or job['result_id'] in replacement_result_ids
            ]

        # Enqueue the backtest task
        from tasks import run_backtest_task
        strategy_metadata = dict(strategy_metadata, backtest_settings=web_settings.current(CONFIG))
        job_id = str(uuid.uuid4())
        timeframe_str = ",".join(timeframes) if timeframes else "All"
        database.create_job(
            job_id,
            strategy_name,
            timeframe_str,
            strategy_metadata=strategy_metadata,
            experiment_family=automatic_group,
        )
        try:
            job = task_queue.enqueue(
                run_backtest_task,
                strategy_name,
                timeframes=timeframes,  # Pass list of timeframes
                strategy_metadata=strategy_metadata,
                replace_result_ids=replacement_result_ids,
                replace_job_ids=replacement_job_ids,
                job_id=job_id,
                job_timeout=JOB_TIMEOUT,  # 1 hour timeout by default
                result_ttl=86400   # Keep results for 24 hours
            )
        except Exception:
            database.delete_job(job_id)
            raise

        return jsonify({
            "success": True,
            "job_id": job.id,
            "strategy": strategy_name,
            "strategy_metadata": strategy_metadata,
            "timeframes": timeframes,
            "status": "queued",
            "replacement_result_ids": replacement_result_ids,
            "replacement_job_ids": replacement_job_ids,
            "message": (
                "Replacement backtest queued; existing results remain available "
                "until every requested timeframe succeeds"
                if mode == 'overwrite' and replacement_result_ids
                else "Backtest job queued successfully"
            )
        })

    except database.CleanupLockedError as e:
        return jsonify({"error": str(e), "code": "result_cleanup_in_progress"}), 409
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _batch_to_dict(batch):
    data = dict(batch)
    data["progress_count"] = sum(
        data.get(key) or 0
        for key in ("completed_count", "failed_count", "cut_off_count", "aborted_count")
    )
    return data


def _batch_item_to_dict(item):
    data = dict(item)
    result_ids = data.get("result_ids")
    if result_ids:
        data["result_ids"] = [int(value) for value in result_ids.split(",") if value]
    else:
        data["result_ids"] = []
    data["results"] = []
    for result_id in data["result_ids"]:
        result = database.get_backtest(result_id)
        data["results"].append({
            "id": result_id,
            "timeframe": result["timeframe"] if result else None,
        })
    return data


def _rq_batch_job_status(job_id):
    """Return the current Redis/RQ status for a batch job."""
    try:
        job = Job.fetch(job_id, connection=redis_conn)
    except NoSuchJobError:
        return 'missing'
    status = job.get_status(refresh=True)
    return getattr(status, 'value', str(status))


def _backtest_queue_snapshot(job_id=None):
    """Read the current FIFO position and worker activity from RQ."""
    try:
        workers = Worker.all(queue=task_queue)
        running = [worker.get_current_job_id() for worker in workers]
        return {
            "depth": task_queue.count,
            "worker_count": len(workers),
            "running_job_ids": [job for job in running if job],
            "position": task_queue.get_job_position(job_id) if job_id else None,
        }
    except Exception:
        return {}


def _batch_age_seconds(batch):
    timestamp = _parse_timestamp(batch['started_at'] or batch['created_at'])
    if timestamp is None:
        return None
    now = datetime.now(timezone.utc)
    return max(0, int((now - timestamp).total_seconds()))


def _find_stale_batches():
    """Find safely reconcilable stale batches without mutating state."""
    candidates = []
    rows = database.get_batch_reconciliation_candidates()
    active_parent_rows = [
        row for row in rows if row['status'] in database.ACTIVE_BATCH_STATUSES
    ]
    if active_parent_rows:
        # A failed Redis check must fail closed: absence cannot be established.
        redis_conn.ping()

    for row in rows:
        age_seconds = _batch_age_seconds(row)
        rq_job_id = row['rq_job_id'] or row['id']
        if row['status'] not in database.ACTIVE_BATCH_STATUSES:
            rq_status = 'not_applicable'
            reason = 'Terminal batch contains unfinished item statuses'
        else:
            rq_status = _rq_batch_job_status(rq_job_id)
            if rq_status in ACTIVE_RQ_JOB_STATUSES:
                continue
            if row["status"] == "enqueue_unknown" and rq_status not in {
                "missing", "failed", "stopped", "canceled", "finished"
            }:
                continue
            # A finished orchestrator can still have queued or running children.
            if any(item["rq_job_id"] and item["status"] in ("queued", "started", "running")
                   and _rq_batch_job_status(item["rq_job_id"]) in ACTIVE_RQ_JOB_STATUSES
                   for item in database.get_batch_items(row["id"])):
                continue
            if age_seconds is None or age_seconds < STALE_BATCH_MIN_AGE_SECONDS:
                continue
            reason = f"Database status is {row['status']} but RQ job is {rq_status}"
        candidates.append({
            "id": row['id'],
            "status": row['status'],
            "rq_job_id": rq_job_id,
            "rq_status": rq_status,
            "created_at": row['created_at'],
            "started_at": row['started_at'],
            "age_seconds": age_seconds,
            "total_count": row['total_count'] or 0,
            "completed_items": row['completed_items'] or 0,
            "failed_items": row['failed_items'] or 0,
            "unfinished_items": row['unfinished_count'] or 0,
            "reason": reason,
        })
    return candidates


@app.route('/api/admin/stale-batches')
def api_admin_stale_batches():
    """Preview stale or internally inconsistent batches for Admin recovery."""
    try:
        candidates = _find_stale_batches()
        return jsonify({
            "batches": candidates,
            "count": len(candidates),
            "minimum_age_seconds": STALE_BATCH_MIN_AGE_SECONDS,
        })
    except Exception as exc:
        return jsonify({
            "error": f"Unable to verify Redis/RQ batch state: {exc}",
            "code": "stale_batch_scan_unavailable",
        }), 503


@app.route('/api/admin/stale-batches/<batch_id>/reconcile', methods=['POST'])
def api_admin_reconcile_stale_batch(batch_id):
    """Atomically abort unfinished items for one re-verified stale batch."""
    try:
        candidate = next(
            (item for item in _find_stale_batches() if item['id'] == batch_id), None
        )
        if candidate is None:
            return jsonify({
                "error": "Batch is not currently stale; no changes were made",
                "code": "batch_not_stale",
            }), 409
        if candidate["status"] == "enqueue_unknown":
            status = database.resolve_batch_enqueue(batch_id, False)
            if status != "failed":
                return jsonify({"error": "Batch state changed. Refresh and retry."}), 409
            return jsonify({"success": True, "status": status, "batch_id": batch_id,
                            "failed_items": candidate["unfinished_items"]})
        outcome = database.abort_batch_atomically(
            batch_id,
            reason="Stale batch reconciled by Admin",
        )
        return jsonify({"success": True, **outcome})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route('/api/backtest/start-batch', methods=['POST'])
def api_start_backtest_batch():
    """Queue inventory-checked strategies for independent worker validation."""
    return _start_batch(request.get_json(silent=True) or {})


def _start_batch(data):
    try:
        strategies = data.get('strategies') or []
        timeframes = data.get('timeframes') or []
        mode = data.get('mode', 'add')

        if not isinstance(strategies, list):
            return jsonify({"error": "strategies must be a list"}), 400

        requested_strategies = []
        seen = set()
        for strategy in data.get('strategies') or []:
            try:
                strategy_name = validate_strategy_input(strategy)
            except StrategyResolutionError as exc:
                return jsonify({"error": str(exc), "code": "strategy_resolution_failed"}), 400
            if strategy_name not in seen:
                requested_strategies.append(strategy_name)
                seen.add(strategy_name)

        if not requested_strategies:
            return jsonify({"error": "At least one strategy is required"}), 400

        if mode not in ('add', 'skip_existing'):
            return jsonify({"error": "Invalid batch mode"}), 400

        inventory_rows = get_strategy_inventory()
        inventory_by_file = {}
        inventory_by_identifier = {}
        for row in inventory_rows:
            for key in (row.get("filename"), row.get("path")):
                if key:
                    inventory_by_file.setdefault(str(key), row)
            for key in (row.get("name"), row.get("class_name"), row.get("coverage_name")):
                if key:
                    inventory_by_identifier.setdefault(str(key), row)

        strategies = []
        rejected = []
        seen = set()
        for requested_strategy in requested_strategies:
            preview = (
                inventory_by_file.get(Path(requested_strategy).name)
                or inventory_by_identifier.get(requested_strategy)
            )
            if preview is None:
                rejected.append({
                    "strategy": requested_strategy,
                    "code": "strategy_not_found",
                    "error": "Strategy is not present in the inventory",
                })
                continue
            if not preview.get("selectable", True):
                rejected.append({
                    "strategy": requested_strategy,
                    "code": preview.get("availability_status") or "strategy_unavailable",
                    "error": preview.get("availability_reason") or "Strategy is not selectable",
                    "conflicting_files": preview.get("conflicting_files", []),
                })
                continue
            strategy_name = str(
                (preview or {}).get("coverage_name") or requested_strategy
            )
            if strategy_name not in seen:
                strategies.append(strategy_name)
                seen.add(strategy_name)

        if rejected:
            return jsonify({
                "error": "One or more strategies cannot be queued",
                "code": "batch_strategy_rejected",
                "rejected": rejected,
            }), 409

        skipped_existing = []
        if mode == 'skip_existing':
            runnable = []
            for strategy_name in strategies:
                if database.find_backtests(strategy_name, timeframes):
                    skipped_existing.append(strategy_name)
                else:
                    runnable.append(strategy_name)
            strategies = runnable

        if not strategies:
            return jsonify({
                "success": False,
                "error": "No strategies left to run after filtering",
                "skipped_existing": skipped_existing
            }), 400

        batch_id = data.get("batch_id", f"batch-{uuid.uuid4().hex}")
        if not isinstance(batch_id, str) or not re.fullmatch(r"batch-[a-f0-9]{12,32}", batch_id):
            return jsonify({"error": "Invalid batch ID"}), 400

        from tasks import run_backtest_batch_task
        snapshot = web_settings.current(CONFIG)
        created = database.create_batch(
            batch_id, strategies, timeframes=timeframes, mode=mode,
            rq_job_id=batch_id, submitting=True,
            strategy_metadata_map={name: {"backtest_settings": snapshot} for name in strategies},
        )
        if created is False:
            existing = database.get_batch(batch_id)
            items = database.get_batch_items(batch_id)
            if (existing["timeframes"] != (",".join(timeframes) or "All")
                    or existing["mode"] != mode
                    or [item["strategy_name"] for item in items] != strategies):
                return jsonify({"error": "Batch ID already used for another request"}), 409
            status = existing["status"]
        else:
            try:
                task_queue.enqueue(
                    run_backtest_batch_task, batch_id, strategies,
                    timeframes=timeframes, mode=mode, job_id=batch_id,
                    job_timeout=BATCH_JOB_TIMEOUT, result_ttl=86400,
                )
            except Exception:
                # A lost acknowledgement can follow a successful Redis write.
                try:
                    rq_status = _rq_batch_job_status(batch_id)
                except Exception:
                    rq_status = None
                if rq_status in ACTIVE_RQ_JOB_STATUSES:
                    status = database.resolve_batch_enqueue(batch_id, True)
                elif rq_status in {"missing", "failed", "stopped", "canceled", "finished"}:
                    status = database.resolve_batch_enqueue(batch_id, False)
                else:
                    status = database.get_batch(batch_id)["status"]
            else:
                status = database.resolve_batch_enqueue(batch_id, True)

        response = {
            "batch_id": batch_id, "job_id": batch_id, "strategies": strategies,
            "timeframes": timeframes, "skipped_existing": skipped_existing, "status": status,
        }
        if status == "enqueue_unknown":
            return jsonify(**response, success=False, code="enqueue_unknown",
                           error="Queue confirmation unavailable. Check this batch before retrying."), 503
        if status in {"failed", "aborted", "cut_off"}:
            return jsonify(**response, success=False, code="batch_not_active",
                           error="Batch did not start or has stopped. Check batch details."), 503
        return jsonify(**response, success=True, message=f"Batch status: {status}")

    except database.CleanupLockedError as e:
        return jsonify({"error": str(e), "code": "result_cleanup_in_progress"}), 409
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/batch/<batch_id>')
def api_batch_status(batch_id):
    """Get a batch and its per-strategy item statuses."""
    try:
        batch = database.get_batch(batch_id)
        if not batch:
            return jsonify({"error": "Batch not found"}), 404

        items = [_batch_item_to_dict(item) for item in database.get_batch_items(batch_id)]
        timeframes = batch["timeframes"].split(",") if batch["timeframes"] != "All" else None
        queue = _backtest_queue_snapshot()
        planned = completed = timed_out = 0
        seconds_per_backtest = []
        active_counts = {"queued": 0, "running": 0, "failed": 0}
        for item in items:
            if batch["status"] == "enqueue_unknown" and item["status"] == "pending":
                item["status"] = "enqueue_unknown"
            metadata = json.loads(item.get("strategy_metadata_json") or "{}")
            defaults = metadata.get("backtest_settings", {}).get("bt_tf", CONFIG.bt_tf)
            item["planned_timeframes"] = (
                [metadata["timeframe"]] if metadata.get("has_informative") else (timeframes or defaults)
            )
            item["completed_timeframes"] = sorted({
                result["timeframe"] for result in item["results"] if result["timeframe"]
            })
            planned += len(item["planned_timeframes"])
            completed += len(item["completed_timeframes"])
            timed_out += item["terminal_reason_code"] == "rq_job_timeout"
            left = len(set(item["planned_timeframes"]) - set(item["completed_timeframes"]))
            if item["status"] in ("pending", "queued"):
                active_counts["queued"] += left
            elif item["status"] in ("started", "running") and left:
                active_counts["running"] += 1
                active_counts["queued"] += left - 1
            elif item["status"] in ("failed", "cut_off") and left:
                active_counts["failed"] += 1
            elif item["status"] == "completed" and item["completed_timeframes"]:
                started = _parse_timestamp(item["started_at"])
                ended = _parse_timestamp(item["completed_at"])
                if started and ended and ended > started:
                    seconds_per_backtest.append((ended - started).total_seconds() / len(item["completed_timeframes"]))
            if not item["rq_job_id"] or item["status"] in ("pending", "queued"):
                continue
            try:
                rq_job = Job.fetch(item["rq_job_id"], connection=redis_conn)
                progress = rq_job.meta.get("backtest_progress", {})
                item.update({
                    "current_timeframe": progress.get("timeframe") if item["status"] in ("started", "running") else None,
                    "timeframe_started": progress.get("timeframe_started"),
                    "timeout_seconds": _parse_timeout_to_seconds(rq_job.timeout),
                    "process": read_process_status(CONFIG.logs_dir, rq_job.meta.get("process_record"), item["rq_job_id"]),
                })
            except Exception:
                pass
            log = Path(CONFIG.logs_dir) / f"{item['rq_job_id']}.log"
            try:
                item["last_activity"] = datetime.fromtimestamp(log.stat().st_mtime).isoformat()
            except FileNotFoundError:
                pass
        work_units = {"completed": completed, "total": planned, "timed_out_items": timed_out, **active_counts}
        remaining = active_counts["queued"] + active_counts["running"]
        if len(seconds_per_backtest) >= 3 and remaining and queue.get("worker_count"):
            work_units["estimated_remaining_seconds"] = [
                round(rate * remaining / queue["worker_count"])
                for rate in (min(seconds_per_backtest), max(seconds_per_backtest))
            ]
        return jsonify({
            "batch": _batch_to_dict(batch),
            "items": items,
            "work_units": work_units,
            "queue": queue,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.post('/api/backtest/batch/<batch_id>/items/<int:item_id>/retry')
def api_retry_batch_item(batch_id, item_id):
    """Retry incomplete timeframes for one failed item."""
    batch = database.get_batch(batch_id)
    item = database.get_batch_item(item_id)
    if not batch or not item or item["batch_id"] != batch_id:
        return jsonify({"error": "Batch item not found"}), 404
    try:
        from tasks import run_backtest_batch_item_task

        job_id = f"{batch_id}-item-{item_id}-retry-{uuid.uuid4().hex[:8]}"
        timeframes = None if batch["timeframes"] == "All" else batch["timeframes"].split(",")

        def enqueue():
            task_queue.enqueue(
                run_backtest_batch_item_task, batch_id, item_id, timeframes=timeframes,
                strategy_metadata=json.loads(item["strategy_metadata_json"] or "{}"),
                job_id=job_id, job_timeout=BATCH_ITEM_JOB_TIMEOUT, result_ttl=86400,
            )

        if not database.retry_batch_item(batch_id, item_id, job_id, enqueue):
            return jsonify({"error": "Batch item is not eligible for retry"}), 409
        return jsonify({"job_id": job_id, "status": "queued"})
    except Exception:
        app.logger.exception("Could not enqueue batch item retry")
        return jsonify({"error": "Could not enqueue batch item retry"}), 503


@app.route('/api/backtest/batches')
def api_batches():
    """List recent batch backtest jobs."""
    try:
        limit = request.args.get('limit', 25, type=int)
        page = request.args.get('page', 1, type=int)
        if limit <= 0 or limit > 100:
            limit = 25
        if page <= 0:
            page = 1
        offset = (page - 1) * limit

        batches = database.get_all_batches(limit=limit, offset=offset)
        total = database.count_batches()
        total_pages = max(1, (total + limit - 1) // limit) if total else 1
        return jsonify({
            "batches": [_batch_to_dict(batch) for batch in batches],
            "total": total,
            "page": page,
            "limit": limit,
            "total_pages": total_pages
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/batch/<batch_id>/logs')
def api_batch_logs(batch_id):
    """Get logs for a batch job."""
    try:
        start = request.args.get('start', 0, type=int)
        batch = database.get_batch(batch_id)
        if not batch:
            return jsonify({"error": "Batch not found"}), 404

        rq_job_id = batch['rq_job_id'] or batch_id
        status = batch['status']
        log_path = batch['log_file_path']
        if 'item_id' in request.args:
            item = database.get_batch_item(request.args.get('item_id', type=int))
            if not item or item['batch_id'] != batch_id:
                return jsonify({"error": "Batch item not found"}), 404
            rq_job_id = item['rq_job_id']
            status = item['status']
            log_path = Path(CONFIG.logs_dir) / f"{rq_job_id}.log" if rq_job_id else None
        if log_path:
            log_file_path = Path(log_path)
            if log_file_path.exists():
                with open(log_file_path, 'r') as f:
                    all_lines = f.readlines()
                logs = [line.rstrip('\n') for line in all_lines[start:]]
                return jsonify({
                    "logs": logs,
                    "next_start": start + len(logs),
                    "status": status,
                    "source": "file"
                })

        log_key = f"job_logs:{rq_job_id}"
        if not rq_job_id or not redis_conn.exists(log_key):
            return jsonify({
                "logs": [],
                "next_start": start,
                "status": status,
                "source": "none"
            })

        logs, next_start = job_logs.read_tail(redis_conn, rq_job_id, start)
        return jsonify({
            "logs": logs,
            "next_start": next_start,
            "status": status,
            "source": "redis"
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/batch/<batch_id>/abort', methods=['POST'])
def api_abort_batch(batch_id):
    """Abort a queued/running batch."""
    try:
        batch = database.get_batch(batch_id)
        if not batch:
            return jsonify({"error": "Batch not found"}), 404

        if batch['status'] in ('completed', 'completed_with_errors', 'failed', 'aborted', 'cut_off'):
            return jsonify({"error": f"Batch already {batch['status']}"}), 400

        outcome = database.abort_batch_atomically(batch_id, wait_for_running=True)
        rq_job_id = batch['rq_job_id'] or batch_id
        try:
            job = Job.fetch(rq_job_id, connection=redis_conn)
            job.cancel()
        except Exception:
            pass

        redis_conn.setex(f"job_abort:{rq_job_id}", 3600, "1")
        for item in database.get_batch_items(batch_id):
            child_job_id = item['rq_job_id']
            if not child_job_id or item['status'] not in ('aborted', 'started', 'running'):
                continue
            redis_conn.setex(f"job_abort:{child_job_id}", 3600, "1")
            if item['status'] == 'aborted':
                try:
                    Job.fetch(child_job_id, connection=redis_conn).cancel()
                except Exception:
                    pass
        return jsonify({"success": True, **outcome})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/abort/<job_id>', methods=['POST'])
def api_abort_backtest(job_id):
    """Abort a queued/running backtest job."""
    try:
        db_job = database.get_job(job_id)
        if not db_job:
            return jsonify({"error": "Job not found"}), 404

        if db_job['status'] in ('completed', 'failed'):
            return jsonify({
                "error": f"Job already {db_job['status']}",
                "status": db_job['status']
            }), 400

        redis_conn.setex(f"job_abort:{job_id}", 3600, "1")
        if db_job['status'] == 'started':
            return jsonify({"success": True, "job_id": job_id, "status": "started",
                            "cancellation_pending": True})
        try:
            job = Job.fetch(job_id, connection=redis_conn)
            if job.get_status() == 'started':
                return jsonify({"success": True, "job_id": job_id, "status": "started",
                                "cancellation_pending": True})
            job.cancel()
        except NoSuchJobError:
            pass

        database.update_job_status(job_id, 'aborted', error_message="Aborted by user")

        return jsonify({
            "success": True,
            "job_id": job_id,
            "status": "aborted",
            "message": "Job aborted successfully"
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/status/<job_id>')
def api_job_status(job_id):
    """Get the status of a backtest job."""
    try:
        job_timeout_seconds = _parse_timeout_to_seconds(JOB_TIMEOUT)

        progress = {}
        # Get job from RQ
        try:
            job = Job.fetch(job_id, connection=redis_conn)
            rq_status = job.get_status()
            rq_result = job.result if job.is_finished else None
            progress = job.meta.get("backtest_progress", {})
        except Exception:
            rq_status = 'unknown'
            rq_result = None

        # Get job from database
        db_job = database.get_job(job_id)

        if db_job:
            response = {
                "job_id": job_id,
                "strategy_name": db_job['strategy_name'],
                "timeframe": db_job['timeframe'],
                "status": db_job['status'],
                "created_at": db_job['created_at'],
                "started_at": db_job['started_at'],
                "completed_at": db_job['completed_at'],
                "error_message": db_job['error_message'],
                "result_id": db_job['result_id'],
                "rq_status": rq_status
            }
            if db_job['status'] == 'queued':
                if rq_status == 'started':
                    response['status'] = 'started'
                else:
                    response['queue'] = _backtest_queue_snapshot(job_id)
            try:
                response['cancellation_pending'] = (
                    response['status'] == 'started' and bool(redis_conn.exists(f"job_abort:{job_id}"))
                )
            except Exception:
                pass

            # Auto-mark jobs as failed if they are stale/abandoned
            if db_job['status'] == 'started':
                started_at_dt = _parse_timestamp(db_job['started_at'])
                if job_timeout_seconds and started_at_dt:
                    # Allow a small grace period over the configured timeout
                    grace = timedelta(seconds=max(60, job_timeout_seconds * 0.1))
                    if datetime.now(timezone.utc) - started_at_dt > timedelta(seconds=job_timeout_seconds) + grace:
                        database.update_job_status(
                            job_id,
                            'cut_off',
                            error_message="Backtest cut off: its worker stopped before completion.",
                            terminal_reason_code="worker_disappeared",
                        )
                        db_job = database.get_job(job_id)
                        response['status'] = db_job['status']
                        response['completed_at'] = db_job['completed_at']
                        response['error_message'] = db_job['error_message']
                        rq_status = 'cut_off'

                if rq_status in ('unknown', 'canceled') and response.get('status') not in ('failed', 'cut_off'):
                    database.update_job_status(
                        job_id,
                        'cut_off',
                        error_message="Backtest cut off: its worker disappeared before completion.",
                        terminal_reason_code="worker_disappeared",
                    )
                    db_job = database.get_job(job_id)
                    response['status'] = db_job['status']
                    response['completed_at'] = db_job['completed_at']
                    response['error_message'] = db_job['error_message']
                    rq_status = 'cut_off'

            metadata = json.loads(db_job["strategy_metadata_json"] or "{}")
            settings = metadata.get("backtest_settings", {})
            timeframes = progress.get("planned_timeframes")
            if not timeframes:
                requested = db_job["timeframe"]
                timeframes = requested.split(",") if requested and requested != "All" else settings.get("bt_tf", CONFIG.bt_tf)
                if metadata.get("has_informative") and metadata.get("timeframe"):
                    timeframes = [metadata["timeframe"]]
            durations = progress.get("durations_seconds", {})
            historical_duration = None
            if response["status"] == "started" and not durations:
                historical_duration = database.get_similar_job_duration(db_job, settings.get("bt_tr", CONFIG.bt_tr))
            response["progress"] = {
                "planned_timeframes": timeframes,
                "completed_timeframes": (
                    timeframes if response["status"] == "completed"
                    else progress.get("completed_timeframes", [])
                ),
                "current_timeframe": progress.get("timeframe"),
                "current_started_epoch": progress.get("started_epoch"),
                "durations_seconds": durations,
                "historical_duration_seconds": historical_duration,
            }

            # Add RQ result if available
            if rq_result:
                response['result'] = rq_result

            return jsonify(response)
        else:
            return jsonify({
                "job_id": job_id,
                "status": rq_status,
                "message": "Job not found in database"
            }), 404

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/backtest/logs/<job_id>')
def api_job_logs(job_id):
    """Get logs for a backtest job."""
    try:
        start = request.args.get('start', 0, type=int)
        
        # First, check if there's a permanent log file
        db_job = database.get_job(job_id)
        
        if db_job and db_job['log_file_path']:
            log_file_path = Path(db_job['log_file_path'])
            
            # Read from permanent log file
            if log_file_path.exists():
                with open(log_file_path, 'r') as f:
                    all_lines = f.readlines()
                
                # Return logs from start index onwards
                logs = [line.rstrip('\n') for line in all_lines[start:]]
                
                return jsonify({
                    "logs": logs,
                    "next_start": start + len(logs),
                    "status": db_job['status'],
                    "source": "file"
                })
        
        # Fallback to Redis for active jobs or if file doesn't exist yet
        log_key = f"job_logs:{job_id}"
        
        # Check if key exists in Redis
        if not redis_conn.exists(log_key):
            # No logs in Redis or file
            return jsonify({
                "logs": [],
                "next_start": start,
                "status": db_job['status'] if db_job else "unknown",
                "source": "none"
            })
            
        # Get logs from Redis (for real-time streaming of active jobs)
        logs, next_start = job_logs.read_tail(redis_conn, job_id, start)
        return jsonify({
            "logs": logs,
            "next_start": next_start,
            "status": db_job['status'] if db_job else "running",
            "source": "redis"
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/jobs')
def api_all_jobs():
    """Get filtered backtest jobs with bounded server-side pagination."""
    try:
        limit = request.args.get('limit', 50, type=int)
        page = request.args.get('page', 1, type=int)
        query = request.args.get('q', '').strip()
        status = request.args.get('status', '').strip().lower()

        if limit <= 0 or limit > 500:
            limit = 50
        if page <= 0:
            page = 1
        allowed_statuses = {
            'enqueue_unknown', 'queued', 'started', 'completed', 'completed_with_errors',
            'failed', 'aborted', 'canceled', 'cut_off'
        }
        if status and status not in allowed_statuses:
            return jsonify({"error": "Invalid job status"}), 400

        offset = (page - 1) * limit

        jobs = database.get_activity_entries(
            limit=limit, offset=offset, query=query or None, status=status or None
        )
        total = database.count_activity_entries(query=query or None, status=status or None)

        results = [dict(job) for job in jobs]
        total_pages = max(1, (total + limit - 1) // limit) if total else 1

        return jsonify({
            "jobs": results,
            "total": total,
            "page": page,
            "limit": limit,
            "total_pages": total_pages
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/jobs/latest')
def api_latest_job_for_strategy():
    """Get the most recent job for a strategy."""
    try:
        strategy_name = request.args.get('strategy')
        if not strategy_name:
            return jsonify({"error": "strategy is required"}), 400

        jobs = database.find_jobs_by_strategy(strategy_name)
        if not jobs:
            return jsonify({"error": "No jobs found for strategy"}), 404

        job = dict(jobs[0])
        return jsonify(job)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/jobs/delete', methods=['POST'])
def api_delete_jobs():
    """Delete one or more backtest jobs and associated results/files."""
    try:
        data = request.get_json()
        if not data or 'job_ids' not in data or not isinstance(data.get('job_ids'), list):
            return jsonify({"error": "job_ids (list) is required"}), 400

        job_ids = data.get('job_ids', [])
        deleted_jobs = []
        deleted_results = []
        skipped_jobs = []
        missing_jobs = []
        file_errors = []
        seen_result_ids = set()
        deletable_jobs = []

        for job_id in job_ids:
            job = database.get_job(job_id)
            if not job:
                missing_jobs.append(job_id)
                continue

            if job['status'] in ('queued', 'started'):
                skipped_jobs.append(job_id)
                continue

            deletable_jobs.append(job)

            # Collect associated results first. Database records are deleted in
            # one transaction; files are only removed after that commit.
            result_id = job['result_id']
            candidate_results = []
            if result_id:
                result_row = database.get_backtest(result_id)
                if result_row:
                    candidate_results.append(result_row)

            # Prefer explicit job linkage if present
            job_results = database.get_backtests_by_job(job_id)
            candidate_results.extend(job_results)

            # Also try to find any other backtests created by this job (multiple timeframes) if linkage missing
            if not job_results:
                discovered = database.find_backtests_for_job(
                    strategy_name=job['strategy_name'],
                    created_at=job['created_at'],
                    timeframe_str=job['timeframe']
                )
                candidate_results.extend(discovered)

            for result_row in candidate_results:
                rid = result_row['id']
                if rid in seen_result_ids:
                    continue
                seen_result_ids.add(rid)

                deleted_results.append(rid)

        artifact_paths = database.delete_backtests(deleted_results) if deleted_results else []
        artifact_cleanup = results_manager.remove_unreferenced_artifacts(artifact_paths)
        file_errors.extend(artifact_cleanup['errors'])

        for job in deletable_jobs:
            job_id = job['id']
            try:
                redis_conn.delete(*job_logs.keys(job_id))
            except Exception:
                pass
            log_file_path = job['log_file_path']
            if log_file_path:
                try:
                    log_path = Path(log_file_path)
                    if log_path.is_file():
                        log_path.unlink()
                except Exception as e:
                    file_errors.append(f"{job_id}: log {e}")
            database.delete_job(job_id)
            deleted_jobs.append(job_id)

        message_parts = [f"Deleted {len(deleted_jobs)} job(s)"]
        if skipped_jobs:
            message_parts.append(f"Skipped {len(skipped_jobs)} running/queued job(s)")
        if missing_jobs:
            message_parts.append(f"{len(missing_jobs)} job(s) not found")

        return jsonify({
            "success": True,
            "deleted_jobs": deleted_jobs,
            "deleted_results": deleted_results,
            "skipped_jobs": skipped_jobs,
            "missing_jobs": missing_jobs,
            "file_errors": file_errors,
            "message": "; ".join(message_parts)
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== Queue Status API =====

@app.route('/api/queue/status')
def api_queue_status():
    """Get Activity status counts from the durable database."""
    try:
        return jsonify({
            "queue_name": task_queue.name,
            "result_links": database.result_link_counts(),
            "queued_jobs": database.count_activity_entries(status="queued"),
            "started_jobs": database.count_activity_entries(status="started"),
            "finished_jobs": database.count_activity_entries(status="completed"),
            "failed_jobs": database.count_activity_entries(status="failed"),
            "rq_queued_jobs": len(task_queue),
            "rq_started_jobs": task_queue.started_job_registry.get_job_count(cleanup=False),
            "rq_finished_jobs": task_queue.finished_job_registry.get_job_count(cleanup=False),
            "rq_failed_jobs": task_queue.failed_job_registry.get_job_count(cleanup=False),
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/backtest/backfill-job-ids', methods=['POST'])
def api_backfill_job_ids():
    """Backfill job_id for existing backtests using job metadata."""
    try:
        grace = request.args.get('grace', default=5, type=int)
        result = database.backfill_backtest_job_ids(grace_minutes=max(0, grace))
        return jsonify({
            "success": True,
            **result
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== Campaign Management API (Phase 2) =====

@app.route('/api/campaigns', methods=['GET', 'POST'])
def api_campaigns():
    """Get all campaigns or create a new one."""
    if request.method == 'GET':
        try:
            campaigns = database.get_all_campaigns()
            if "mcp_page" in request.args:
                return _page_response(campaigns)
            results = []
            for campaign in campaigns:
                results.append(dict(campaign))
            return jsonify(results)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    elif request.method == 'POST':
        try:
            data = request.get_json()
            name = data.get('name')
            description = data.get('description')

            if not name:
                return jsonify({"error": "Campaign name is required"}), 400

            campaign_id = database.create_campaign(name, description)

            if campaign_id:
                return jsonify({
                    "success": True,
                    "campaign_id": campaign_id,
                    "name": name
                })
            else:
                return jsonify({"error": "Campaign with this name already exists"}), 409

        except Exception as e:
            return jsonify({"error": str(e)}), 500


@app.route('/api/campaigns/<int:campaign_id>')
def api_campaign_detail(campaign_id):
    """Get campaign details."""
    try:
        campaign = database.get_campaign(campaign_id)

        if campaign:
            return jsonify(dict(campaign))
        else:
            return jsonify({"error": "Campaign not found"}), 404

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/campaigns/<int:campaign_id>/results')
def api_campaign_results(campaign_id):
    """Get all backtest results for a campaign."""
    try:
        results = database.get_campaign_results(campaign_id)

        campaign_results = []
        for result in results:
            campaign_results.append(dict(result))

        return jsonify(campaign_results)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/campaigns/<int:campaign_id>/summary')
def api_campaign_summary(campaign_id):
    """Get campaign statistics."""
    try:
        summary = database.get_campaign_summary(campaign_id)

        if summary:
            return jsonify(dict(summary))
        else:
            return jsonify({
                "total_backtests": 0,
                "strategies_tested": 0,
                "avg_profit": 0
            })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/campaigns/<int:campaign_id>/status', methods=['PUT'])
def api_campaign_status(campaign_id):
    """Update campaign status."""
    try:
        data = request.get_json()
        status = data.get('status')

        if status not in ['active', 'completed', 'archived']:
            return jsonify({"error": "Invalid status. Must be: active, completed, or archived"}), 400

        database.update_campaign_status(campaign_id, status)

        return jsonify({
            "success": True,
            "campaign_id": campaign_id,
            "status": status
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== Trade Analysis API (Phase 2) =====

def _trade_units(row, prefix=""):
    """Keep the original REST fraction alias and add unambiguous unit names."""
    item = dict(row)
    ratio = item[prefix + "profit_pct"]
    item[prefix + "profit_ratio"] = ratio
    item[prefix + "profit_percent"] = 100 * ratio if ratio is not None else None
    return item


@app.route('/api/result/<int:result_id>/trades')
def api_result_trades(result_id):
    """Get all trades for a backtest result."""
    try:
        limit = request.args.get('limit', None, type=int)
        if "mcp_page" in request.args:
            page = database.trade_page(result_id, *_page_bounds())
            page["items"] = [_trade_units(row) for row in page["items"]]
            return jsonify(page)
        trades = database.get_trades(result_id, limit)

        trade_list = []
        for trade in trades:
            trade_list.append(_trade_units(trade))

        return jsonify(trade_list)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/result/<int:result_id>/equity-curve')
def api_equity_curve(result_id):
    """Return the versioned realized-equity chart contract for one result."""
    try:
        conn = database.get_db_connection()
        row = conn.execute(
            "SELECT strategy_name, json_file_path FROM backtests WHERE id = ?",
            (result_id,),
        ).fetchone()
        conn.close()
        if row is None:
            return jsonify({"error": "Result not found"}), 404
        if not row["json_file_path"]:
            return jsonify({"error": "No JSON file associated with this result"}), 404
        file_path = _resolve_archived_file(row["json_file_path"], CONFIG.trade_data_jsons_dir)
        if not file_path.exists():
            return jsonify({"error": "Backtest JSON file not found"}), 404
        with file_path.open() as handle:
            payload = json.load(handle)
        strategy_result = extract_strategy_result(payload, row["strategy_name"])
        chart = build_chart_data(strategy_result)
        if "mcp_page" in request.args:
            return _page_response(chart["equity_curve"], drawdown_metrics=chart["drawdown_metrics"])
        return jsonify(chart)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/result/<int:result_id>/trade-stats')
def api_trade_stats(result_id):
    """Get trade statistics by pair."""
    try:
        stats = [_trade_units(row, "avg_") for row in database.get_trade_stats_by_pair(result_id)]
        if "mcp_page" in request.args:
            return _page_response(stats)

        return jsonify(stats)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/result/<int:result_id>/activity-periods')
def api_activity_periods(result_id):
    """Return robust busy/quiet trade periods with optional local OHLCV context."""
    conn = database.get_db_connection()
    try:
        row = conn.execute(
            "SELECT strategy_name, timeframe, json_file_path FROM backtests WHERE id = ?",
            (result_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return jsonify({"error": "Result not found"}), 404
    if not row["json_file_path"]:
        return jsonify({"error": "No JSON file associated with this result"}), 404

    file_path = _resolve_archived_file(row["json_file_path"], CONFIG.trade_data_jsons_dir)
    if not file_path.exists():
        return jsonify({"error": "Backtest JSON file not found"}), 404
    try:
        with file_path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
        strategy_result = extract_strategy_result(payload, row["strategy_name"])
        if not isinstance(strategy_result, dict):
            return jsonify({"error": "Strategy result is missing from the backtest file"}), 422

        requested_timeframe = request.args.get("timeframe", row["timeframe"])
        if requested_timeframe != row["timeframe"]:
            return jsonify({"error": "The timeframe filter must match this stored result"}), 400
        pair = request.args.get("pair", "all")
        direction = request.args.get("direction", "all")
        outcome = request.args.get("outcome", "all")
        mode = request.args.get("mode", "calendar")
        window_days = request.args.get("window_days", type=int)
        analysis = build_activity_analysis(
            strategy_result,
            row["timeframe"],
            pair=pair,
            direction=direction,
            outcome=outcome,
            mode=mode,
            window_days=window_days,
        )

        market_context = request.args.get("market_context", "true").lower()
        if market_context not in {"true", "false"}:
            return jsonify({"error": "market_context must be true or false"}), 400
        if market_context == "true" and analysis["periods"]:
            selected_pairs = (
                analysis["available_pairs"] if pair == "all" else [pair]
            )
            analysis = enrich_with_market_context(
                analysis,
                pairs=selected_pairs,
                timeframe=row["timeframe"],
                trading_mode=str(strategy_result.get("trading_mode") or "spot"),
                data_root=str(Path(CONFIG.data_dir) / CONFIG.crypto_exch),
                freqtrade_dir=CONFIG.ft_dir,
            )
        else:
            analysis["market_context"] = {"status": "not_requested"}
        return jsonify(analysis)
    except json.JSONDecodeError:
        return jsonify({"error": "Backtest JSON is invalid"}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except OSError:
        return jsonify({"error": "Backtest JSON could not be read"}), 500


_preview_slots = BoundedSemaphore(2)


@lru_cache(maxsize=256)
def _cached_preview(path, identity, name, timeframe, btc, btc_identity):
    """Keep only derived values, invalidating on archive or benchmark replacement."""
    with path.open(encoding="utf-8") as handle:
        strategy = extract_strategy_result(json.load(handle), name)
    if strategy.get("timeframe") != timeframe:
        raise ValueError("Inconsistent timeframe")
    return scorecard(strategy, btc)


def _file_identity(path):
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


@app.get('/api/result/<int:result_id>/score-preview')
def api_score_preview(result_id):
    """Read experimental diagnostics without changing the saved score or ranking."""
    row = database.get_backtest(result_id)
    if not row:
        return jsonify(error="Result not found"), 404
    if not row["json_file_path"]:
        return jsonify(error="No archived result"), 404
    try:
        root = Path(CONFIG.trade_data_jsons_dir).resolve()
        path = _resolve_archived_file(row["json_file_path"], root).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return jsonify(error="No archived result"), 404
        identity = _file_identity(path)
        if identity[-1] > 64 * 1024 * 1024:
            return jsonify(error="Archive exceeds the 64 MiB preview limit"), 413
        summary = request.args.get("view") == "summary"
        btc = None if summary else benchmark_path(BTC_BENCHMARK_FILE, CONFIG.db_dir)
        if not _preview_slots.acquire(timeout=3):
            return jsonify(error="Score preview busy. Retry shortly."), 503
        try:
            data = _cached_preview(path, identity, row["strategy_name"], row["timeframe"],
                                   btc, _file_identity(btc) if btc and btc.is_file() else None)
        finally:
            _preview_slots.release()
        if summary:
            data = preview_summary(data)
        return jsonify(**data, result_id=result_id, stored=row["performance_score"],
                       stored_version=row["scoring_version"])
    except (OSError, ValueError, LookupError, TypeError, ArithmeticError, AttributeError):
        return jsonify(error="Unable to verify this archived result"), 422


def _stored_strategy_for_analysis(result_id):
    """Load one archived strategy result for deterministic report APIs."""
    conn = database.get_db_connection()
    try:
        row = conn.execute(
            "SELECT strategy_name, timeframe, json_file_path FROM backtests WHERE id = ?",
            (result_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise LookupError("Result not found")
    if not row["json_file_path"]:
        raise FileNotFoundError("No JSON file associated with this result")
    path = _resolve_archived_file(row["json_file_path"], CONFIG.trade_data_jsons_dir)
    if not path.is_file():
        raise FileNotFoundError("Backtest JSON file not found")
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    return row, extract_strategy_result(payload, row["strategy_name"])


def _result_period_performance(strategy):
    # Extra assets change the shared calendar. Only include explicitly selected overlays.
    pairs = request.args.getlist("pair")
    return build_period_performance(
        strategy, benchmark_path(BTC_BENCHMARK_FILE, CONFIG.db_dir), Path(CONFIG.data_dir) / CONFIG.crypto_exch,
        selected_pairs=pairs, market=str(strategy.get("trading_mode") or "spot"),
        additional_halving_dates=CONFIG.btc_additional_halving_dates,
    )


@app.get('/api/result/<int:result_id>/period-performance')
def api_period_performance(result_id):
    """Compare archived strategy equity and price benchmarks by period."""
    try:
        _, strategy = _stored_strategy_for_analysis(result_id)
        return jsonify(_result_period_performance(strategy))
    except (LookupError, FileNotFoundError) as exc:
        return jsonify({"error": str(exc)}), 404
    except (OSError, ValueError):
        return jsonify({"error": "The archived backtest could not be read."}), 422


@app.route('/api/result/<int:result_id>/btc-benchmark')
def api_btc_benchmark(result_id):
    """Compare stored realized equity with local daily BTC data."""
    try:
        _, strategy_result = _stored_strategy_for_analysis(result_id)
        return jsonify(build_btc_benchmark(strategy_result, benchmark_path(BTC_BENCHMARK_FILE, CONFIG.db_dir)))
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except json.JSONDecodeError:
        return jsonify({"error": "Backtest JSON is invalid"}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except OSError:
        return jsonify({"error": "Benchmark data could not be read"}), 500


@app.route('/api/result/<int:result_id>/regime-stress')
def api_regime_stress(result_id):
    """Return deterministic regime, activity, cost, and concentration diagnostics."""
    try:
        row, strategy_result = _stored_strategy_for_analysis(result_id)
        return jsonify(build_regime_stress(
            strategy_result, row["timeframe"], benchmark_path(BTC_BENCHMARK_FILE, CONFIG.db_dir)
        ))
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    except json.JSONDecodeError:
        return jsonify({"error": "Backtest JSON is invalid"}), 422
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except OSError:
        return jsonify({"error": "Regime data could not be read"}), 500



# ===== Configuration Management API =====

@app.route("/api/config/file", methods=["GET", "POST"])
def backtest_settings():
    """Only accept typed backtest defaults, never Python source."""
    request.max_content_length = 4096
    try:
        if request.method == "GET":
            return jsonify(web_settings.current(CONFIG))
        values = web_settings.validate(request.get_json(silent=True))
        if "data_download_timerange" not in values:
            values["data_download_timerange"] = web_settings.current(CONFIG)["data_download_timerange"]
        web_settings.save(CONFIG.settings_file, values)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError:
        return jsonify(error="Unable to access the backtest settings file."), 500
    message = "Saved. New backtests and downloads use these settings immediately."
    start, end = values["bt_tr"].split("-")
    first, last = values["data_download_timerange"].split("-")
    if first > start or (last and (not end or last < end)):
        message += " Warning! The download range does not cover the backtest. Check List Spot Data or List Futures Data."
    return jsonify(success=True, message=message)


@app.get("/api/system-params")
def runtime_settings():
    """Report the active service configuration without accepting inert overrides."""
    return jsonify(redis_host=CONFIG.redis_host, redis_port=CONFIG.redis_port,
                   redis_db=CONFIG.redis_db, queue_name="backtests", web_host=CONFIG.web_host,
                   web_port=int(os.getenv("WEB_PORT", CONFIG.web_port)))


@app.route('/api/ranked-strategies')
def api_ranked_strategies():
    """Get strategies ranked by performance score."""
    limit = request.args.get('limit', type=int)
    min_score = request.args.get('min_score', type=float)
    
    results = database.get_ranked_strategies(limit=limit, min_score=min_score)
    if "mcp_page" in request.args:
        return _page_response(results, _enrich_score_metadata)
    return jsonify([_enrich_score_metadata(row) for row in results])


@app.route('/api/top-strategies/<timeframe>')
def api_top_strategies_by_timeframe(timeframe):
    """Get top strategies for a specific timeframe."""
    limit = request.args.get('limit', default=10, type=int)
    
    results = database.get_top_strategies_by_timeframe(timeframe, limit=limit)
    return jsonify([_enrich_score_metadata(row) for row in results])


@app.route('/api/calculate-scores', methods=['POST'])
def api_calculate_scores():
    """Recalculate one explicitly selected scoring version."""
    try:
        payload = request.get_json(silent=True) or {}
        from scoring_service import DEFAULT_SCORING_VERSION

        version = payload.get("version", DEFAULT_SCORING_VERSION)
        if version not in {"v1.0", "v2.0", "v2.1"}:
            return jsonify({"error": "version must be v1.0, v2.0 or v2.1"}), 400
        count = database.calculate_and_update_scores(version=version)
        return jsonify({
            "success": True,
            "scoring_version": version,
            "activated_count": count,
            "message": (
                f"Activated {version} scores for {count} strategies; "
                "immutable score history was preserved"
            ),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/result/<int:result_id>/score-history')
def api_result_score_history(result_id):
    """Return versioned immutable score provenance for one result."""
    conn = database.get_db_connection()
    exists = conn.execute("SELECT 1 FROM backtests WHERE id = ?", (result_id,)).fetchone()
    conn.close()
    if exists is None:
        return jsonify({"error": "Result not found"}), 404
    history = database.get_backtest_score_history(result_id)
    for item in history:
        item["score_presentation"] = build_score_presentation(
            {
                "performance_score": item.get("total_score"),
                "score_grade": item.get("grade"),
                "score_status": item.get("status"),
                "scoring_version": item.get("scoring_version"),
                "score_recommendation": item.get("recommendation"),
                "score_deal_breakers": item.get("deal_breakers"),
                "score_unavailable_reasons": item.get("unavailable_reasons"),
            }
        )
    return jsonify(history)


# ===== Freqtrade Maintenance API =====

@app.route('/api/freqtrade/command', methods=['POST'])
def api_freqtrade_command():
    """Execute freqtrade commands for maintenance with real-time output streaming."""
    try:
        data = request.get_json()

        if not data or 'command' not in data:
            return jsonify({"error": "No command provided"}), 400

        command_name = data.get('command')

        if command_name == "download-btc-benchmark":
            from benchmark_download import start_download

            if set(data) != {"command"}:
                return jsonify(error="This command accepts no options."), 400
            if request.headers.get("Origin") not in (None, request.host_url.rstrip("/")):
                return jsonify(error="Use the administration page on this server."), 403
            return start_download(redis_conn, CONFIG.db_dir, BTC_BENCHMARK_FILE)

        # Map command names to actual freqtrade commands
        settings = web_settings.current(CONFIG)
        timeframes_list = list(settings["bt_tf"])
        if settings["use_timeframe_detail"] and settings["timeframe_detail"] not in timeframes_list:
            timeframes_list.append(settings["timeframe_detail"])
        
        command_map = {
            'status': ['--version'],  # Simple version check as status
            'version': ['--version'],
            'list-strategies': ['list-strategies', '--strategy-path', CONFIG.strategies_dir],
            'list-exchanges': ['list-exchanges'],
            'list-pairs': ['list-pairs', '--exchange', CONFIG.crypto_exch, '--print-json'],
            'list-markets': ['list-markets', '--exchange', CONFIG.crypto_exch, '--print-json'],
            'download-spot-data': [
                'download-data',
                '-c', CONFIG.spot_cfg,
                '--datadir', f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
                '--timerange', settings["data_download_timerange"],
                '--timeframes', *timeframes_list,  # Unpack list as separate arguments
                '--data-format-ohlcv', 'feather'
            ],
            'download-futures-data': [
                'download-data',
                '-c', CONFIG.futures_cfg,
                '--datadir', f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
                '--timerange', settings["data_download_timerange"],
                '--timeframes', *timeframes_list,  # Unpack list as separate arguments
                '--data-format-ohlcv', 'feather'
            ],
            'list-spot-data': [
                'list-data',
                '-c', CONFIG.spot_cfg,
                '--datadir', f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
                '--show-timerange'
            ],
            'list-futures-data': [
                'list-data',
                '-c', CONFIG.futures_cfg,
                '--datadir', f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
                '--show-timerange'
            ],
        }

        if command_name not in command_map:
            return jsonify({"error": f"Unknown command: {command_name}"}), 400

        # Build the full command
        freqtrade_bin = Path(CONFIG.ft_dir) / '.venv' / 'bin' / 'freqtrade'

        if not freqtrade_bin.exists():
            # Try without venv
            freqtrade_bin = 'freqtrade'

        cmd_args = command_map[command_name]
        if command_name not in {"status", "version"}:
            cmd_args = [*cmd_args, "--userdir", CONFIG.user_data_dir]
        if command_name == "list-strategies":
            # Preserve Freqtrade's checkout-config fallback after changing cwd.
            checkout_config = Path(CONFIG.ft_dir) / "config.json"
            if not (Path(CONFIG.user_data_dir) / "config.json").is_file() and checkout_config.is_file():
                cmd_args.extend(["--config", str(checkout_config.resolve())])
        full_command = [str(freqtrade_bin)] + cmd_args

        # Generate unique job ID for this command execution
        job_id = str(uuid.uuid4())

        # Store output in Redis for real-time streaming
        output_key = f"freqtrade_output:{job_id}"

        if not maintenance.start(redis_conn, output_key, full_command, CONFIG.ft_dir, command_name):
            return jsonify(error="Web service is stopping."), 503

        return jsonify({
            "success": True,
            "job_id": job_id,
            "command": command_name,
            "timeout_seconds": command_timeout(command_name),
            "message": "Command started, use job_id to poll for output"
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/freqtrade/output/<job_id>')
def api_freqtrade_output(job_id):
    """Get real-time output for a running freqtrade command."""
    try:
        start = request.args.get('start', 0, type=int)
        output_key = f"freqtrade_output:{job_id}"

        # Get all output lines from start index
        lines = redis_conn.lrange(output_key, start, -1)
        output_lines = [line.decode('utf-8') for line in lines]

        # Check for completion or error
        exit_code = None
        error = None
        completed = False

        if output_lines:
            last_line = output_lines[-1]
            if last_line.startswith('__EXIT_CODE__:'):
                exit_code = int(last_line.split(':')[1])
                output_lines = output_lines[:-1]  # Remove exit code line
                completed = True
            elif last_line.startswith('__ERROR__:'):
                error = last_line.split(':', 1)[1]
                output_lines = output_lines[:-1]
                completed = True

        return jsonify({
            "lines": output_lines,
            "next_start": start + len(output_lines),
            "completed": completed,
            "exit_code": exit_code,
            "error": error
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== Strategy Analysis API =====

@app.route('/api/strategies/list')
def api_strategies_list():
    """Get list of all strategy files."""
    try:
        strategies_path = Path(CONFIG.strategies_dir)

        if not strategies_path.exists():
            return jsonify({"error": "Strategies directory not found"}), 404

        # Get all .py files
        strategy_files = []
        for file in strategies_path.glob('*.py'):
            if not file.name.startswith('_'):  # Skip __init__.py and other private files
                strategy_files.append({
                    "filename": file.name,
                    "path": str(file)
                })

        # Sort by filename
        strategy_files.sort(key=lambda x: x['filename'])

        return jsonify(strategy_files)

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategies/info', methods=['POST'])
def api_strategy_info():
    """Get authoritative Freqtrade-resolved information for one strategy."""
    try:
        data = request.get_json()
        filename = data.get('filename')

        if not filename:
            return jsonify({"error": "No filename provided"}), 400

        try:
            manifest = resolve_strategy(filename)
        except StrategyResolutionError as exc:
            return jsonify({"error": str(exc), "code": "strategy_resolution_failed"}), 400
        return jsonify({
            "filename": filename,
            "strategy_name": manifest["strategy_name"],
            "strategy_type": manifest["effective_market_type"],
            "config_file": manifest["config_file"],
            "timeframe": manifest["timeframe"],
            "informative_timeframes": manifest.get("informative_timeframes", []),
            "strategy_source_hash": manifest["strategy_source_hash"],
            "resolver": manifest["resolver"],
            "resolver_version": manifest["resolver_version"],
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/strategy-analysis/run', methods=['POST'])
def api_strategy_analysis_run():
    """Execute strategy analysis (lookahead or recursive)."""
    try:
        import subprocess
        import threading
        import uuid

        data = request.get_json()

        if not data:
            return jsonify({"error": "No data provided"}), 400

        analysis_type = data.get('analysis_type')  # 'lookahead' or 'recursive'
        strategy_name = data.get('strategy_name')

        if not all([analysis_type, strategy_name]):
            return jsonify({"error": "Missing required parameters"}), 400

        if analysis_type not in ['lookahead', 'recursive']:
            return jsonify({"error": "Invalid analysis type"}), 400

        try:
            manifest = resolve_strategy(strategy_name)
        except StrategyResolutionError as exc:
            return jsonify({"error": str(exc), "code": "strategy_resolution_failed"}), 400
        strategy_name = manifest["strategy_name"]

        # Configuration based on strategy type
        trade_config = manifest["config_file"]

        # Build the command based on analysis type
        if analysis_type == 'lookahead':
            timerange = CONFIG.lookahead_analysis_timerange
            cmd_name = 'lookahead-analysis'
        else:  # recursive
            timerange = CONFIG.recursive_analysis_timerange
            cmd_name = 'recursive-analysis'

        # Construct the freqtrade command
        freqtrade_bin = Path(CONFIG.ft_dir) / '.venv' / 'bin' / 'freqtrade'

        if not freqtrade_bin.exists():
            freqtrade_bin = 'freqtrade'

        # Build base command
        full_command = [
            str(freqtrade_bin),
            cmd_name,
            '--config', trade_config,
            '--userdir', CONFIG.user_data_dir,
            '--datadir', f"{CONFIG.data_dir}/{CONFIG.crypto_exch}",
            '--strategy-path', CONFIG.strategies_dir,
            '--strategy', strategy_name,
            '--timeframe', CONFIG.strategy_analysis_timeframe,
            '--timerange', timerange
        ]

        # Generate unique job ID
        job_id = str(uuid.uuid4())

        # Store output in Redis for real-time streaming
        output_key = f"freqtrade_output:{job_id}"

        # Execute command and stream output to Redis
        def run_command():
            try:
                process = subprocess.Popen(
                    full_command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    cwd=CONFIG.ft_dir
                )

                # Stream output line by line
                for line in process.stdout:
                    redis_conn.rpush(output_key, line.rstrip('\n'))
                    redis_conn.expire(output_key, 3600)  # Keep for 1 hour

                process.wait()

                # Store exit code
                redis_conn.rpush(output_key, f"__EXIT_CODE__:{process.returncode}")
                redis_conn.expire(output_key, 3600)

            except Exception as e:
                redis_conn.rpush(output_key, f"__ERROR__:{str(e)}")
                redis_conn.expire(output_key, 3600)

        # Start command in background thread
        thread = threading.Thread(target=run_command, daemon=True)
        thread.start()

        return jsonify({
            "success": True,
            "job_id": job_id,
            "analysis_type": analysis_type,
            "strategy_name": strategy_name,
            "message": "Analysis started, use job_id to poll for output"
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ===== AI Analysis API =====

def _ai_schema_readiness():
    """Return a cheap, read-only readiness result for AI persistence."""
    from migrations.run_migrations import (
        AI_PROVIDER_METADATA_COLUMNS, AI_REQUIRED_COLUMNS, LATEST_SCHEMA_VERSION,
    )

    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        current_version = int(row[0] or 0)
        problems = []
        required_tables = dict(AI_REQUIRED_COLUMNS)
        for table, columns in AI_PROVIDER_METADATA_COLUMNS.items():
            required_tables[table] = set(required_tables.get(table, set())) | set(columns)
        for table, required in required_tables.items():
            columns = {
                str(column[1])
                for column in conn.execute(f'PRAGMA table_info("{table}")')
            }
            missing = required - columns
            if missing:
                problems.append(f"{table}: missing {', '.join(sorted(missing))}")
        ready = current_version >= LATEST_SCHEMA_VERSION and not problems
        return {
            "ready": ready,
            "schema_version": current_version,
            "required_schema_version": LATEST_SCHEMA_VERSION,
            "reason": None if ready else "AI database schema is not current",
            "details": problems,
        }
    except Exception as exc:
        return {
            "ready": False,
            "schema_version": None,
            "required_schema_version": LATEST_SCHEMA_VERSION,
            "reason": "AI database schema could not be verified",
            "details": [str(exc)],
        }
    finally:
        conn.close()


def _ai_schema_unavailable_response():
    readiness = _ai_schema_readiness()
    if readiness["ready"]:
        return None
    return jsonify(readiness), 503


AI_MODEL_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+-]{0,199}$")


def _ai_model_config(model_override=None):
    """Apply a request-scoped model choice without allowing provider/key overrides."""
    from ai_config import AIAnalysisConfig

    config = dict(AIAnalysisConfig.get_model_config())
    if model_override is None or not str(model_override).strip():
        return config
    model = str(model_override).strip()
    if not AI_MODEL_ID_PATTERN.fullmatch(model):
        raise ValueError("Invalid AI model identifier")
    if config.get("provider") == "openrouter" and "/" not in model:
        raise ValueError("OpenRouter model identifiers must use provider/model format")
    config["model"] = model
    # An explicit redo model means exactly that model, not a silent fallback.
    config["fallback_models"] = []
    return config


@app.route('/api/analysis/readiness')
def api_analysis_readiness():
    readiness = _ai_schema_readiness()
    return jsonify(readiness), 200 if readiness["ready"] else 503


@app.route('/api/analysis/config')
def api_analysis_config():
    """Return redacted provider configuration and optionally refresh catalog metadata."""
    from ai_providers import AIProviderError, fetch_openrouter_model_info, public_config

    result = public_config()
    if request.args.get("refresh_catalog") == "1":
        try:
            result["model_catalog"] = fetch_openrouter_model_info(force=True)
        except AIProviderError as exc:
            result["catalog_error"] = str(exc)
    conn = database.get_db_connection()
    try:
        usage = conn.execute("SELECT * FROM analysis_usage WHERE date = date('now')").fetchone()
    finally:
        conn.close()
    result["usage_today"] = dict(usage) if usage else {
        "analyses_count": 0, "tokens_used": 0, "cost_usd": 0.0,
    }
    return jsonify(result)


@app.route('/api/analysis/provider-test', methods=['POST'])
def api_analysis_provider_test():
    """Run a connection or complete narrative test without persistence."""
    data = request.get_json(silent=True) or {}
    if data.get("acknowledge_external_processing") is not True:
        return jsonify({"error": "Explicit external-processing acknowledgement is required"}), 400
    try:
        from ai_providers import invoke_narrative
        from analysis_service import (
            BacktestAnalyzer, CostOptimizer, GROUNDED_SYSTEM_PROMPT,
        )

        mode = data.get("mode", "connection")
        if mode == "connection":
            system = "This is a connection test. Reply with the exact words CONNECTION OK."
            user = "Confirm the connection."
            packet = None
        elif mode in {"narrative", "analysis_contract"}:
            system = GROUNDED_SYSTEM_PROMPT
            analyzer = BacktestAnalyzer()
            packet, system, user = analyzer.build_grounded_messages({
                "strategy_name": "ContractTestStrategy", "timeframe": "1h",
                "timerange": "20200101-20250101", "total_trades": 100,
                "profit_total_pct": 10.0, "winrate": 0.55, "profit_factor": 1.2,
                "sharpe": 1.0, "sortino": 1.2, "calmar": 0.8, "cagr": 0.05,
                "expectancy": 0.1, "max_drawdown_account": 0.12,
                "performance_score": 50.0, "scoring_version": "contract-test",
            }, {})
        else:
            return jsonify({"error": "Unsupported test mode"}), 400
        outcome = invoke_narrative(system, user)
        if mode == "connection" and "CONNECTION OK" not in outcome.content.upper():
            return jsonify({"error": "Provider returned an invalid connection-test response"}), 502
        CostOptimizer.track_usage(outcome.input_tokens + outcome.output_tokens,
                                  outcome.cost_usd, outcome.provider,
                                  input_tokens=outcome.input_tokens,
                                  output_tokens=outcome.output_tokens,
                                  cached_tokens=outcome.cached_tokens,
                                  reasoning_tokens=outcome.reasoning_tokens)
        response_payload = {
            "status": "ok", "test_scope": "narrative" if mode != "connection" else mode,
            "provider": outcome.provider,
            "requested_model": outcome.requested_model,
            "resolved_model": outcome.resolved_model,
            "upstream_provider": outcome.upstream_provider,
            "response_id": outcome.response_id,
            "tokens_used": outcome.input_tokens + outcome.output_tokens,
            "cost_usd": outcome.cost_usd,
            "request_parameters": list(outcome.request_parameters),
            "omitted_unsupported_parameters": list(outcome.omitted_parameters),
            "response_chars": len(outcome.content),
            "word_count": len(outcome.content.split()),
            "response_preview": outcome.content[:500],
        }
        if packet is not None:
            from narrative_verification import verify_narrative
            response_payload["narrative_verification"] = verify_narrative(
                outcome.content, packet
            )
        return jsonify(response_payload)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503


@app.route('/api/analysis/backtest/<int:backtest_id>/evidence')
def api_analysis_evidence(backtest_id):
    """Preview the exact redacted deterministic packet used by AI analysis."""
    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404
    from evidence_contract import build_evidence_packet
    comparative = database.get_comparative_statistics(
        timeframe=row["timeframe"], limit=100, exclude_backtest_id=backtest_id
    )
    return jsonify(build_evidence_packet(dict(row), comparative))


@app.route('/api/analysis/backtest/<int:backtest_id>/investigation')
def api_analysis_investigation(backtest_id):
    """Return an allow-listed, row-bounded evidence view without calling AI."""
    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404

    raw_views = request.args.get("views", "overview")
    views = [item.strip() for item in raw_views.split(",") if item.strip()]
    row_limit = request.args.get("limit", 12, type=int)
    if not views:
        return jsonify({"error": "At least one evidence view is required"}), 400
    from evidence_contract import build_evidence_packet
    from result_investigation import bounded_evidence_view
    comparative = database.get_comparative_statistics(
        timeframe=row["timeframe"], limit=100, exclude_backtest_id=backtest_id
    )
    try:
        packet = build_evidence_packet(dict(row), comparative)
        return jsonify(bounded_evidence_view(packet, views, row_limit=row_limit))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route('/api/analysis/backtest/<int:backtest_id>/request-preview')
def api_analysis_request_preview(backtest_id):
    """Show the exact redacted provider messages before an explicit analysis request."""
    from ai_config import AIAnalysisConfig

    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404
    from analysis_service import BacktestAnalyzer
    backtest = dict(row)
    comparative = database.get_comparative_statistics(
        timeframe=backtest.get("timeframe"), limit=100, exclude_backtest_id=backtest_id
    )
    packet, system, user = BacktestAnalyzer.build_grounded_messages(backtest, comparative)
    try:
        config = _ai_model_config(request.args.get("model"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({
        "provider": config["provider"], "requested_model": config["model"],
        "fallback_models": config.get("fallback_models", []),
        "system_message": system, "user_message": json.loads(user),
        "evidence_facts": len(packet["facts"]),
        "available_evidence_facts": sum(bool(fact["available"]) for fact in packet["facts"]),
        "limits": {
            "max_output_tokens": AIAnalysisConfig.MAX_TOKENS,
            "timeout_seconds": AIAnalysisConfig.REQUEST_TIMEOUT,
            "daily_requests": AIAnalysisConfig.MAX_DAILY_ANALYSES,
            "daily_tokens": AIAnalysisConfig.MAX_DAILY_TOKENS,
            "daily_cost_usd": AIAnalysisConfig.DAILY_COST_LIMIT,
        },
        "notice": (
            "StratScorer consumes a provider stream internally so an active request can be "
            "cancelled. Provider-internal reasoning is not returned. Cancellation cannot refund "
            "tokens processed before the provider receives the disconnect."
        ),
    })

@app.route('/api/analysis/backtest/<int:backtest_id>', methods=['POST'])
def api_analyze_backtest(backtest_id):
    """
    Run one operator-authorized foreground AI analysis.
    """
    unavailable = _ai_schema_unavailable_response()
    if unavailable:
        return unavailable
    from ai_config import AIAnalysisConfig
    from ai_requests import (
        AI_REQUESTS, AIRequestCancelled, AIRequestTimedOut,
    )

    control = None
    terminal_status = "failed"
    try:
        from analysis_service import analyze_backtest_with_cache

        payload = request.get_json(silent=True) or {}
        force_refresh = payload.get("force_refresh") is True
        if not force_refresh:
            return jsonify({"error": "AI requests must explicitly generate a new analysis"}), 400
        if payload.get("acknowledge_external_processing") is not True:
            return jsonify({
                "error": "Explicit external-processing acknowledgement is required"
            }), 400
        request_id = str(payload.get("request_id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", request_id):
            return jsonify({"error": "A valid unique request_id is required"}), 400
        try:
            model_config = _ai_model_config(payload.get("model"))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        # Get backtest data from database
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,))
        row = cursor.fetchone()
        conn.close()

        if not row:
            return jsonify({"error": "Backtest not found"}), 404

        try:
            control = AI_REQUESTS.register(
                request_id, backtest_id, "analysis", AIAnalysisConfig.REQUEST_TIMEOUT
            )
        except RuntimeError as exc:
            return jsonify({"error": str(exc), "status": "already_active"}), 409

        # Convert to dict for analysis
        backtest_data = dict(row)

        # Analyze with caching
        analysis_result = analyze_backtest_with_cache(
            backtest_data, model_config=model_config, force_refresh=force_refresh,
            request_control=control,
        )

        # Return as JSON
        terminal_status = "completed"
        analysis_result["request_id"] = request_id
        analysis_result["request_status"] = "completed"
        return jsonify(analysis_result)

    except AIRequestCancelled as exc:
        terminal_status = "cancelled"
        app.logger.info(
            "AI request cancelled request_id=%s backtest_id=%s confirmed=%s",
            getattr(control, "request_id", "unknown"), backtest_id,
            bool(control and control.cancellation_confirmed),
        )
        return jsonify({
            "error": str(exc), "status": "cancelled",
            "request_id": getattr(control, "request_id", None),
            "provider_cancellation_confirmed": bool(
                control and control.cancellation_confirmed
            ),
        }), 409
    except AIRequestTimedOut as exc:
        terminal_status = "timed_out"
        return jsonify({
            "error": str(exc), "status": "timed_out",
            "request_id": getattr(control, "request_id", None),
        }), 408
    except Exception as e:
        print(f"AI Analysis failed: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500
    finally:
        if control is not None:
            AI_REQUESTS.finish(control, terminal_status)


@app.route('/api/analysis/backtest/<int:backtest_id>/cancel', methods=['POST'])
def api_cancel_backtest_analysis(backtest_id):
    """Signal and close one explicitly identified foreground provider request."""
    from ai_requests import AI_REQUESTS

    payload = request.get_json(silent=True) or {}
    request_id = str(payload.get("request_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", request_id):
        return jsonify({"error": "A valid request_id is required"}), 400
    status = AI_REQUESTS.cancel(request_id, backtest_id)
    if status is None:
        return jsonify({"error": "AI request not found", "status": "not_found"}), 404
    app.logger.info(
        "AI cancellation requested request_id=%s backtest_id=%s confirmed=%s",
        request_id, backtest_id, status["provider_cancellation_confirmed"],
    )
    return jsonify(status)


@app.route('/api/analysis/backtest/<int:backtest_id>/stored')
def api_stored_backtest_analysis(backtest_id):
    """Return the single persisted analysis without invoking an AI provider."""
    unavailable = _ai_schema_unavailable_response()
    if unavailable:
        return unavailable
    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404
    include_stale = request.args.get("include_stale", "false").lower()
    if include_stale not in {"true", "false"}:
        return jsonify({"error": "include_stale must be true or false"}), 400
    from analysis_service import inspect_persisted_analysis
    analysis, metadata = inspect_persisted_analysis(
        dict(row), include_stale=include_stale == "true"
    )
    if analysis is None:
        return jsonify({"error": "No current stored AI analysis"}), 404
    analysis["stored_analysis"] = metadata
    return jsonify(analysis)


@app.route('/api/analysis/backtest/<int:backtest_id>/stored/status')
def api_stored_backtest_analysis_status(backtest_id):
    """Detect the one stored analysis and report current/stale metadata for the UI."""
    unavailable = _ai_schema_unavailable_response()
    if unavailable:
        return unavailable
    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404
    from analysis_service import inspect_persisted_analysis
    analysis, metadata = inspect_persisted_analysis(dict(row), include_stale=True)
    if analysis is None or metadata is None:
        return jsonify({"available": False, "current": False, "status": "none"})
    return jsonify(metadata)


@app.route('/api/analysis/backtest/<int:backtest_id>/robustness')
def api_analyze_robustness(backtest_id):
    """Return deterministic validation without invoking an AI provider."""
    conn = database.get_db_connection()
    try:
        row = conn.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({"error": "Backtest not found"}), 404
    json_path = row["json_file_path"]
    if not json_path or not Path(json_path).is_file():
        return jsonify({"error": "Stored result artifact is unavailable"}), 404
    try:
        payload = json.loads(Path(json_path).read_text(encoding="utf-8"))
        strategy_result = extract_strategy_result(payload, row["strategy_name"])
        validation_data = validation.run_all(strategy_result, config=None)
        validation.validate_result_contract(validation_data)
    except (OSError, ValueError, KeyError, validation.ValidationContractError) as exc:
        return jsonify({"error": f"Robustness evidence is unavailable: {exc}"}), 422
    return jsonify({
        "evidence_stage": "backtest_only",
        "deterministic_validation": validation_data,
        "message": "Model-authored robustness and live-confidence scores were retired; these deterministic tests are authoritative."
    })


@app.route('/api/analysis/<int:backtest_id>/chat', methods=['GET', 'POST'])
def api_chat_with_analysis(backtest_id):
    """
    GET /api/analysis/<id>/chat - Get conversation history
    POST /api/analysis/<id>/chat - Send message
    Body: {"message": "Why is the win rate so high?", "session_id": "abc123"}
    """
    unavailable = _ai_schema_unavailable_response()
    if unavailable:
        return unavailable
    from analysis_service import ConversationManager

    if request.method == 'GET':
        try:
            # Get conversation history
            session_id = request.args.get('session_id')

            if not session_id:
                return jsonify({"error": "session_id is required"}), 400

            conn = database.get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                """SELECT role, content, created_at
                   FROM analysis_conversations
                   WHERE backtest_id = ? AND session_id = ?
                   ORDER BY created_at ASC""",
                (backtest_id, session_id)
            )
            messages = cursor.fetchall()
            conn.close()

            return jsonify([dict(m) for m in messages])

        except Exception as e:
            return jsonify({"error": str(e)}), 500

    else:  # POST
        try:
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return jsonify({"error": "A JSON object is required"}), 400
            message = data.get('message')
            session_id = data.get('session_id', 'default')

            if not isinstance(message, str) or not message.strip():
                return jsonify({"error": "message is required"}), 400
            message = message.strip()
            if len(message) > 2000:
                return jsonify({"error": "message must not exceed 2000 characters"}), 400
            if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id):
                return jsonify({"error": "session_id is invalid"}), 400

            # Get backtest data
            conn = database.get_db_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM backtests WHERE id = ?", (backtest_id,))
            row = cursor.fetchone()

            if not row:
                conn.close()
                return jsonify({"error": "Backtest not found"}), 404

            backtest_data = dict(row)

            # Get conversation history
            cursor.execute(
                """SELECT role, content FROM (
                       SELECT id, role, content FROM analysis_conversations
                       WHERE backtest_id = ? AND session_id = ?
                       ORDER BY id DESC LIMIT 16
                   ) ORDER BY id ASC""",
                (backtest_id, session_id)
            )
            history_rows = cursor.fetchall()
            history = [dict(h) for h in history_rows]

            # Generate response
            conversation_manager = ConversationManager()
            response = conversation_manager.chat(
                user_message=message,
                backtest_data=backtest_data,
                history=history
            )

            # Store conversation in database
            for msg in [
                ('user', message),
                ('assistant', response["text"])
            ]:
                cursor.execute(
                    """INSERT INTO analysis_conversations
                       (backtest_id, session_id, role, content)
                       VALUES (?, ?, ?, ?)""",
                    (backtest_id, session_id, msg[0], msg[1])
                )

            conn.commit()
            conn.close()

            return jsonify({
                "response": response["text"], "citations": response["citations"],
                "evidence_views": response.get("evidence_views", []),
            })

        except Exception as e:
            print(f"Chat failed: {e}")
            import traceback
            traceback.print_exc()
            return jsonify({"error": str(e)}), 500


@app.route('/api/analysis/usage')
def api_analysis_usage():
    """
    GET /api/analysis/usage

    Returns today's usage statistics for cost monitoring.
    """
    unavailable = _ai_schema_unavailable_response()
    if unavailable:
        return unavailable
    try:
        from datetime import date

        today = date.today()

        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM analysis_usage WHERE date = ?",
            (str(today),)
        )
        stats = cursor.fetchone()
        conn.close()

        if stats:
            return jsonify(dict(stats))
        else:
            return jsonify({
                "date": str(today),
                "analyses_count": 0,
                "tokens_used": 0,
                "cost_usd": 0.0,
                "anthropic_count": 0,
                "openai_count": 0,
                "local_count": 0,
                "openrouter_count": 0,
                "cache_hits": 0,
                "cache_misses": 0
            })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/analysis/expert-prompt')
def api_get_expert_prompt():
    """
    GET /api/analysis/expert-prompt

    Returns the expert system prompt used for AI analysis.
    Useful for transparency and debugging.
    """
    try:
        from analysis_service import GROUNDED_SYSTEM_PROMPT
        return jsonify({"prompt": GROUNDED_SYSTEM_PROMPT})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


app.extensions["mcp_dispatch"] = {
    "start_backtest": _start_run,
    "start_batch": _start_batch,
    "abort_backtest": lambda args: api_abort_backtest(args["job_id"]),
}


if __name__ == '__main__':
    # Deployment applies migrations before services start. This is a read-only
    # safety gate so the debug reloader/request path can never mutate schema.
    database.require_schema_current()
    
    from web_runtime import run_web

    port = int(os.getenv('WEB_PORT', CONFIG.web_port))
    host = os.getenv('WEB_HOST', CONFIG.web_host)
    run_web(app, host, port, maintenance)
