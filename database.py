import sqlite3
import json
from contextlib import closing
from pathlib import Path

import CONFIG
from migrations.run_migrations import check_schema, run_migrations
from research_evidence import build_unbiased_ranking


class CleanupLockedError(RuntimeError):
    """Raised when queue admission races a result cleanup lock."""


def get_database_path():
    """Return the configured StratScorer SQLite database path."""
    return Path(CONFIG.db_dir) / "stratscorer.db"


def get_db_connection():
    """Open an application connection with foreign-key enforcement enabled."""
    db_path = get_database_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        conn.close()
        raise RuntimeError("SQLite foreign-key enforcement could not be enabled")
    return conn


def init_db():
    """Explicitly initialize or migrate the configured database.

    Kept as a compatibility entry point for tests and operator commands. Runtime
    request and result-ingestion paths must never call this function.
    """
    return run_migrations(get_database_path())


def require_schema_current():
    """Fail without changing the database unless every migration is applied."""
    return check_schema(get_database_path())


def insert_backtest_result(data, campaign_id=None, reuse_existing=True, *, conn=None):
    """
    Insert a backtest result into the database.
    data: dict containing the fields matching the table columns.
    campaign_id: optional campaign to associate with this backtest
    """
    if conn is None:
        with closing(get_db_connection()) as writer, writer:
            writer.execute("BEGIN IMMEDIATE")
            return insert_backtest_result(data, campaign_id, reuse_existing, conn=writer)
    cursor = conn.cursor()

    # A Freqtrade result zip has one stable JSON result file. If that file was
    # already processed for the same strategy/timeframe, return the existing row
    # instead of inserting duplicate metrics and duplicate trades.
    if reuse_existing:
        cursor.execute("""
            SELECT id FROM backtests
            WHERE strategy_name = ?
              AND timeframe IS ?
              AND json_file_path IS ?
            ORDER BY id DESC
            LIMIT 1
        """, (
            data.get('strategy_name'),
            data.get('timeframe'),
            data.get('json_file_path')
        ))
        existing = cursor.fetchone()
        if existing:
            result_id = existing['id']
            print(f"Backtest result for {data.get('strategy_name')} already exists as id {result_id}.")
            return result_id

    columns = [
        'strategy_name', 'campaign_id', 'job_id', 'timeframe', 'timerange', 'stoploss', 'trailing_stop',
        'total_trades', 'winrate', 'profit_total', 'profit_total_pct', 'profit_factor',
        'max_drawdown_abs', 'max_drawdown_account', 'sharpe', 'sortino', 'calmar',
        'cagr', 'expectancy', 'expectancy_ratio', 'sqn', 'json_file_path', 'strategy_file_path', 'config_file_path',
        'strategy_source_hash', 'strategy_resolver', 'strategy_resolver_version',
        'strategy_metadata_json', 'effective_market_type', 'effective_timeframe',
        'experiment_family', 'evaluation_role', 'trial_id',
        'provenance_identity_hash', 'result_artifact_hash',
        'strategy_artifact_hash', 'config_artifact_hash', 'parameters_json',
        'provenance_json', 'origin_zip_path', 'origin_zip_hash'
    ]

    placeholders = ', '.join(['?'] * len(columns))
    col_names = ', '.join(columns)

    # Use provided campaign_id or get from data
    if campaign_id is None:
        campaign_id = data.get('campaign_id')

    values = [
        data.get('strategy_name'),
        campaign_id,
        data.get('job_id'),
        data.get('timeframe'),
        data.get('timerange'),
        data.get('stoploss'),
        data.get('trailing_stop'),
        data.get('total_trades'),
        data.get('winrate'),
        data.get('profit_total'),
        data.get('profit_total_pct'),
        data.get('profit_factor'),
        data.get('max_drawdown_abs'),
        data.get('max_drawdown_account'),
        data.get('sharpe'),
        data.get('sortino'),
        data.get('calmar'),
        data.get('cagr'),
        data.get('expectancy'),
        data.get('expectancy_ratio'),
        data.get('sqn'),
        data.get('json_file_path'),
        data.get('strategy_file_path'),
        data.get('config_file_path'),
        data.get('strategy_source_hash'),
        data.get('strategy_resolver'),
        data.get('strategy_resolver_version'),
        data.get('strategy_metadata_json'),
        data.get('effective_market_type'),
        data.get('effective_timeframe'),
        data.get('experiment_family'),
        data.get('evaluation_role') or 'research',
        data.get('trial_id'),
        data.get('provenance_identity_hash'),
        data.get('result_artifact_hash'),
        data.get('strategy_artifact_hash'),
        data.get('config_artifact_hash'),
        data.get('parameters_json'),
        data.get('provenance_json'),
        data.get('origin_zip_path'),
        data.get('origin_zip_hash')
    ]

    cursor.execute(f"""
        INSERT INTO backtests ({col_names})
        VALUES ({placeholders})
    """, values)

    return cursor.lastrowid


def save_backtest_analysis(backtest_id, analysis, provenance):
    """Durably store the current AI narrative and its deterministic provenance."""
    classification = analysis.get("strategy_classification") or {}
    facts = {
        fact.get("id"): fact for fact in (analysis.get("evidence_packet") or {}).get("facts", [])
    }
    deterministic_score = (facts.get("score.performance") or {}).get("value")
    verdict = analysis.get("narrative") or analysis.get("overall_verdict") or {}
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO backtest_analyses (
                backtest_id, analysis_json, performance_score, risk_rating,
                overall_verdict, model_used, provider, tokens_used, cost_usd,
                provenance_json, strategy_family, strategy_subfamily,
                family_confidence, family_rationale, source_identity_hash,
                prompt_version, output_schema_version, requested_model, resolved_model,
                upstream_provider, response_id, evidence_schema_version,
                evidence_packet_hash, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(backtest_id) DO UPDATE SET
                analysis_json=excluded.analysis_json,
                performance_score=excluded.performance_score,
                risk_rating=excluded.risk_rating,
                overall_verdict=excluded.overall_verdict,
                model_used=excluded.model_used,
                provider=excluded.provider,
                tokens_used=excluded.tokens_used,
                cost_usd=excluded.cost_usd,
                provenance_json=excluded.provenance_json,
                strategy_family=excluded.strategy_family,
                strategy_subfamily=excluded.strategy_subfamily,
                family_confidence=excluded.family_confidence,
                family_rationale=excluded.family_rationale,
                source_identity_hash=excluded.source_identity_hash,
                prompt_version=excluded.prompt_version,
                output_schema_version=excluded.output_schema_version,
                requested_model=excluded.requested_model,
                resolved_model=excluded.resolved_model,
                upstream_provider=excluded.upstream_provider,
                response_id=excluded.response_id,
                evidence_schema_version=excluded.evidence_schema_version,
                evidence_packet_hash=excluded.evidence_packet_hash,
                updated_at=CURRENT_TIMESTAMP
            """,
            (
                backtest_id,
                json.dumps(analysis, sort_keys=True),
                deterministic_score,
                analysis.get("risk_rating"),
                verdict.get("text") if isinstance(verdict, dict) else verdict,
                analysis.get("model_used"),
                analysis.get("provider"),
                analysis.get("tokens_used"),
                analysis.get("cost_usd"),
                json.dumps(provenance, sort_keys=True),
                classification.get("primary_family"),
                classification.get("subfamily"),
                None,
                classification.get("rationale"),
                provenance.get("source_identity_hash"),
                provenance.get("prompt_version"),
                provenance.get("output_schema_version"),
                (provenance.get("model") or {}).get("requested_model"),
                analysis.get("model_used"),
                analysis.get("upstream_provider"),
                analysis.get("response_id"),
                (analysis.get("evidence_packet") or {}).get("schema_version"),
                (analysis.get("evidence_packet") or {}).get("packet_hash"),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_backtest_analysis(backtest_id):
    """Return the durable current AI interpretation for a result, if present."""
    conn = get_db_connection()
    try:
        return conn.execute(
            "SELECT * FROM backtest_analyses WHERE backtest_id = ?", (backtest_id,)
        ).fetchone()
    finally:
        conn.close()


def get_backtests_by_job(job_id):
    """Return all backtests linked to a job."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM backtests WHERE job_id = ?", (job_id,))
    rows = cursor.fetchall()
    conn.close()
    return rows


def find_backtest_by_result_file(strategy_name, timeframe, json_file_path):
    """Find a backtest row produced from a specific Freqtrade JSON result file."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM backtests
        WHERE strategy_name = ?
          AND timeframe IS ?
          AND json_file_path IS ?
        ORDER BY id DESC
        LIMIT 1
    """, (strategy_name, timeframe, json_file_path))
    row = cursor.fetchone()
    conn.close()
    return row


def find_backtests(strategy_name, timeframes=None):
    """
    Find existing backtests for a strategy, optionally filtered by timeframes.
    Returns rows ordered by most recent first.
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT * FROM backtests WHERE strategy_name = ?"
    params = [strategy_name]

    if timeframes:
        cleaned = [tf for tf in timeframes if tf]
        if cleaned:
            placeholders = ",".join(["?"] * len(cleaned))
            query += f" AND timeframe IN ({placeholders})"
            params.extend(cleaned)

    query += " ORDER BY run_date DESC"
    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()
    return rows


def find_jobs_by_strategy(strategy_name, statuses=None):
    """
    Find backtest jobs for a given strategy.
    Optionally filter by statuses (list/tuple of status strings).
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT * FROM backtest_jobs WHERE strategy_name = ?"
    params = [strategy_name]

    if statuses:
        placeholders = ",".join(["?"] * len(statuses))
        query += f" AND status IN ({placeholders})"
        params.extend(statuses)

    query += " ORDER BY created_at DESC"
    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()
    return rows


