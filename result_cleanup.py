"""Bounded result browsing and previewed, auditable cleanup operations."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import uuid

import CONFIG
import database
import job_logs
import results_manager
from strategy_inventory import get_strategy_inventory


MAX_PAGE_SIZE = 100
MAX_SELECTION_SIZE = 10000
CONFIRMATION_THRESHOLD = 25
ACTIVE_JOB_STATUSES = {"queued", "started"}
ACTIVE_BATCH_STATUSES = {"queued", "started", "running", "pending"}
ALLOWED_GRADES = {"A+", "A", "B", "C", "D", "F", "F*", "N/A"}
SORT_COLUMNS = {
    "id": "b.id",
    "run_date": "b.run_date",
    "strategy": "b.strategy_name",
    "timeframe": "b.timeframe",
    "score": "b.performance_score",
    "overall": "overall_score",
    "trades": "b.total_trades",
    "profit": "b.profit_total_pct",
    "sharpe": "b.sharpe",
    "drawdown": "b.max_drawdown_account",
}


class CleanupConflict(RuntimeError):
    """Raised when mutable state no longer matches a cleanup preview."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _table_exists(connection, table):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _normalise_filters(filters):
    values = dict(filters or {})
    grades = values.get("grades") or []
    if isinstance(grades, str):
        grades = [item.strip() for item in grades.split(",") if item.strip()]
    unknown = set(grades) - ALLOWED_GRADES
    if unknown:
        raise ValueError("Invalid grade filter: " + ", ".join(sorted(unknown)))
    values["grades"] = grades
    return values


def _result_where(filters):
    filters = _normalise_filters(filters)
    clauses = []
    parameters = []
    query = str(filters.get("q") or "").strip()
    if query:
        clauses.append("LOWER(b.strategy_name) LIKE ? ESCAPE '\\'")
        escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        parameters.append(f"%{escaped}%")
    timeframe = str(filters.get("timeframe") or "").strip()
    if timeframe:
        clauses.append("b.timeframe = ?")
        parameters.append(timeframe)
    market = str(filters.get("market_type") or "").strip()
    if market:
        clauses.append("COALESCE(b.effective_market_type, 'unknown') = ?")
        parameters.append(market)
    if filters.get("date_from"):
        clauses.append("b.run_date >= ?")
        parameters.append(str(filters["date_from"]))
    if filters.get("date_to"):
        clauses.append("b.run_date <= ?")
        parameters.append(str(filters["date_to"]) + " 23:59:59")
    for key, operator in (("min_score", ">="), ("max_score", "<=")):
        value = filters.get(key)
        if value not in (None, ""):
            clauses.append(f"b.performance_score {operator} ?")
            parameters.append(float(value))
    profitability = str(filters.get("profitability") or "").strip()
    if profitability:
        predicates = {"profitable": "> 0", "unprofitable": "< 0", "zero": "= 0"}
        if profitability not in predicates:
            raise ValueError("Invalid profitability filter")
        clauses.append(f"b.profit_total_pct {predicates[profitability]}")

    grade_clauses = []
    for grade in filters["grades"]:
        if grade == "F*":
            grade_clauses.append("(b.score_status = 'rejected' OR b.score_grade = 'F*')")
        elif grade == "F":
            grade_clauses.append("(b.score_grade = 'F' AND COALESCE(b.score_status, '') != 'rejected')")
        elif grade == "N/A":
            grade_clauses.append("(b.score_status = 'unavailable' OR b.performance_score IS NULL)")
        else:
            grade_clauses.append("b.score_grade = ?")
            parameters.append(grade)
    if grade_clauses:
        clauses.append("(" + " OR ".join(grade_clauses) + ")")
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", parameters


