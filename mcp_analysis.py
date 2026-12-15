"""Non-persistent analysis using the same evidence as the web reports."""

from contextlib import closing
from datetime import timedelta
from pathlib import Path
import statistics

from flask import Blueprint, request

import CONFIG
import database
from comparison_charts import build_equity_history
from mcp_finance import archived_strategy, score_details
from scoring_service import DEFAULT_SCORING_VERSION, config_with_indicator_weights

analysis = Blueprint("mcp_analysis", __name__, url_prefix="/api/mcp")


@analysis.before_request
def local_only():
    """Limit the adapter's helper routes to loopback."""
    if request.remote_addr != "127.0.0.1":
        return {"error": "Local only"}, 403


def _row(result_id):
    with closing(database.get_db_connection()) as db:
        return db.execute("SELECT * FROM backtests WHERE id=?", (result_id,)).fetchone()


@analysis.get("/source/<int:result_id>")
def source(result_id):
    """Only serve archived UTF-8 Python files within the configured directory."""
    row = _row(result_id)
    if row and row["strategy_file_path"]:
        root = Path(CONFIG.strategy_and_config_dir).resolve()
        path = (root / Path(row["strategy_file_path"]).name).resolve()
        if path.is_relative_to(root) and path.suffix == ".py" and path.is_file():
            if path.stat().st_size > 512 * 1024:
                return {"error": "Archive too large"}, 413
            try:
                return {"source": path.read_text(encoding="utf-8")}
            except (OSError, UnicodeError):
                return {"error": "Unreadable archive"}, 422
    return {"error": "Source unavailable"}, 404


@analysis.post("/simulate/<int:result_id>")
def simulate(result_id):
    """Score one run with temporary indicator percentages, without activating a profile."""
    row = _row(result_id)
    if not row:
        return {"error": "Result unavailable"}, 404
    try:
        config = config_with_indicator_weights(request.get_json())
    except ValueError as exc:
        return {"error": str(exc)}, 400
    strategy = archived_strategy(dict(row))
    if not strategy:
        return {"error": "Archive unavailable"}, 404
    score = score_details(dict(row), strategy, config)
    score["source"] = "simulation"
    return {"result_id": result_id, "stored_score": row["performance_score"],
            "simulated_score": score["total_score"], "grade": score["grade"],
            "status": score["status"], "version": DEFAULT_SCORING_VERSION,
            "score_evidence": score,
            "unavailable_reasons": score["unavailable_reasons"]}


def _returns(history, start, days):
    before = max((day for day in history.closes if day < start), default=None)
    balance = history.closes[before] if before else history.starting_balance
    values = []
    for offset in range(days):
        close = history.closes.get(start + timedelta(days=offset), balance)
        if min(close, balance) <= 0:
            raise ValueError("Nonpositive equity")
        values.append(close / balance - 1)
        balance = close
    return values


def correlation(left, right):
    """Calculate Pearson correlation only inside both archives' UTC coverage."""
    if not left or not right:
        raise ValueError("No equity history")
    start, end = max(left.start, right.start), min(left.end, right.end)
    days = (end - start).days + 1
    if not 3 <= days <= 36525:
        raise ValueError("Insufficient or invalid overlap")
    value = statistics.correlation(_returns(left, start, days), _returns(right, start, days))
    return {"start": start.isoformat(), "end": end.isoformat(), "days": days,
            "method": "Pearson correlation of realized UTC daily returns with flat no-close days",
            "limitation": "Shared open positions can produce unrelated close dates. Low correlation does not establish diversification.",
            "mark_to_market": {"status": "unavailable", "reason": "No synchronized wallet valuations"},
            "pearson": value, "partial": (left.start, left.end) != (right.start, right.end)}


@analysis.get("/correlation/<int:left>/<int:right>")
def compare(left, right):
    """Compare two saved daily realized return series."""
    if left == right:
        return {"error": "Choose different results"}, 400
    histories = []
    for result_id in (left, right):
        row = _row(result_id)
        strategy = database._strategy_result_for_row(row) if row else None
        if not strategy:
            return {"error": "Archive unavailable"}, 404
        histories.append(build_equity_history(strategy))
    try:
        return {"result_ids": [left, right], **correlation(*histories)}
    except ValueError:
        return {"error": "Insufficient overlap or no return variation"}, 422