def get_similar_job_duration(job, timerange):
    """Return the latest successful run time for the same source, config, and inputs."""
    source_hash = job["strategy_source_hash"]
    metadata = json.loads(job["strategy_metadata_json"] or "{}")
    config_hash = metadata.get("config_hash")
    if not source_hash or not config_hash:
        return None

    with closing(get_db_connection()) as conn:
        row = conn.execute("""
            SELECT unixepoch(j.completed_at) - unixepoch(j.started_at) AS duration
            FROM backtest_jobs j
            JOIN backtests b ON b.id = j.result_id
            WHERE j.strategy_name = ? AND j.timeframe = ?
              AND j.strategy_source_hash = ? AND b.timerange = ?
              AND json_extract(j.strategy_metadata_json, '$.config_hash') = ?
              AND j.status = 'completed' AND j.completed_at > j.started_at
            ORDER BY j.completed_at DESC
            LIMIT 1
        """, (job["strategy_name"], job["timeframe"], source_hash, timerange, config_hash)).fetchone()
    return row["duration"] if row else None


def backfill_backtest_job_ids(grace_minutes=5):
    """
    Try to set job_id on existing backtests using job metadata.

    Strategy:
    1) Direct link via backtest_jobs.result_id.
    2) For remaining backtests with NULL job_id, match jobs by strategy name and timestamp window.
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    updated_direct = 0
    updated_window = 0

    # Step 1: direct link via result_id
    cursor.execute("""
        UPDATE backtests
        SET job_id = (
            SELECT id FROM backtest_jobs WHERE backtest_jobs.result_id = backtests.id
        )
        WHERE job_id IS NULL
          AND id IN (SELECT result_id FROM backtest_jobs WHERE result_id IS NOT NULL)
    """)
    updated_direct = cursor.rowcount

    # Step 2: window-based matching
    cursor.execute("""
        SELECT id, strategy_name, timeframe, created_at, completed_at
        FROM backtest_jobs
        WHERE status IN ('completed', 'failed', 'aborted')
    """)
    jobs = cursor.fetchall()

    for job in jobs:
        created = job['created_at']
        completed = job['completed_at'] or job['created_at']
        # Use SQL datetime helpers for +/- grace window
        cursor.execute(f"""
            UPDATE backtests
            SET job_id = ?
            WHERE job_id IS NULL
              AND strategy_name = ?
              AND run_date >= datetime(?, '-{grace_minutes} minutes')
              AND run_date <= datetime(?, '+{grace_minutes} minutes')
        """, (job['id'], job['strategy_name'], created, completed))
        updated_window += cursor.rowcount

    conn.commit()
    conn.close()
    return {
        "updated_direct": updated_direct,
        "updated_window": updated_window,
        "total_updated": updated_direct + updated_window
    }


def insert_trades(backtest_id, trades_data, *, conn=None):
    """Insert all trades or propagate the error to the owning transaction."""
    if not trades_data:
        return 0
    if conn is None:
        with closing(get_db_connection()) as writer, writer:
            return insert_trades(backtest_id, trades_data, conn=writer)
    cursor = conn.cursor()
    for trade in trades_data:
        cursor.execute("""
            INSERT INTO trades (
                backtest_id, pair, open_date, close_date,
                open_rate, close_rate, amount,
                profit_abs, profit_pct, trade_duration, sell_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            backtest_id,
            trade.get('pair'),
            trade.get('open_date'),
            trade.get('close_date'),
            trade.get('open_rate'),
            trade.get('close_rate'),
            trade.get('amount'),
            trade.get('profit_abs'),
            trade.get('profit_ratio'),  # Note: Freqtrade uses 'profit_ratio'
            trade.get('trade_duration'),
            trade.get('sell_reason') or trade.get('exit_reason')
        ))
    return len(trades_data)


def trade_page(backtest_id, offset, size):
    """Count and fetch one stable page in a single SQLite read transaction."""
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN")
        total = conn.execute("SELECT COUNT(*) FROM trades WHERE backtest_id = ?",
                             (backtest_id,)).fetchone()[0]
        rows = conn.execute("""
            SELECT id AS trade_id, pair, open_date, close_date, profit_abs, profit_pct, trade_duration
            FROM trades WHERE backtest_id = ? ORDER BY open_date, id LIMIT ? OFFSET ?
        """, (backtest_id, size, offset))
        return {"total": total, "items": [dict(row) for row in rows]}


def get_trades(backtest_id, limit=None):
    """Get all trades for a backtest."""
    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT * FROM trades WHERE backtest_id = ? ORDER BY open_date, id"
    if limit:
        query += f" LIMIT {limit}"

    cursor.execute(query, (backtest_id,))
    trades = cursor.fetchall()
    conn.close()
    return trades


# ===== Backtest Job Management Functions =====

def _effective_timeframe(metadata, requested):
    """Preserve the resolved default separately from the execution interval."""
    if metadata and metadata.get("has_informative"):
        return metadata.get("timeframe")
    if not requested or requested == "All" or "," in requested:
        return None
    return requested


def create_job(
    job_id,
    strategy_name,
    timeframe=None,
    log_file_path=None,
    *,
    strategy_metadata=None,
    experiment_family=None,
    evaluation_role="research",
    trial_id=None,
):
    """Create a new backtest job entry."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        _assert_strategies_not_cleanup_locked(conn, [strategy_name])
    except Exception:
        conn.close()
        raise
    cursor.execute("""
        INSERT INTO backtest_jobs (
            id, strategy_name, timeframe, status, log_file_path,
            strategy_source_hash, strategy_resolver, strategy_resolver_version,
            strategy_metadata_json, effective_market_type, effective_timeframe,
            experiment_family, evaluation_role, trial_id
        ) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        job_id, strategy_name, timeframe, log_file_path,
        (strategy_metadata or {}).get('strategy_source_hash'),
        (strategy_metadata or {}).get('resolver'),
        (strategy_metadata or {}).get('resolver_version'),
        json.dumps(strategy_metadata, sort_keys=True) if strategy_metadata else None,
        (strategy_metadata or {}).get('effective_market_type'),
        _effective_timeframe(strategy_metadata, timeframe),
        experiment_family, evaluation_role, trial_id,
    ))
    conn.commit()
    conn.close()


def update_job_strategy_metadata(
    job_id,
    strategy_metadata,
    *,
    experiment_family=None,
    evaluation_role="research",
    trial_id=None,
    batch_item_id=None,
):
    """Persist the exact Freqtrade-resolved identity before execution."""
    with closing(get_db_connection()) as conn, conn:
        if batch_item_id is None:
            row = conn.execute(
                "SELECT timeframe FROM backtest_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT b.timeframes FROM backtest_batches b "
                "JOIN backtest_batch_items i ON i.batch_id = b.id WHERE i.id = ?",
                (batch_item_id,),
            ).fetchone()
        identity = (
            strategy_metadata['strategy_name'],
            strategy_metadata['strategy_source_hash'],
            strategy_metadata['resolver'],
            strategy_metadata['resolver_version'],
            json.dumps(strategy_metadata, sort_keys=True),
            strategy_metadata['effective_market_type'],
            _effective_timeframe(strategy_metadata, row[0] if row else None),
        )
        conn.execute(
            """
            UPDATE backtest_jobs SET
                strategy_name = ?, strategy_source_hash = ?, strategy_resolver = ?,
                strategy_resolver_version = ?, strategy_metadata_json = ?,
                effective_market_type = ?, effective_timeframe = ?,
                experiment_family = COALESCE(?, experiment_family),
                evaluation_role = ?, trial_id = COALESCE(?, trial_id)
            WHERE id = ?
            """,
            (
                *identity,
                experiment_family,
                evaluation_role,
                trial_id,
                job_id,
            ),
        )
        if batch_item_id is not None:
            conn.execute(
                """
                UPDATE backtest_batch_items SET
                    strategy_name = ?, strategy_source_hash = ?, strategy_resolver = ?,
                    strategy_resolver_version = ?, strategy_metadata_json = ?,
                    effective_market_type = ?, effective_timeframe = ?,
                    experiment_family = COALESCE(?, experiment_family),
                    evaluation_role = ?, trial_id = COALESCE(?, trial_id)
                WHERE id = ?
                """,
                (*identity, experiment_family, evaluation_role, trial_id, batch_item_id),
            )