def query_results(filters=None, page=1, per_page=50, sort="run_date", direction="desc", *, favorites_only=False):
    """Return one bounded page and pagination metadata."""
    page = max(1, int(page or 1))
    per_page = int(per_page or 50)
    if per_page < 1 or per_page > MAX_PAGE_SIZE:
        raise ValueError(f"per_page must be between 1 and {MAX_PAGE_SIZE}")
    if sort not in SORT_COLUMNS:
        raise ValueError("Invalid result sort")
    direction = str(direction or "desc").lower()
    if direction not in {"asc", "desc"}:
        raise ValueError("Invalid sort direction")
    where, parameters = _result_where(filters)
    source = (
        " FROM backtests b LEFT JOIN strategy_favorites f"
        " ON f.strategy_name = b.strategy_name AND f.timeframe = b.timeframe"
    )
    if favorites_only:
        where += (" AND " if where else " WHERE ") + "f.strategy_name IS NOT NULL"
    connection = database.get_db_connection()
    try:
        total = int(connection.execute(
            "SELECT COUNT(*)" + source + where, parameters
        ).fetchone()[0])
        rows = connection.execute(
            """SELECT b.*, f.strategy_name IS NOT NULL AS favorite,
                      json_extract(active.components_json, '$.league.overall') AS overall_score,
                      json_extract(active.components_json, '$.league.status') AS overall_status"""
            + source + database.ACTIVE_SCORE_JOIN + where
            + f" ORDER BY {SORT_COLUMNS[sort]} {direction.upper()}"
            + (" NULLS LAST" if sort == "overall" else "")
            + ", b.id DESC LIMIT ? OFFSET ?",
            (*parameters, per_page, (page - 1) * per_page),
        ).fetchall()
        return {
            "results": [dict(row) for row in rows],
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": max(1, (total + per_page - 1) // per_page),
        }
    finally:
        connection.close()


def matching_result_ids(filters=None):
    """Resolve a filter to an immutable, size-limited result ID snapshot."""
    where, parameters = _result_where(filters)
    connection = database.get_db_connection()
    try:
        rows = connection.execute(
            "SELECT b.id FROM backtests b" + where + " ORDER BY b.id", parameters
        ).fetchall()
        if len(rows) > MAX_SELECTION_SIZE:
            raise ValueError(f"Selection exceeds the {MAX_SELECTION_SIZE} result safety limit")
        return [int(row["id"]) for row in rows]
    finally:
        connection.close()


def _resolved_file(path_value, roots):
    if not path_value:
        return None, "missing path"
    path = Path(path_value)
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        return None, f"missing or unreadable: {exc}"
    allowed = False
    for root in roots:
        try:
            resolved.relative_to(Path(root).resolve())
            allowed = True
            break
        except ValueError:
            continue
    if not allowed:
        return None, "outside approved root"
    if path.is_symlink() or not resolved.is_file():
        return None, "not a normal file"
    return resolved, None


def _artifact_impact(connection, rows, selected_ids):
    columns = (
        ("json_file_path", [CONFIG.trade_data_jsons_dir]),
        ("strategy_file_path", [CONFIG.strategy_and_config_dir]),
        ("config_file_path", [CONFIG.strategy_and_config_dir]),
        ("origin_zip_path", [CONFIG.freqtrade_results_dir]),
    )
    impacts = []
    placeholders = ",".join("?" for _ in selected_ids)
    for column, roots in columns:
        for stored_path in sorted({row[column] for row in rows if row[column]}):
            referenced = connection.execute(
                f"SELECT COUNT(*) FROM backtests WHERE {column} = ? AND id NOT IN ({placeholders})",
                (stored_path, *selected_ids),
            ).fetchone()[0]
            resolved, reason = _resolved_file(stored_path, roots)
            impacts.append({
                "kind": column,
                "path": stored_path,
                "eligible": referenced == 0 and reason is None,
                "retained_references": int(referenced),
                "bytes": resolved.stat().st_size if resolved else 0,
                "reason": "shared by retained results" if referenced else reason,
            })
    return impacts