def update_job_status(
    job_id, status, error_message=None, result_id=None,
    terminal_reason_code=None, resource_telemetry=None,
):
    """Update the status of a backtest job."""
    conn = get_db_connection()
    cursor = conn.cursor()

    if status == 'started':
        cursor.execute("""
            UPDATE backtest_jobs
            SET status = ?, started_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, job_id))
    elif status == 'completed':
        cursor.execute("""
            UPDATE backtest_jobs
            SET status = ?, completed_at = CURRENT_TIMESTAMP, result_id = ?
            WHERE id = ?
        """, (status, result_id, job_id))
    elif status in ('failed', 'cut_off', 'aborted', 'canceled'):
        cursor.execute("""
            UPDATE backtest_jobs
            SET status = ?, completed_at = CURRENT_TIMESTAMP, error_message = ?,
                terminal_reason_code = COALESCE(?, terminal_reason_code),
                resource_telemetry_json = COALESCE(?, resource_telemetry_json)
            WHERE id = ?
        """, (
            status, error_message, terminal_reason_code,
            json.dumps(resource_telemetry, sort_keys=True) if resource_telemetry else None,
            job_id,
        ))
    else:
        cursor.execute("""
            UPDATE backtest_jobs
            SET status = ?
            WHERE id = ?
        """, (status, job_id))

    conn.commit()
    conn.close()


def get_job(job_id):
    """Get job details by ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM backtest_jobs WHERE id = ?", (job_id,))
    job = cursor.fetchone()
    conn.close()
    return job


def get_all_jobs(limit=50, offset=0, query=None, status=None):
    """Get filtered jobs, most recent first, with pagination support."""
    conn = get_db_connection()
    cursor = conn.cursor()
    where = []
    params = []
    if query:
        where.append("(strategy_name LIKE ? OR id LIKE ?)")
        pattern = f"%{query}%"
        params.extend([pattern, pattern])
    if status:
        where.append("status = ?")
        params.append(status)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    cursor.execute(
        f"SELECT * FROM backtest_jobs{clause} "
        "ORDER BY created_at DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    jobs = cursor.fetchall()
    conn.close()
    return jobs


def count_jobs(query=None, status=None):
    """Return the number of jobs matching optional activity filters."""
    conn = get_db_connection()
    cursor = conn.cursor()
    where = []
    params = []
    if query:
        where.append("(strategy_name LIKE ? OR id LIKE ?)")
        pattern = f"%{query}%"
        params.extend([pattern, pattern])
    if status:
        where.append("status = ?")
        params.append(status)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    cursor.execute(f"SELECT COUNT(*) as cnt FROM backtest_jobs{clause}", params)
    row = cursor.fetchone()
    conn.close()
    return row['cnt'] if row else 0


def _activity_job_filter_sql(alias, query=None, status=None):
    """Build WHERE SQL and parameters for the unified Activity feed."""
    where = []
    params = []
    if query:
        pattern = f"%{query}%"
        where.append(f"({alias}.strategy_name LIKE ? OR {alias}.id LIKE ?)")
        params.extend([pattern, pattern])
    if status:
        where.append(f"{alias}.status = ?")
        params.append(status)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return clause, params


def _activity_batch_item_filter_sql(item_alias, batch_alias, query=None, status=None):
    """Build WHERE SQL for batch-item rows exposed on Activity."""
    where = []
    params = []
    if query:
        pattern = f"%{query}%"
        where.append(
            f"({item_alias}.strategy_name LIKE ? OR {batch_alias}.id LIKE ?)"
        )
        params.extend([pattern, pattern])
    if status:
        if status == "queued":
            where.append(f"{item_alias}.status IN ('pending','queued') AND {batch_alias}.status != 'enqueue_unknown'")
        elif status == "enqueue_unknown":
            where.append(f"{batch_alias}.status = 'enqueue_unknown'")
        else:
            where.append(f"{item_alias}.status = ?")
            params.append(status)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    return clause, params


def get_activity_entries(limit=50, offset=0, query=None, status=None):
    """Return single jobs and per-strategy batch items for Activity."""
    job_clause, job_params = _activity_job_filter_sql("j", query=query, status=status)
    item_clause, item_params = _activity_batch_item_filter_sql(
        "i", "b", query=query, status=status
    )
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"""
        SELECT * FROM (
            SELECT
                j.id,
                'job' AS activity_type,
                j.strategy_name,
                j.timeframe,
                CASE WHEN json_valid(j.strategy_metadata_json) THEN
                    CASE WHEN json_extract(j.strategy_metadata_json, '$.has_informative')
                         THEN json_extract(j.strategy_metadata_json, '$.timeframe') END
                END AS informative_timeframe,
                j.status,
                j.created_at,
                j.started_at,
                j.completed_at,
                j.error_message,
                j.result_id,
                j.campaign_id,
                j.log_file_path,
                NULL AS total_count,
                NULL AS completed_count,
                NULL AS failed_count,
                NULL AS batch_id,
                NULL AS batch_item_id
            FROM backtest_jobs j
            {job_clause}
            UNION ALL
            SELECT
                b.id || ':' || i.id AS id,
                'batch_item' AS activity_type,
                i.strategy_name,
                b.timeframes AS timeframe,
                CASE WHEN json_valid(i.strategy_metadata_json) THEN
                    CASE WHEN json_extract(i.strategy_metadata_json, '$.has_informative')
                         THEN json_extract(i.strategy_metadata_json, '$.timeframe') END
                END AS informative_timeframe,
                CASE WHEN b.status='enqueue_unknown' THEN b.status
                     WHEN i.status='pending' THEN 'queued' ELSE i.status END AS status,
                b.created_at,
                i.started_at,
                i.completed_at,
                i.error_message,
                NULL AS result_id,
                NULL AS campaign_id,
                b.log_file_path,
                b.total_count,
                b.completed_count,
                b.failed_count,
                b.id AS batch_id,
                i.id AS batch_item_id
            FROM backtest_batch_items i
            JOIN backtest_batches b ON b.id = i.batch_id
            {item_clause}
        )
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
        """,
        (*job_params, *item_params, limit, offset),
    )
    rows = cursor.fetchall()
    conn.close()
    return rows


def count_activity_entries(query=None, status=None):
    """Return the count for the unified Activity feed."""
    job_clause, job_params = _activity_job_filter_sql("j", query=query, status=status)
    item_clause, item_params = _activity_batch_item_filter_sql(
        "i", "b", query=query, status=status
    )
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"""
        SELECT SUM(row_count) AS cnt
        FROM (
            SELECT COUNT(*) AS row_count FROM backtest_jobs j {job_clause}
            UNION ALL
            SELECT COUNT(*) AS row_count
            FROM backtest_batch_items i
            JOIN backtest_batches b ON b.id = i.batch_id
            {item_clause}
        )
        """,
        (*job_params, *item_params),
    )
    row = cursor.fetchone()
    conn.close()
    return row['cnt'] if row and row['cnt'] is not None else 0


def get_strategy_coverage_aggregates():
    """Return per-strategy backtest and job counts without loading history rows."""
    conn = get_db_connection()
    try:
        backtests = conn.execute(
            """
            SELECT strategy_name, COUNT(*) AS total_backtests,
                   MAX(run_date) AS last_tested
            FROM backtests
            GROUP BY strategy_name
            """
        ).fetchall()
        jobs = conn.execute(
            """
            SELECT strategy_name,
                   SUM(CASE WHEN lower(status) IN ('queued', 'started') THEN 1 ELSE 0 END)
                       AS pending_jobs,
                   SUM(CASE WHEN lower(status) IN ('failed', 'aborted', 'canceled', 'cut_off') THEN 1 ELSE 0 END)
                       AS failed_jobs
            FROM (
                SELECT strategy_name, status
                FROM backtest_jobs
                UNION ALL
                SELECT strategy_name,
                       CASE WHEN status = 'pending' THEN 'queued' ELSE status END AS status
                FROM backtest_batch_items
            )
            GROUP BY strategy_name
            """
        ).fetchall()
        return backtests, jobs
    finally:
        conn.close()


def find_backtests_for_job(strategy_name, created_at, timeframe_str=None):
    """
    Attempt to find backtests produced by a given job.
    We match by strategy name and run_date >= job.created_at.
    If timeframe_str is provided and not 'All', we try to match those timeframes.
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    params = [strategy_name, created_at]
    timeframe_clause = ""
    if timeframe_str and timeframe_str.lower() != "all":
        timeframes = [tf.strip() for tf in timeframe_str.split(",") if tf.strip()]
        if timeframes:
            placeholders = ",".join(["?"] * len(timeframes))
            timeframe_clause = f" AND timeframe IN ({placeholders})"
            params.extend(timeframes)

    cursor.execute(f"""
        SELECT * FROM backtests
        WHERE strategy_name = ?
          AND run_date >= ?
          {timeframe_clause}
        ORDER BY run_date DESC
    """, params)
    rows = cursor.fetchall()
    conn.close()
    return rows


# ===== Backtest Cleanup Helpers =====

def get_backtest(result_id):
    """Fetch a single backtest row by ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM backtests WHERE id = ?", (result_id,))
    row = cursor.fetchone()
    conn.close()
    return row


def get_backtest_note(result_id):
    """Return the personal Markdown note for one backtest, or None if missing."""
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT personal_note FROM backtests WHERE id = ?", (result_id,)
        ).fetchone()
        return None if row is None else (row["personal_note"] or "")
    finally:
        conn.close()


def save_backtest_note(result_id, note):
    """Replace the personal Markdown note for one existing backtest."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "UPDATE backtests SET personal_note = ? WHERE id = ?", (note, result_id)
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return False
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _delete_backtests_in_transaction(conn, result_ids):
    """Delete result-owned rows using an existing transaction."""
    normalized_ids = sorted({int(result_id) for result_id in result_ids})
    if not normalized_ids:
        return []
    placeholders = ",".join("?" for _ in normalized_ids)
    rows = conn.execute(
        f"SELECT id, json_file_path, strategy_file_path, config_file_path "
        f"FROM backtests WHERE id IN ({placeholders})",
        normalized_ids,
    ).fetchall()
    found_ids = {int(row["id"]) for row in rows}
    missing = set(normalized_ids) - found_ids
    if missing:
        raise ValueError(f"Backtest result(s) not found: {sorted(missing)}")
    artifact_paths = sorted({
        str(row[column])
        for row in rows
        for column in ("json_file_path", "strategy_file_path", "config_file_path")
        if row[column]
    })

    conn.executemany(
        "INSERT OR IGNORE INTO backtest_deletion_authorizations(backtest_id) VALUES (?)",
        [(result_id,) for result_id in normalized_ids],
    )
    conn.execute(
        f"UPDATE backtest_jobs SET result_id = NULL WHERE result_id IN ({placeholders})",
        normalized_ids,
    )
    deleted_id_set = set(normalized_ids)
    for item in conn.execute(
        "SELECT id, result_ids FROM backtest_batch_items WHERE result_ids IS NOT NULL"
    ).fetchall():
        retained_ids = []
        for value in str(item["result_ids"]).split(","):
            value = value.strip()
            if not value:
                continue
            try:
                is_deleted = int(value) in deleted_id_set
            except ValueError:
                is_deleted = False
            if not is_deleted:
                retained_ids.append(value)
        conn.execute(
            "UPDATE backtest_batch_items SET result_ids = ? WHERE id = ?",
            (",".join(retained_ids) or None, item["id"]),
        )
    for table in (
        "analysis_conversations", "analysis_cache", "backtest_analyses",
        "analysis_runs", "backtest_scores", "trades",
    ):
        conn.execute(
            f'DELETE FROM "{table}" WHERE backtest_id IN ({placeholders})',
            normalized_ids,
        )
    conn.execute(
        f"DELETE FROM backtests WHERE id IN ({placeholders})", normalized_ids
    )
    conn.execute(
        f"DELETE FROM backtest_deletion_authorizations "
        f"WHERE backtest_id IN ({placeholders})",
        normalized_ids,
    )
    return artifact_paths


def delete_backtests(result_ids):
    """Atomically delete results and return artifacts to remove after commit."""
    conn = get_db_connection()
    try:
        artifact_paths = _delete_backtests_in_transaction(conn, result_ids)
        conn.commit()
        return artifact_paths
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def replace_backtests(old_result_ids, replacement_job_id, replacement_result_ids):
    """Atomically activate a completed replacement and remove older results."""
    old_ids = sorted({int(result_id) for result_id in old_result_ids})
    new_ids = sorted({int(result_id) for result_id in replacement_result_ids})
    if not new_ids:
        raise ValueError("Replacement produced no results")
    if set(new_ids) & set(old_ids):
        raise ValueError("Replacement results overlap the older result set")
    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in new_ids)
        owned_count = conn.execute(
            f"SELECT COUNT(*) FROM backtests WHERE id IN ({placeholders}) AND job_id = ?",
            (*new_ids, replacement_job_id),
        ).fetchone()[0]
        if owned_count != len(new_ids):
            raise ValueError("Replacement results do not all belong to the replacement job")
        artifact_paths = _delete_backtests_in_transaction(conn, old_ids)
        cursor = conn.execute(
            "UPDATE backtest_jobs SET status = 'completed', "
            "completed_at = CURRENT_TIMESTAMP, result_id = ?, error_message = NULL "
            "WHERE id = ?",
            (new_ids[0], replacement_job_id),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"Replacement job not found: {replacement_job_id}")
        conn.commit()
        return artifact_paths
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_backtest(result_id):
    """Delete one backtest and return its artifact paths."""
    return delete_backtests([result_id])


def unreferenced_artifact_paths(paths):
    """Return paths no remaining backtest row references."""
    candidates = sorted({str(path) for path in paths if path})
    if not candidates:
        return []
    conn = get_db_connection()
    try:
        referenced = set()
        for path in candidates:
            row = conn.execute(
                "SELECT 1 FROM backtests WHERE json_file_path = ? "
                "OR strategy_file_path = ? OR config_file_path = ? LIMIT 1",
                (path, path, path),
            ).fetchone()
            if row:
                referenced.add(path)
        return [path for path in candidates if path not in referenced]
    finally:
        conn.close()


def delete_job(job_id):
    """Delete a job row."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM backtest_jobs WHERE id = ?", (job_id,))
    conn.commit()
    conn.close()


# ===== Batch Backtest Management =====

def create_batch(
    batch_id,
    strategies,
    timeframes=None,
    mode='add',
    rq_job_id=None,
    *,
    submitting=False,
    strategy_metadata_map=None,
    experiment_family=None,
    evaluation_role="research",
):
    """Create a batch and its strategy items."""
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _assert_strategies_not_cleanup_locked(conn, strategies)
        timeframe_str = ",".join(timeframes) if timeframes else "All"
        cursor.execute("""
            INSERT INTO backtest_batches (id, rq_job_id, status, total_count, timeframes, mode)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING
        """, (batch_id, rq_job_id, "enqueue_unknown" if submitting else "queued",
              len(strategies), timeframe_str, mode))
        if not cursor.rowcount:
            return False

        for strategy_name in strategies:
            metadata = (strategy_metadata_map or {}).get(strategy_name) or {}
            family = (
                f"source:{metadata['strategy_source_hash']}"
                if metadata.get('strategy_source_hash')
                else f"strategy:{strategy_name}"
            )
            cursor.execute("""
                INSERT INTO backtest_batch_items (
                    batch_id, strategy_name, status, strategy_source_hash,
                    strategy_resolver, strategy_resolver_version,
                    strategy_metadata_json, effective_market_type,
                    effective_timeframe, experiment_family, evaluation_role, trial_id
                ) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                batch_id, strategy_name, metadata.get('strategy_source_hash'),
                metadata.get('resolver'), metadata.get('resolver_version'),
                json.dumps(metadata, sort_keys=True) if metadata else None,
                metadata.get('effective_market_type'), _effective_timeframe(metadata, timeframe_str),
                family, 'research', None,
            ))

        return True


def _assert_strategies_not_cleanup_locked(conn, strategy_names):
    """Reject queue admission while an exact cleanup is mutating a strategy."""
    names = sorted({str(name) for name in strategy_names if name})
    if not names:
        return
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cleanup_strategy_locks'"
    ).fetchone()
    if not exists:
        return
    placeholders = ",".join("?" for _ in names)
    rows = conn.execute(
        f"SELECT strategy_name FROM cleanup_strategy_locks WHERE strategy_name IN ({placeholders})",
        names,
    ).fetchall()
    if rows:
        raise CleanupLockedError(
            "Result cleanup is in progress for: "
            + ", ".join(sorted(str(row[0]) for row in rows))
        )


def resolve_batch_enqueue(batch_id, accepted):
    """Settle an untouched submission without overwriting a worker or cancellation."""
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM backtest_batches WHERE id=?", (batch_id,)).fetchone()
        if not row or row["status"] != "enqueue_unknown" or row["canceled_at"]:
            return row["status"] if row else None
        if accepted:
            conn.execute("UPDATE backtest_batches SET status='queued' WHERE id=?", (batch_id,))
            return "queued"
        message = "Batch was not placed in the queue."
        changed = conn.execute("""
            UPDATE backtest_batch_items SET status='failed', completed_at=CURRENT_TIMESTAMP,
                terminal_reason_code='enqueue_failed', error_message=?
            WHERE batch_id=? AND status='pending' AND rq_job_id IS NULL
        """, (message, batch_id)).rowcount
        if changed != row["total_count"]:
            raise RuntimeError("Batch items have already changed")
        conn.execute("""
            UPDATE backtest_batches SET status='failed', completed_at=CURRENT_TIMESTAMP,
                failed_count=?, error_message=? WHERE id=?
        """, (changed, message, batch_id))
        return "failed"


def claim_batch_start(batch_id, log_file_path):
    """Fence late, duplicate or cancelled orchestrators before dispatching children."""
    with closing(get_db_connection()) as conn, conn:
        return conn.execute("""
            UPDATE backtest_batches SET status='started', started_at=CURRENT_TIMESTAMP,
                log_file_path=? WHERE id=? AND status IN ('queued','enqueue_unknown')
                AND canceled_at IS NULL
        """, (log_file_path, batch_id)).rowcount == 1


def update_batch_status(batch_id, status, error_message=None, log_file_path=None):
    conn = get_db_connection()
    cursor = conn.cursor()

    if status == 'started':
        cursor.execute("""
            UPDATE backtest_batches
            SET status = ?, started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                log_file_path = COALESCE(?, log_file_path)
            WHERE id = ? AND canceled_at IS NULL
        """, (status, log_file_path, batch_id))
    elif status in ('completed', 'completed_with_errors', 'failed', 'aborted', 'cut_off'):
        cursor.execute("""
            UPDATE backtest_batches
            SET status = ?, completed_at = CURRENT_TIMESTAMP, error_message = COALESCE(?, error_message),
                log_file_path = COALESCE(?, log_file_path)
            WHERE id = ? AND (canceled_at IS NULL OR ? = 'aborted')
        """, (status, error_message, log_file_path, batch_id, status))
    else:
        cursor.execute("""
            UPDATE backtest_batches
            SET status = ?, error_message = COALESCE(?, error_message),
                log_file_path = COALESCE(?, log_file_path)
            WHERE id = ?
        """, (status, error_message, log_file_path, batch_id))

    conn.commit()
    conn.close()


def recalculate_batch_counts(batch_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT
            SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
            SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
            SUM(CASE WHEN status = 'cut_off' THEN 1 ELSE 0 END) AS cut_off_count,
            SUM(CASE WHEN status IN ('aborted', 'canceled') THEN 1 ELSE 0 END) AS aborted_count,
            SUM(CASE WHEN status IN ('pending', 'queued', 'started', 'running') THEN 1 ELSE 0 END) AS active_count
        FROM backtest_batch_items
        WHERE batch_id = ?
    """, (batch_id,))
    row = cursor.fetchone()
    completed_count = row['completed_count'] or 0
    failed_count = row['failed_count'] or 0
    cut_off_count = row['cut_off_count'] or 0
    aborted_count = row['aborted_count'] or 0
    active_count = row['active_count'] or 0
    terminal_status = None
    if active_count == 0:
        if completed_count and (failed_count or cut_off_count or aborted_count):
            terminal_status = 'completed_with_errors'
        elif failed_count:
            terminal_status = 'failed'
        elif cut_off_count:
            terminal_status = 'cut_off'
        elif aborted_count:
            terminal_status = 'aborted'
        else:
            terminal_status = 'completed'
    cursor.execute("""
        UPDATE backtest_batches
        SET completed_count = ?, failed_count = ?, cut_off_count = ?, aborted_count = ?,
            status = CASE WHEN canceled_at IS NOT NULL AND ? IS NOT NULL
                          THEN 'aborted' ELSE COALESCE(?, status) END,
            completed_at = CASE WHEN ? IS NULL THEN completed_at ELSE CURRENT_TIMESTAMP END
        WHERE id = ?
    """, (
        completed_count, failed_count, cut_off_count, aborted_count,
        terminal_status, terminal_status, terminal_status, batch_id,
    ))
    conn.commit()
    conn.close()