def _active_blockers(connection, strategies):
    if not strategies:
        return []
    placeholders = ",".join("?" for _ in strategies)
    blockers = [dict(row) for row in connection.execute(
        f"SELECT 'job' AS kind, id, strategy_name, status FROM backtest_jobs "
        f"WHERE strategy_name IN ({placeholders}) AND status IN ('queued', 'started')",
        strategies,
    ).fetchall()]
    blockers.extend(dict(row) for row in connection.execute(
        f"SELECT 'batch-item' AS kind, CAST(i.id AS TEXT) AS id, i.strategy_name, i.status "
        f"FROM backtest_batch_items i JOIN backtest_batches b ON b.id = i.batch_id "
        f"WHERE i.strategy_name IN ({placeholders}) "
        "AND (i.status IN ('pending', 'queued', 'started', 'running') "
        "OR b.status IN ('queued', 'started', 'running'))",
        strategies,
    ).fetchall())
    return blockers


def _job_impact(connection, selected_ids):
    placeholders = ",".join("?" for _ in selected_ids)
    candidates = connection.execute(
        f"SELECT DISTINCT j.* FROM backtest_jobs j LEFT JOIN backtests b ON b.job_id = j.id "
        f"WHERE j.result_id IN ({placeholders}) OR b.id IN ({placeholders})",
        (*selected_ids, *selected_ids),
    ).fetchall()
    terminal, partial = [], []
    selected = set(selected_ids)
    for job in candidates:
        owned = {int(row[0]) for row in connection.execute(
            "SELECT id FROM backtests WHERE job_id = ? OR id = ?",
            (job["id"], job["result_id"]),
        ).fetchall()}
        item = {
            "id": job["id"], "status": job["status"],
            "result_ids": sorted(owned), "log_file_path": job["log_file_path"],
        }
        if owned and owned.issubset(selected) and job["status"] not in ACTIVE_JOB_STATUSES:
            terminal.append(item)
        else:
            partial.append(item)
    return terminal, partial


def _dependency_counts(connection, selected_ids):
    placeholders = ",".join("?" for _ in selected_ids)
    counts = {}
    for table in (
        "trades", "backtest_scores", "analysis_runs", "backtest_analyses",
        "analysis_cache", "analysis_conversations",
    ):
        if _table_exists(connection, table):
            counts[table] = int(connection.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE backtest_id IN ({placeholders})',
                selected_ids,
            ).fetchone()[0])
    return counts


def _source_impact(connection, rows, selected_ids, blockers):
    inventory = {str(row.get("coverage_name")): row for row in get_strategy_inventory()}
    inventory.update({str(row.get("name")): row for row in get_strategy_inventory()})
    selected = set(selected_ids)
    blocked_names = {item["strategy_name"] for item in blockers}
    result = []
    for strategy_name in sorted({row["strategy_name"] for row in rows}):
        remaining = int(connection.execute(
            "SELECT COUNT(*) FROM backtests WHERE strategy_name = ? AND id NOT IN ("
            + ",".join("?" for _ in selected) + ")",
            (strategy_name, *sorted(selected)),
        ).fetchone()[0])
        item = inventory.get(strategy_name)
        source = Path(CONFIG.strategies_dir) / str(item.get("filename")) if item else None
        resolved, reason = _resolved_file(source, [CONFIG.strategies_dir]) if source else (None, "not in active inventory")
        stored_hashes = {
            str(row["strategy_source_hash"]) for row in rows
            if row["strategy_name"] == strategy_name and row["strategy_source_hash"]
        }
        current_hash = _sha256(resolved) if resolved else None
        if remaining:
            reason = "retained results remain"
        elif strategy_name in blocked_names:
            reason = "active job or batch item"
        elif not stored_hashes:
            reason = "no stored source hash"
        elif stored_hashes != {current_hash}:
            reason = "source hash is modified or ambiguous"
        result.append({
            "strategy_name": strategy_name,
            "path": str(resolved or source or ""),
            "source_hash": current_hash,
            "eligible": reason is None,
            "reason": reason,
        })
    return result