def update_batch_item(
    item_id, status, error_message=None, result_ids=None,
    terminal_reason_code=None, resource_telemetry=None,
):
    conn = get_db_connection()
    cursor = conn.cursor()
    result_ids_text = None
    if result_ids is not None:
        result_ids_text = ",".join(str(result_id) for result_id in result_ids)

    if status == 'started':
        cursor.execute("""
            UPDATE backtest_batch_items
            SET status = ?, started_at = CURRENT_TIMESTAMP, error_message = NULL
            WHERE id = ?
        """, (status, item_id))
    elif status in ('completed', 'failed', 'aborted', 'canceled', 'cut_off'):
        cursor.execute("""
            UPDATE backtest_batch_items
            SET status = ?, completed_at = CURRENT_TIMESTAMP, error_message = ?,
                result_ids = COALESCE(?, result_ids),
                terminal_reason_code = COALESCE(?, terminal_reason_code),
                resource_telemetry_json = COALESCE(?, resource_telemetry_json)
            WHERE id = ?
        """, (
            status, error_message, result_ids_text, terminal_reason_code,
            json.dumps(resource_telemetry, sort_keys=True) if resource_telemetry else None,
            item_id,
        ))
    else:
        cursor.execute("""
            UPDATE backtest_batch_items
            SET status = ?, error_message = COALESCE(?, error_message)
            WHERE id = ?
        """, (status, error_message, item_id))

    cursor.execute("SELECT batch_id FROM backtest_batch_items WHERE id = ?", (item_id,))
    row = cursor.fetchone()
    batch_id = row['batch_id'] if row else None
    conn.commit()
    conn.close()

    if batch_id:
        recalculate_batch_counts(batch_id)


def save_batch_item_results(item_id, result_ids):
    """Associate results with the item after each completed timeframe."""
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE backtest_batch_items SET result_ids = ? WHERE id = ?",
            (",".join(str(result_id) for result_id in result_ids), item_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_batch(batch_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM backtest_batches WHERE id = ?", (batch_id,))
    row = cursor.fetchone()
    conn.close()
    return row


def get_batch_items(batch_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM backtest_batch_items
        WHERE batch_id = ?
        ORDER BY id ASC
    """, (batch_id,))
    rows = cursor.fetchall()
    conn.close()
    return rows


def get_pending_batch_items(batch_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM backtest_batch_items
        WHERE batch_id = ? AND status = 'pending'
        ORDER BY id ASC
    """, (batch_id,))
    rows = cursor.fetchall()
    conn.close()
    return rows


def get_batch_item(item_id):
    """Return one batch item by its durable identifier."""
    conn = get_db_connection()
    try:
        return conn.execute(
            "SELECT * FROM backtest_batch_items WHERE id = ?", (item_id,)
        ).fetchone()
    finally:
        conn.close()


def set_batch_item_rq_job(item_id, rq_job_id):
    """Record the independently queued RQ job for a batch item."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "UPDATE backtest_batch_items SET rq_job_id = ?, status = 'queued' "
            "WHERE id = ? AND status = 'pending'",
            (rq_job_id, item_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def claim_batch_item(item_id, rq_job_id=None):
    """Atomically claim one queued batch item; return whether it was claimed."""
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "UPDATE backtest_batch_items SET status = 'started', "
            "started_at = COALESCE(started_at, CURRENT_TIMESTAMP), error_message = NULL "
            "WHERE id = ? AND status IN ('pending', 'queued') "
            "AND (? IS NULL OR rq_job_id = ?) "
            "AND NOT EXISTS (SELECT 1 FROM backtest_batches b "
            "WHERE b.id = backtest_batch_items.batch_id AND b.canceled_at IS NOT NULL)",
            (item_id, rq_job_id, rq_job_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def retry_batch_item(batch_id, item_id, job_id, enqueue):
    """Reserve an incomplete item and enqueue its retry in one admission step."""
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT rq_job_id, result_ids, strategy_name FROM backtest_batch_items "
            "WHERE id = ? AND batch_id = ?", (item_id, batch_id),
        ).fetchone()
        if previous is None:
            return False
        cursor = conn.execute("""
            UPDATE backtest_batch_items
            SET status = 'queued', rq_job_id = ?, started_at = NULL, completed_at = NULL,
                error_message = NULL, terminal_reason_code = NULL, resource_telemetry_json = NULL
            WHERE id = ? AND batch_id = ? AND status IN ('failed', 'cut_off')
              AND EXISTS (SELECT 1 FROM backtest_batches WHERE id = ? AND canceled_at IS NULL)
        """, (job_id, item_id, batch_id, batch_id))
        if cursor.rowcount != 1:
            return False
        # Recover results committed immediately before a worker interruption.
        result_ids = {int(value) for value in (previous["result_ids"] or "").split(",") if value}
        result_ids.update(row["id"] for row in conn.execute(
            "SELECT id FROM backtests WHERE job_id = ? AND strategy_name = ?",
            (previous["rq_job_id"], previous["strategy_name"]),
        ))
        conn.execute(
            "UPDATE backtest_batch_items SET result_ids = ? WHERE id = ?",
            (",".join(map(str, sorted(result_ids))), item_id),
        )
        conn.execute(
            "UPDATE backtest_batches SET status = 'started', completed_at = NULL WHERE id = ?",
            (batch_id,),
        )
        enqueue()
        conn.commit()
    finally:
        conn.close()
    recalculate_batch_counts(batch_id)
    return True


ACTIVE_BATCH_STATUSES = ('queued', 'started', 'running', 'enqueue_unknown')


def get_batch_reconciliation_candidates():
    """Return batches whose parent or item state still appears active."""
    conn = get_db_connection()
    try:
        rows = conn.execute("""
            SELECT b.*,
                   SUM(CASE WHEN i.status IN ('pending', 'queued', 'started', 'running')
                            THEN 1 ELSE 0 END) AS unfinished_count,
                   SUM(CASE WHEN i.status = 'completed' THEN 1 ELSE 0 END) AS completed_items,
                   SUM(CASE WHEN i.status IN ('failed', 'aborted', 'canceled', 'cut_off') THEN 1 ELSE 0 END) AS failed_items
            FROM backtest_batches b
            LEFT JOIN backtest_batch_items i ON i.batch_id = b.id
            GROUP BY b.id
            HAVING b.status IN ('queued', 'started', 'running', 'enqueue_unknown') OR unfinished_count > 0
            ORDER BY b.created_at ASC
        """).fetchall()
        return rows
    finally:
        conn.close()


def abort_batch_atomically(batch_id, reason="Batch aborted by user", *, wait_for_running=False):
    """Abort a batch and all unfinished items in one SQLite transaction."""
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute(
            "SELECT * FROM backtest_batches WHERE id = ?", (batch_id,)
        ).fetchone()
        if not batch:
            raise ValueError("Batch not found")

        unfinished = conn.execute(
            "SELECT COUNT(*) FROM backtest_batch_items WHERE batch_id = ? "
            "AND status IN ('pending', 'queued', 'started', 'running')",
            (batch_id,),
        ).fetchone()[0]
        conn.execute("""
            UPDATE backtest_batch_items
            SET status = 'aborted', completed_at = CURRENT_TIMESTAMP,
                error_message = COALESCE(error_message, ?)
            WHERE batch_id = ? AND status IN ('pending', 'queued', 'started', 'running')
              AND (NOT ? OR status IN ('pending', 'queued'))
        """, (reason, batch_id, wait_for_running))

        counts = conn.execute("""
            SELECT SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_count,
                   SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
                   SUM(CASE WHEN status IN ('aborted', 'canceled') THEN 1 ELSE 0 END) AS aborted_count
            FROM backtest_batch_items WHERE batch_id = ?
        """, (batch_id,)).fetchone()
        parent_status = batch['status']
        running = conn.execute(
            "SELECT COUNT(*) FROM backtest_batch_items WHERE batch_id = ? "
            "AND status IN ('started', 'running')", (batch_id,),
        ).fetchone()[0]
        if parent_status in ACTIVE_BATCH_STATUSES and not running:
            parent_status = 'aborted'
        conn.execute("""
            UPDATE backtest_batches
            SET status = ?, completed_count = ?, failed_count = ?,
                aborted_count = ?, canceled_at = CURRENT_TIMESTAMP,
                completed_at = CASE WHEN ? = 0 THEN COALESCE(completed_at, CURRENT_TIMESTAMP) END,
                error_message = COALESCE(error_message, ?)
            WHERE id = ?
        """, (
            parent_status,
            counts['completed_count'] or 0,
            counts['failed_count'] or 0,
            counts['aborted_count'] or 0,
            running,
            reason,
            batch_id,
        ))
        conn.commit()
        outcome = {
            "batch_id": batch_id,
            "status": parent_status,
            "unfinished_items_aborted": int(unfinished - running),
            "completed_items_preserved": int(counts['completed_count'] or 0),
            "failed_items": int(counts['failed_count'] or 0),
            "aborted_items": int(counts['aborted_count'] or 0),
            "failed_or_aborted_items": int(
                (counts['failed_count'] or 0) + (counts['aborted_count'] or 0)
            ),
        }
        if wait_for_running:
            outcome["cancellation_pending"] = bool(running)
        return outcome
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_all_batches(limit=25, offset=0):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM backtest_batches
        ORDER BY created_at DESC
        LIMIT ? OFFSET ?
    """, (limit, offset))
    rows = cursor.fetchall()
    conn.close()
    return rows


def count_batches():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) as cnt FROM backtest_batches")
    row = cursor.fetchone()
    conn.close()
    return row['cnt'] if row else 0