def create_preview(
    result_ids=None, filters=None, excluded_ids=None, retire_sources=False,
    initiated_by=None,
):
    """Persist and return the exact impact of one proposed cleanup."""
    if result_ids is None:
        result_ids = matching_result_ids(filters)
        excluded = {int(value) for value in (excluded_ids or [])}
        result_ids = [value for value in result_ids if value not in excluded]
    selected_ids = sorted({int(value) for value in (result_ids or [])})
    if not selected_ids:
        raise ValueError("Select at least one result")
    if len(selected_ids) > MAX_SELECTION_SIZE:
        raise ValueError(f"Selection exceeds the {MAX_SELECTION_SIZE} result safety limit")
    placeholders = ",".join("?" for _ in selected_ids)
    connection = database.get_db_connection()
    try:
        rows = connection.execute(
            f"SELECT * FROM backtests WHERE id IN ({placeholders}) ORDER BY id", selected_ids
        ).fetchall()
        found = {int(row["id"]) for row in rows}
        if found != set(selected_ids):
            raise ValueError("One or more selected results no longer exist")
        strategies = sorted({row["strategy_name"] for row in rows})
        blockers = _active_blockers(connection, strategies)
        artifacts = _artifact_impact(connection, rows, selected_ids)
        terminal_jobs, partial_jobs = _job_impact(connection, selected_ids)
        sources = _source_impact(connection, rows, selected_ids, blockers)
        preview = {
            "result_ids": selected_ids,
            "result_count": len(selected_ids),
            "strategy_count": len(strategies),
            "strategies": strategies,
            "results": [
                {"id": row["id"], "strategy_name": row["strategy_name"], "timeframe": row["timeframe"],
                 "score": row["performance_score"], "grade": row["score_grade"]}
                for row in rows
            ],
            "dependencies": _dependency_counts(connection, selected_ids),
            "artifacts": artifacts,
            "eligible_bytes": sum(item["bytes"] for item in artifacts if item["eligible"]),
            "terminal_jobs": terminal_jobs,
            "partial_jobs_retained": partial_jobs,
            "active_blockers": blockers,
            "source_retirement": sources,
            "retire_sources": bool(retire_sources),
            "requires_typed_confirmation": len(selected_ids) >= CONFIRMATION_THRESHOLD or bool(retire_sources),
            "confirmation_phrase": f"DELETE {len(selected_ids)} RESULTS",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        operation_id = str(uuid.uuid4())
        preview["operation_id"] = operation_id
        connection.execute(
            "INSERT INTO result_cleanup_operations "
            "(id, status, result_ids_json, preview_json, retire_sources, initiated_by) "
            "VALUES (?, 'previewed', ?, ?, ?, ?)",
            (operation_id, _json(selected_ids), _json(preview), int(bool(retire_sources)), initiated_by),
        )
        connection.commit()
        return preview
    finally:
        connection.close()


def get_operation(operation_id):
    connection = database.get_db_connection()
    try:
        row = connection.execute(
            "SELECT * FROM result_cleanup_operations WHERE id = ?", (operation_id,)
        ).fetchone()
        if not row:
            return None
        value = dict(row)
        value["preview"] = json.loads(value.pop("preview_json"))
        value["result"] = json.loads(value.pop("result_json")) if value.get("result_json") else None
        value.pop("result_json", None)
        value["result_ids"] = json.loads(value.pop("result_ids_json"))
        return value
    finally:
        connection.close()


def list_operations(limit=50):
    connection = database.get_db_connection()
    try:
        rows = connection.execute(
            "SELECT id, status, retire_sources, created_at, started_at, completed_at, "
            "error_message, initiated_by, result_ids_json FROM result_cleanup_operations "
            "ORDER BY created_at DESC LIMIT ?", (min(max(int(limit), 1), 100),)
        ).fetchall()
        return [{**dict(row), "result_count": len(json.loads(row["result_ids_json"] or "[]"))}
                for row in rows]
    finally:
        connection.close()


def _retire_source(operation_id, item):
    source, reason = _resolved_file(item["path"], [CONFIG.strategies_dir])
    if reason:
        raise CleanupConflict(f"{item['strategy_name']}: {reason}")
    current_hash = _sha256(source)
    if current_hash != item["source_hash"]:
        raise CleanupConflict(f"{item['strategy_name']}: source changed after preview")
    retired_root = Path(getattr(CONFIG, "retired_strategies_dir", Path(CONFIG.strategies_dir) / "retired"))
    destination = retired_root / datetime.now().strftime("%Y%m%d") / operation_id / source.name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise CleanupConflict(f"Retirement destination already exists: {destination}")
    shutil.move(str(source), str(destination))
    connection = database.get_db_connection()
    try:
        connection.execute(
            "INSERT INTO retired_strategy_sources "
            "(cleanup_operation_id, strategy_name, original_path, retired_path, source_hash) "
            "VALUES (?, ?, ?, ?, ?)",
            (operation_id, item["strategy_name"], str(source), str(destination), current_hash),
        )
        connection.commit()
    finally:
        connection.close()
    return {"strategy_name": item["strategy_name"], "from": str(source), "to": str(destination)}


def execute_cleanup(operation_id, confirmation, redis_connection=None):
    """Execute only the immutable IDs contained in a persisted preview."""
    operation = get_operation(operation_id)
    if not operation:
        raise ValueError("Cleanup operation not found")
    if operation["status"] == "completed":
        return operation["result"]
    if operation["status"] not in {"previewed"}:
        raise CleanupConflict(f"Cleanup operation is {operation['status']}")
    preview = operation["preview"]
    if confirmation != preview["confirmation_phrase"]:
        raise ValueError("Confirmation phrase does not match the preview")
    selected_ids = operation["result_ids"]
    connection = database.get_db_connection()
    try:
        placeholders = ",".join("?" for _ in selected_ids)
        existing = {int(row[0]) for row in connection.execute(
            f"SELECT id FROM backtests WHERE id IN ({placeholders})", selected_ids
        ).fetchall()}
        if existing != set(selected_ids):
            raise CleanupConflict("Selected results changed after preview; create a new preview")
        blockers = _active_blockers(connection, preview["strategies"])
        if blockers:
            raise CleanupConflict("An affected strategy has an active job or batch item")
        try:
            connection.executemany(
                "INSERT INTO cleanup_strategy_locks(strategy_name, cleanup_operation_id) VALUES (?, ?)",
                [(strategy, operation_id) for strategy in preview["strategies"]],
            )
        except Exception as exc:
            connection.rollback()
            raise CleanupConflict("An affected strategy is already locked for cleanup") from exc
        connection.execute(
            "UPDATE result_cleanup_operations SET status='running', started_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND status='previewed'", (operation_id,)
        )
        connection.commit()
    finally:
        connection.close()

    errors = []
    removed_artifacts = []
    retired_sources = []
    deleted_jobs = []
    try:
        artifact_paths = database.delete_backtests(selected_ids)
        cleanup = results_manager.remove_unreferenced_artifacts(artifact_paths)
        removed_artifacts.extend(cleanup["removed"])
        errors.extend(cleanup["errors"])

        zip_paths = [item["path"] for item in preview["artifacts"]
                     if item["kind"] == "origin_zip_path" and item["eligible"]]
        zip_cleanup = results_manager.remove_files_within(zip_paths, [CONFIG.freqtrade_results_dir])
        removed_artifacts.extend(zip_cleanup["removed"])
        errors.extend(zip_cleanup["errors"])

        for job in preview["terminal_jobs"]:
            row = database.get_job(job["id"])
            if row and row["status"] not in ACTIVE_JOB_STATUSES:
                if row["log_file_path"]:
                    log_cleanup = results_manager.remove_files_within(
                        [row["log_file_path"]], [CONFIG.logs_dir]
                    )
                    removed_artifacts.extend(log_cleanup["removed"])
                    errors.extend(log_cleanup["errors"])
                if redis_connection is not None:
                    try:
                        redis_connection.delete(*job_logs.keys(job['id']))
                    except Exception as exc:  # Redis logs are auxiliary.
                        errors.append(f"Redis log {job['id']}: {exc}")
                database.delete_job(job["id"])
                deleted_jobs.append(job["id"])

        if operation["retire_sources"]:
            for item in preview["source_retirement"]:
                if not item["eligible"]:
                    continue
                try:
                    current = database.get_db_connection()
                    try:
                        remaining = current.execute(
                            "SELECT COUNT(*) FROM backtests WHERE strategy_name = ?",
                            (item["strategy_name"],),
                        ).fetchone()[0]
                    finally:
                        current.close()
                    if remaining:
                        raise CleanupConflict(
                            f"{item['strategy_name']}: retained results appeared after preview"
                        )
                    retired_sources.append(_retire_source(operation_id, item))
                except Exception as exc:
                    errors.append(str(exc))

        connection = database.get_db_connection()
        try:
            connection.execute("PRAGMA optimize")
        finally:
            connection.close()
        result = {
            "operation_id": operation_id,
            "status": "partial" if errors else "completed",
            "deleted_result_ids": selected_ids,
            "deleted_jobs": deleted_jobs,
            "removed_artifacts": sorted(set(removed_artifacts)),
            "retired_sources": retired_sources,
            "retained_artifacts": [item for item in preview["artifacts"] if not item["eligible"]],
            "errors": errors,
        }
    except Exception as exc:
        result = {"operation_id": operation_id, "status": "failed", "errors": [str(exc)]}

    connection = database.get_db_connection()
    try:
        connection.execute(
            "UPDATE result_cleanup_operations SET status=?, result_json=?, completed_at=CURRENT_TIMESTAMP, "
            "error_message=? WHERE id=?",
            (result["status"], _json(result), "; ".join(result["errors"]) or None, operation_id),
        )
        connection.execute(
            "DELETE FROM cleanup_strategy_locks WHERE cleanup_operation_id = ?",
            (operation_id,),
        )
        connection.commit()
    finally:
        connection.close()
    if result["status"] == "failed":
        raise CleanupConflict(result["errors"][0])
    return result


def retry_cleanup(operation_id):
    """Retry only filesystem/source work from a partial cleanup manifest."""
    operation = get_operation(operation_id)
    if not operation or operation["status"] != "partial":
        raise CleanupConflict("Only partial cleanup operations can be retried")
    preview = operation["preview"]
    previous = operation["result"] or {}
    removed = set(previous.get("removed_artifacts") or [])
    retired = list(previous.get("retired_sources") or [])
    errors = []
    root_by_kind = {
        "json_file_path": [CONFIG.trade_data_jsons_dir],
        "strategy_file_path": [CONFIG.strategy_and_config_dir],
        "config_file_path": [CONFIG.strategy_and_config_dir],
        "origin_zip_path": [CONFIG.freqtrade_results_dir],
    }
    for item in preview["artifacts"]:
        if not item["eligible"] or item["path"] in removed:
            continue
        cleanup = results_manager.remove_files_within(
            [item["path"]], root_by_kind[item["kind"]]
        )
        removed.update(cleanup["removed"])
        errors.extend(cleanup["errors"])
    for job in preview["terminal_jobs"]:
        log_path = job.get("log_file_path")
        if not log_path or log_path in removed:
            continue
        cleanup = results_manager.remove_files_within([log_path], [CONFIG.logs_dir])
        removed.update(cleanup["removed"])
        errors.extend(cleanup["errors"])
    retired_names = {item["strategy_name"] for item in retired}
    if operation["retire_sources"]:
        for item in preview["source_retirement"]:
            if not item["eligible"] or item["strategy_name"] in retired_names:
                continue
            try:
                connection = database.get_db_connection()
                try:
                    remaining = connection.execute(
                        "SELECT COUNT(*) FROM backtests WHERE strategy_name=?",
                        (item["strategy_name"],),
                    ).fetchone()[0]
                finally:
                    connection.close()
                if remaining:
                    raise CleanupConflict("Retained results prevent source retirement")
                retired.append(_retire_source(operation_id, item))
            except Exception as exc:
                errors.append(str(exc))
    result = {
        **previous,
        "status": "partial" if errors else "completed",
        "removed_artifacts": sorted(removed),
        "retired_sources": retired,
        "previous_errors": previous.get("errors") or [],
        "errors": errors,
    }
    connection = database.get_db_connection()
    try:
        connection.execute(
            "UPDATE result_cleanup_operations SET status=?, result_json=?, completed_at=CURRENT_TIMESTAMP, "
            "error_message=? WHERE id=?",
            (result["status"], _json(result), "; ".join(errors) or None, operation_id),
        )
        connection.commit()
    finally:
        connection.close()
    return result


def recover_interrupted_cleanup(operation_id):
    """Release a stale running lock after determining the atomic DB outcome."""
    operation = get_operation(operation_id)
    if not operation or operation["status"] != "running":
        raise CleanupConflict("Only running cleanup operations can be recovered")
    connection = database.get_db_connection()
    try:
        ids = operation["result_ids"]
        placeholders = ",".join("?" for _ in ids)
        remaining = int(connection.execute(
            f"SELECT COUNT(*) FROM backtests WHERE id IN ({placeholders})", ids
        ).fetchone()[0])
        if remaining not in {0, len(ids)}:
            raise CleanupConflict("Mixed result state requires manual database recovery")
        status = "failed" if remaining == len(ids) else "partial"
        result = None if remaining else {
            "operation_id": operation_id, "status": "partial",
            "deleted_result_ids": ids, "deleted_jobs": [], "removed_artifacts": [],
            "retired_sources": [], "retained_artifacts": [],
            "errors": ["Recovered after interruption; filesystem reconciliation required"],
        }
        connection.execute(
            "UPDATE result_cleanup_operations SET status=?, result_json=?, completed_at=CURRENT_TIMESTAMP, "
            "error_message=? WHERE id=?",
            (status, _json(result) if result else None, "Recovered interrupted operation", operation_id),
        )
        connection.execute(
            "DELETE FROM cleanup_strategy_locks WHERE cleanup_operation_id=?", (operation_id,)
        )
        connection.commit()
        return {"operation_id": operation_id, "status": status, "remaining_results": remaining}
    finally:
        connection.close()


def list_retired_sources():
    connection = database.get_db_connection()
    try:
        return [dict(row) for row in connection.execute(
            "SELECT * FROM retired_strategy_sources ORDER BY retired_at DESC"
        ).fetchall()]
    finally:
        connection.close()


def restore_retired_source(retired_id):
    """Restore one retired source if neither path nor content has changed."""
    connection = database.get_db_connection()
    try:
        row = connection.execute(
            "SELECT * FROM retired_strategy_sources WHERE id=? AND restored_at IS NULL",
            (int(retired_id),),
        ).fetchone()
        if not row:
            raise ValueError("Active retired source not found")
        retired, reason = _resolved_file(
            row["retired_path"],
            [getattr(CONFIG, "retired_strategies_dir", Path(CONFIG.strategies_dir) / "retired")],
        )
        if reason or _sha256(retired) != row["source_hash"]:
            raise CleanupConflict("Retired source is missing, unsafe, or modified")
        destination = Path(row["original_path"])
        try:
            destination.resolve().relative_to(Path(CONFIG.strategies_dir).resolve())
        except ValueError as exc:
            raise CleanupConflict("Original strategy path is outside the configured root") from exc
        if destination.exists():
            raise CleanupConflict("Original strategy path is already occupied")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(retired), str(destination))
        connection.execute(
            "UPDATE retired_strategy_sources SET restored_at=CURRENT_TIMESTAMP WHERE id=?",
            (int(retired_id),),
        )
        connection.commit()
        return {"id": int(retired_id), "restored_path": str(destination)}
    finally:
        connection.close()