# ===== Campaign Management Functions =====

def create_campaign(name, description=None):
    """Create a new campaign for organizing backtests."""
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        cursor.execute("""
            INSERT INTO campaigns (name, description, status)
            VALUES (?, ?, 'active')
        """, (name, description))
        conn.commit()
        campaign_id = cursor.lastrowid
        conn.close()
        print(f"Created campaign: {name}")
        return campaign_id
    except sqlite3.IntegrityError:
        conn.close()
        print(f"Campaign '{name}' already exists")
        return None


def get_campaign(campaign_id):
    """Get campaign by ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,))
    campaign = cursor.fetchone()
    conn.close()
    return campaign


def get_campaign_by_name(name):
    """Get campaign by name."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM campaigns WHERE name = ?", (name,))
    campaign = cursor.fetchone()
    conn.close()
    return campaign


def result_link_counts():
    """Summarize durable associations without exposing job identifiers."""
    with closing(get_db_connection()) as conn:
        return dict(conn.execute("""
            SELECT COUNT(*) AS results, COUNT(DISTINCT NULLIF(job_id, '')) AS distinct_job_ids,
                   COUNT(*) - COUNT(NULLIF(job_id, '')) AS unlinked_results,
                   COUNT(campaign_id) AS campaign_results
            FROM backtests
        """).fetchone())


def get_all_campaigns():
    """Get all campaigns."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT c.*,
               COUNT(b.id) as backtest_count,
               AVG(b.profit_total_pct) as avg_profit,
               MAX(b.run_date) as last_run
        FROM campaigns c
        LEFT JOIN backtests b ON c.id = b.campaign_id
        GROUP BY c.id
        ORDER BY c.created_at DESC, c.id DESC
    """)
    campaigns = cursor.fetchall()
    conn.close()
    return campaigns


def update_campaign_status(campaign_id, status):
    """Update campaign status (active, completed, archived)."""
    conn = get_db_connection()
    cursor = conn.cursor()

    if status == 'completed':
        cursor.execute("""
            UPDATE campaigns
            SET status = ?, completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (status, campaign_id))
    else:
        cursor.execute("""
            UPDATE campaigns
            SET status = ?
            WHERE id = ?
        """, (status, campaign_id))

    conn.commit()
    conn.close()


def get_campaign_results(campaign_id):
    """Get all backtest results for a campaign."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM backtests
        WHERE campaign_id = ?
        ORDER BY run_date DESC
    """, (campaign_id,))
    results = cursor.fetchall()
    conn.close()
    return results


def get_campaign_summary(campaign_id):
    """Get campaign statistics."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            COUNT(*) as total_backtests,
            COUNT(DISTINCT strategy_name) as strategies_tested,
            COUNT(DISTINCT timeframe) as timeframes_tested,
            AVG(profit_total_pct) as avg_profit,
            MAX(profit_total_pct) as best_profit,
            MIN(profit_total_pct) as worst_profit,
            AVG(sharpe) as avg_sharpe,
            AVG(winrate) as avg_winrate,
            SUM(total_trades) as total_trades
        FROM backtests
        WHERE campaign_id = ?
    """, (campaign_id,))

    summary = cursor.fetchone()
    conn.close()
    return summary


# ===== Trade Analysis Functions =====

def get_trade_stats_by_pair(backtest_id):
    """Get trade statistics grouped by trading pair."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            pair,
            COUNT(*) as trade_count,
            COUNT(CASE WHEN profit_abs > 0 THEN 1 END) as wins,
            COUNT(CASE WHEN profit_abs < 0 THEN 1 END) as losses,
            COUNT(CASE WHEN profit_abs = 0 THEN 1 END) as draws,
            COUNT(*) - COUNT(profit_abs) as unknown_outcomes,
            AVG(profit_pct) as avg_profit_pct,
            SUM(profit_abs) as total_profit_abs,
            AVG(trade_duration) as avg_duration
        FROM trades
        WHERE backtest_id = ?
        GROUP BY pair
        ORDER BY total_profit_abs DESC, pair
    """, (backtest_id,))

    stats = cursor.fetchall()
    conn.close()
    return stats


# ===== Performance Scoring Functions =====

def update_backtest_score(result_id, score_result):
    """
    Persist calculated score/grade/rating for a single backtest.

    Stores both total score and component breakdowns for detailed analysis.

    Args:
        result_id: Database ID of backtest result
        score_result: Dict from scoring_service.calculate_score() containing:
            - total_score, grade, rating
            - components dict with risk_adjusted_returns, profitability, etc.
            - scoring_version, config_hash

    Returns:
        Number of rows updated (1 if successful, 0 if failed)
    """
    with closing(get_db_connection()) as conn, conn:
        return _write_backtest_score(conn, result_id, score_result)


def _write_backtest_score(conn, result_id, score_result, *, activate=True, activate_unavailable=False):
    if result_id is None or not score_result:
        return 0

    required_provenance = (
        'scoring_version',
        'metric_schema',
        'config_hash',
        'data_hash',
    )
    missing_provenance = [
        field for field in required_provenance if not score_result.get(field)
    ]
    if missing_provenance:
        raise ValueError(
            "Score result is missing immutable provenance: "
            + ", ".join(missing_provenance)
        )

    cursor = conn.cursor()

    components = score_result.get('components', {})

    cursor.execute(
        """
        INSERT OR IGNORE INTO backtest_scores (
            backtest_id, scoring_version, metric_schema, config_hash, data_hash,
            status, total_score, grade, rating, recommendation, expectancy_r,
            expectancy_sample_size, components_json, deal_breakers_json,
            unavailable_reasons_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            result_id,
            score_result.get('scoring_version'),
            score_result.get('metric_schema'),
            score_result.get('config_hash'),
            score_result.get('data_hash'),
            score_result.get('status', 'complete'),
            score_result.get('total_score'),
            score_result.get('grade'),
            score_result.get('rating'),
            score_result.get('recommendation') or 'No recommendation',
            score_result.get('expectancy_r'),
            score_result.get('expectancy_sample_size', 0),
            json.dumps(components, sort_keys=True),
            json.dumps(score_result.get('deal_breakers'), sort_keys=True),
            json.dumps(score_result.get('unavailable_reasons', []), sort_keys=True),
        ),
    )

    # Stock scoring preserves the previous usable score. An applied profile
    # marks unavailable results explicitly so rankings cannot mix weight sets.
    if not activate or (score_result.get('status') == 'unavailable' and not activate_unavailable):
        return 0

    cursor.execute("""
        UPDATE backtests
        SET performance_score = ?,
            score_grade = ?,
            score_rating = ?,
            scoring_version = ?,
            scoring_config_hash = ?,
            score_risk_adjusted = ?,
            score_profitability = ?,
            score_consistency = ?,
            score_risk_management = ?,
            score_sample_size = ?,
            scoring_data_hash = ?,
            scoring_metric_schema = ?,
            score_status = ?,
            score_recommendation = ?,
            score_expectancy_r = ?,
            score_expectancy_sample_size = ?,
            score_deal_breakers_json = ?,
            score_unavailable_reasons_json = ?
        WHERE id = ?
    """, (
        score_result.get('total_score'),
        score_result.get('grade'),
        score_result.get('rating'),
        score_result.get('scoring_version'),
        score_result.get('config_hash'),
        components.get('risk_adjusted_returns'),
        components.get('profitability'),
        components.get('consistency'),
        components.get('risk_management'),
        components.get('sample_size'),
        score_result.get('data_hash'),
        score_result.get('metric_schema'),
        score_result.get('status'),
        score_result.get('recommendation'),
        score_result.get('expectancy_r'),
        score_result.get('expectancy_sample_size', 0),
        json.dumps(score_result.get('deal_breakers'), sort_keys=True),
        json.dumps(score_result.get('unavailable_reasons', []), sort_keys=True),
        result_id
    ))
    return cursor.rowcount


def _strategy_result_for_row(row):
    """Load the archived strategy result required by scoring v2."""
    stored_path = row['json_file_path']
    if not stored_path:
        return None
    stored = Path(stored_path)
    local = Path(CONFIG.trade_data_jsons_dir) / stored.name
    path = local if local.exists() else stored
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    strategies = payload.get('strategy') if isinstance(payload, dict) else None
    if not isinstance(strategies, dict):
        return None
    strategy = strategies.get(row['strategy_name'])
    return strategy if isinstance(strategy, dict) else None


def _active_scoring_config(conn):
    row = conn.execute("SELECT config_json FROM scoring_profiles WHERE active = 1").fetchone()
    return json.loads(row["config_json"]) if row else None


def get_active_scoring_config():
    """Return the applied v2 profile, or None for the shipped defaults."""
    with closing(get_db_connection()) as conn:
        return _active_scoring_config(conn)


def _score_backtest(conn, result_id, data, version, config):
    from scoring_service import V2_VERSION, calculate_score

    # Legacy history provides a fallback for installations still using stock scoring.
    if version == V2_VERSION:
        legacy = calculate_score(data, version="v1.0")
        _write_backtest_score(conn, result_id, legacy, activate=config is None)
    score = calculate_score(data, version=version, config=config)
    if version == "v2.1":
        from scoring_preview import archive_preview
        archive = data.get("_archive")
        if archive and archive.get("timeframe") == data.get("timeframe"):
            card = archive_preview(archive)
            score["components"]["league"] = {
                "overall": card.get("overall"), "status": card["status"], "version": card["version"],
                "confidence": card["sections"].get("confidence", {}).get("score"),
            }
    changed = _write_backtest_score(conn, result_id, score, activate_unavailable=config is not None)
    return score, changed


def score_imported_backtest(result_id, data, *, conn=None):
    """Use the importing transaction or acquire the same writer lock separately."""
    from scoring_service import DEFAULT_SCORING_VERSION, selected_scoring_version

    if conn is None:
        with closing(get_db_connection()) as writer, writer:
            writer.execute("BEGIN IMMEDIATE")
            return score_imported_backtest(result_id, data, conn=writer)
    config = _active_scoring_config(conn)
    version = DEFAULT_SCORING_VERSION if config is not None else selected_scoring_version()
    if version == DEFAULT_SCORING_VERSION and data.get("json_file_path"):
        data = dict(data, _archive=_strategy_result_for_row(data))
    _score_backtest(conn, result_id, data, version, config)


def completed_import_ids(digest):
    """Check latest rows for every strategy in one committed ZIP without extracting it."""
    with closing(get_db_connection()) as conn:
        rows = conn.execute("""
            SELECT b.id, b.strategy_name, b.provenance_json, b.json_file_path,
                   b.strategy_file_path, b.config_file_path,
                   EXISTS(SELECT 1 FROM backtest_scores WHERE backtest_id=b.id) AS scored,
                   (SELECT count(*) FROM trades WHERE backtest_id=b.id) AS trade_count
            FROM backtests b WHERE b.id IN (
                SELECT max(id) FROM backtests WHERE origin_zip_hash=? GROUP BY strategy_name
            ) ORDER BY b.id
        """, (digest,)).fetchall()
    ids = []
    for row in rows:
        meta = json.loads(row["provenance_json"] or "{}")
        if (not row["scored"] or not row["json_file_path"]
                or meta.get("import_complete") != {"strategies": len(rows), "trades": row["trade_count"]}):
            return []
        for field in ("json_file_path", "strategy_file_path", "config_file_path"):
            path = row[field]
            if path and not Path(path).is_file():
                return []
        ids.append(row["id"])
    return ids


def import_strategy(conn, data, trades, reuse_existing):
    """Complete one strategy within the archive writer transaction."""
    row = None
    if reuse_existing:
        row = conn.execute("""
            SELECT * FROM backtests WHERE origin_zip_hash=? AND strategy_name=?
              AND timeframe IS ? ORDER BY id DESC LIMIT 1
        """, (data["origin_zip_hash"], data["strategy_name"], data["timeframe"])).fetchone()
    result_id = row["id"] if row else insert_backtest_result(data, reuse_existing=False, conn=conn)
    # Older versions could commit a parent without its score or with partial trades.
    needs_score = not row or not conn.execute(
        "SELECT 1 FROM backtest_scores WHERE backtest_id=? LIMIT 1", (result_id,)
    ).fetchone()
    if needs_score:
        score_imported_backtest(result_id, {**data, "trades": trades}, conn=conn)
    count = conn.execute("SELECT COUNT(*) FROM trades WHERE backtest_id=?", (result_id,)).fetchone()[0]
    if count != len(trades):
        if count:
            conn.execute("DELETE FROM trades WHERE backtest_id=?", (result_id,))
        if insert_trades(result_id, trades, conn=conn) != len(trades):
            raise ValueError("Incomplete trade insertion")
    if row:
        # Keep original job and evidence provenance when upgrading older imports.
        metadata = json.loads(row["provenance_json"] or "{}")
        marker = json.loads(data["provenance_json"])["import_complete"]
        if metadata.get("import_complete") != marker:
            metadata["import_complete"] = marker
            conn.execute("UPDATE backtests SET provenance_json=? WHERE id=?",
                         (json.dumps(metadata, sort_keys=True, separators=(",", ":")), result_id))
        for field in ("json_file_path", "strategy_file_path", "config_file_path"):
            if row[field] and not Path(row[field]).is_file():
                raise ValueError("Original archived evidence unavailable")
    return result_id


def _recalculate_scores(conn, version, config, progress_every):
    rows = conn.execute("SELECT * FROM backtests ORDER BY id").fetchall()
    counts = {"complete": 0, "rejected": 0, "unavailable": 0}
    updated = 0
    scores_changed = 0
    for index, row in enumerate(rows, 1):
        data = dict(row)
        if version in ("v2.0", "v2.1"):
            strategy_result = _strategy_result_for_row(row)
            data["_archive"] = strategy_result
            data["trades"] = strategy_result.get("trades", []) if strategy_result else []
        score, activated = _score_backtest(conn, row["id"], data, version, config)
        updated += activated
        counts[score["status"]] += 1
        if activated and score["total_score"] != row["performance_score"]:
            scores_changed += 1
        if progress_every and (index % progress_every == 0 or index == len(rows)):
            print(f"Scoring progress: {index}/{len(rows)} results processed", flush=True)
    return counts, updated, scores_changed


def calculate_and_update_scores(version="v2.1", progress_every=100):
    """Recalculate all results under one writer transaction."""
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        config = _active_scoring_config(conn)
        if config is not None and version != "v2.1":
            raise ValueError("An applied v2 scoring profile is active. Recalculate using v2.1.")
        _, updated, _ = _recalculate_scores(conn, version, config, progress_every)
        return updated


class ScoringProfileChangedError(RuntimeError):
    """Raised when a scoring editor has a stale active profile."""


def apply_scoring_profile(config, previous_hash):
    """Apply weights, score saved results, and update League entries atomically."""
    from scoring_service import DEFAULT_SCORING_VERSION, canonical_hash
    from scoring_v2 import load_config

    config_hash = canonical_hash(config)
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        current = _active_scoring_config(conn)
        if canonical_hash(current if current is not None else load_config()) != previous_hash:
            raise ScoringProfileChangedError("The scoring weights have changed. Reload this tab and try again.")
        previous = {row["strategy_name"]: row for row in _league_rows(conn)}
        counts, _, scores_changed = _recalculate_scores(conn, DEFAULT_SCORING_VERSION, config, progress_every=100)
        conn.execute("UPDATE scoring_profiles SET active = 0 WHERE active = 1")
        conn.execute(
            """INSERT INTO scoring_profiles (config_hash, config_json, active)
               VALUES (?, ?, 1) ON CONFLICT(config_hash) DO UPDATE SET active = 1""",
            (config_hash, json.dumps(config, sort_keys=True)),
        )
        current = {row["strategy_name"]: row for row in _league_rows(conn)}
        changed_timeframes = sum(
            previous[name]["timeframe"] != current[name]["timeframe"]
            for name in previous.keys() & current.keys()
        )
        return {
            **counts,
            "total_backtests": sum(counts.values()),
            "scores_changed": scores_changed,
            "league_timeframes_changed": changed_timeframes,
            "league_entries": len(current),
            "config_hash": config_hash,
        }


def get_backtest_score_history(result_id):
    """Return immutable score versions for one backtest, newest first."""
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT * FROM backtest_scores WHERE backtest_id = ? "
        "ORDER BY created_at DESC, id DESC",
        (result_id,),
    ).fetchall()
    conn.close()
    result = []
    for row in rows:
        item = dict(row)
        for field in (
            'components_json',
            'deal_breakers_json',
            'unavailable_reasons_json',
        ):
            item[field.removesuffix('_json')] = json.loads(item.pop(field))
        result.append(item)
    return result


def get_ranked_strategies(limit=None, min_score=None):
    """
    Get strategies ranked by performance score.
    
    Args:
        limit: Maximum number of results to return
        min_score: Minimum score threshold
    
    Returns:
        List of strategies sorted by score descending
    """
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT * FROM backtests WHERE performance_score IS NOT NULL"
    ).fetchall()
    conn.close()
    results = build_unbiased_ranking(rows)
    if min_score is not None:
        results = [row for row in results if row["ranking_score"] >= min_score]
    return results[:limit] if limit else results


def set_strategy_favorite(result_id, favorite):
    """Set the favorite flag for a saved result's strategy and timeframe."""
    with closing(get_db_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT strategy_name, timeframe FROM backtests WHERE id = ?", (result_id,),
        ).fetchone()
        if row is None or not row["strategy_name"] or not row["timeframe"]:
            return None
        key = (row["strategy_name"], row["timeframe"])
        if favorite:
            conn.execute(
                "INSERT INTO strategy_favorites (strategy_name, timeframe) VALUES (?, ?) "
                "ON CONFLICT(strategy_name, timeframe) DO NOTHING", key,
            )
        else:
            conn.execute(
                "DELETE FROM strategy_favorites WHERE strategy_name = ? AND timeframe = ?", key,
            )
        return key


def get_best_timeframe_per_strategy(min_score=None):
    """
    Get the highest-scoring timeframe per strategy, ranked by performance score.
    
    Args:
        min_score: Optional minimum performance_score filter.
        
    Returns:
        List of dict rows with one entry per strategy.
    """
    with closing(get_db_connection()) as conn:
        return _league_rows(conn, min_score)


# Both overview tables must use the exact scoring snapshot active for this run.
ACTIVE_SCORE_JOIN = """
    LEFT JOIN backtest_scores active ON active.id = (
        SELECT s.id FROM backtest_scores s
        WHERE s.backtest_id=b.id AND s.scoring_version=b.scoring_version
          AND s.config_hash=b.scoring_config_hash AND s.data_hash=b.scoring_data_hash
        ORDER BY s.id DESC LIMIT 1
    )
"""


def _league_rows(conn, min_score=None):
    rows = conn.execute(f"""
        SELECT b.*, f.strategy_name IS NOT NULL AS favorite,
               active.components_json AS active_components
        FROM backtests b
        LEFT JOIN strategy_favorites f ON f.strategy_name=b.strategy_name AND f.timeframe=b.timeframe
        {ACTIVE_SCORE_JOIN}
        WHERE b.performance_score IS NOT NULL
    """)
    winners = {}
    for source in rows:
        row = dict(source)
        league = json.loads(row.pop("active_components") or "{}").get("league", {})
        overall = league.get("overall")
        score = float(row["performance_score"])
        confidence = league.get("confidence") or 0
        order = (overall is not None, overall or 0, confidence, score,
                 row.get("score_status") != "rejected" and row.get("score_grade") != "F*",
                 str(row.get("run_date") or ""), row["id"])
        name = row["strategy_name"]
        if name not in winners or order > winners[name][0]:
            row.update(ranking_score=overall if overall is not None else score,
                       ranking_method="overall" if overall is not None else "stored_fallback",
                       overall_score=overall, overall_status=league.get("status"))
            winners[name] = (order, row)
    return [row for _, row in sorted(winners.values(), key=lambda item: item[0], reverse=True)
            if min_score is None or row["ranking_score"] >= min_score]


def get_top_strategies_by_timeframe(timeframe, limit=10):
    """
    Get top strategies for a specific timeframe.
    
    Args:
        timeframe: Timeframe to filter by (e.g., '1h', '4h', '1d')
        limit: Number of top strategies to return
    
    Returns:
        List of top strategies for the timeframe
    """
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT * FROM backtests WHERE timeframe = ? AND performance_score IS NOT NULL",
        (timeframe,),
    ).fetchall()
    conn.close()
    return build_unbiased_ranking(rows)[:limit]


def get_comparative_statistics(timeframe=None, limit=100, exclude_backtest_id=None):
    """
    Get comparative statistics from other backtests for AI context.
    Provides condensed performance distribution to help AI calibrate assessments.
    
    Args:
        timeframe: Optional timeframe filter to compare similar strategies
        limit: Maximum number of backtests to analyze (default 100 most recent)
    
    Returns:
        dict: Statistical summary including percentiles, averages, and top performers
    """
    conn = get_db_connection()
    query = "SELECT * FROM backtests WHERE performance_score IS NOT NULL"
    params = []
    if timeframe:
        query += " AND timeframe = ?"
        params.append(timeframe)
    if exclude_backtest_id is not None:
        query += " AND id != ?"
        params.append(exclude_backtest_id)
    raw_rows = conn.execute(query, params).fetchall()
    conn.close()
    results = build_unbiased_ranking(raw_rows)
    if limit:
        results = results[:limit]
    if not results:
        return {
            'total_backtests': 0,
            'raw_backtests': len(raw_rows),
            'strategy_identities': 0,
            'timeframe_filter': timeframe or 'all',
            'message': 'No comparative data available yet'
        }

    profits = [
        r['evidence_metrics']['profit_total_pct']
        for r in results if r['evidence_metrics']['profit_total_pct'] is not None
    ]
    # Zero and negative Sharpe values are evidence and must not be dropped.
    sharpes = [
        r['evidence_metrics']['sharpe']
        for r in results if r['evidence_metrics']['sharpe'] is not None
    ]
    drawdowns = [
        abs(r['evidence_metrics']['max_drawdown_account'])
        for r in results if r['evidence_metrics']['max_drawdown_account'] is not None
    ]
    scores = [r['ranking_score'] for r in results]

    import statistics

    def percentile(data, pct):
        if not data:
            return 0
        sorted_data = sorted(data)
        k = (len(sorted_data) - 1) * pct / 100
        f = int(k)
        c = f + 1 if f + 1 < len(sorted_data) else f
        if f == c:
            return sorted_data[int(k)]
        return sorted_data[f] * (c - k) + sorted_data[c] * (k - f)
    
    stats = {
        'total_backtests': len(results),
        'raw_backtests': len(raw_rows),
        'strategy_identities': len({row['strategy_identity'] for row in results}),
        'timeframe_filter': timeframe or 'all',
        'excluded_backtest_id': exclude_backtest_id,
        'sample_composition': {'stored_runs': len(raw_rows)},
        'ranking_method': 'one repeat-median observation per automatic source identity and timeframe',
        'profit_pct': {
            'min': min(profits) if profits else 0,
            'max': max(profits) if profits else 0,
            'median': statistics.median(profits) if profits else 0,
            'p25': percentile(profits, 25),
            'p75': percentile(profits, 75),
            'p90': percentile(profits, 90),
            'mean': statistics.mean(profits) if profits else 0
        },
        'sharpe': {
            'median': statistics.median(sharpes) if sharpes else 0,
            'p75': percentile(sharpes, 75),
            'mean': statistics.mean(sharpes) if sharpes else 0
        },
        'drawdown': {
            'median': statistics.median(drawdowns) if drawdowns else 0,
            'p25': percentile(drawdowns, 25),
            'worst': max(drawdowns) if drawdowns else 0
        },
        'performance_score': {
            'median': statistics.median(scores) if scores else 0,
            'p75': percentile(scores, 75),
            'p90': percentile(scores, 90)
        },
        'top_3_strategies': []
    }

    top_strategies = results[:3]
    stats['top_3_strategies'] = [
        {
            'name': r['strategy_name'],
            'timeframe': r['timeframe'],
            'profit_pct': r['evidence_metrics']['profit_total_pct'],
            'sharpe': r['evidence_metrics']['sharpe'],
            'score': r['ranking_score'],
            'strategy_identity': r['strategy_identity'],
            'evidence_basis': r['evidence_basis'],
            'run_count': r['run_count'],
        }
        for r in top_strategies
    ]
    return stats


def ratio_evidence(ids):
    """Summarize closed P&L for display without fetching individual trades."""
    evidence = {}
    if not ids:
        return evidence
    with closing(get_db_connection()) as conn:
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            placeholders = ",".join("?" for _ in batch)
            for row in conn.execute(f"""
                SELECT backtest_id, COUNT(*),
                       COUNT(CASE WHEN typeof(profit_abs) IN ('integer','real') THEN 1 END),
                       MIN(profit_abs), MAX(profit_abs),
                       MIN(CASE WHEN profit_abs < 0 THEN profit_abs END),
                       MAX(CASE WHEN profit_abs < 0 THEN profit_abs END)
                FROM trades WHERE backtest_id IN ({placeholders}) GROUP BY backtest_id
            """, batch):
                evidence[row[0]] = row[1:]
    return evidence
