#!/usr/bin/env python3
"""Run and verify versioned, transactional StratScorer database migrations."""

from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Callable, Sequence


class MigrationError(RuntimeError):
    """Raised when a migration or schema safety gate fails."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    checksum_seed: str
    apply: Callable[[sqlite3.Connection], None]

    @property
    def checksum(self) -> str:
        value = f"{self.version}:{self.name}:{self.checksum_seed}"
        return hashlib.sha256(value.encode("utf-8")).hexdigest()


CORE_TABLE_SQL = {
    "campaigns": """
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            status TEXT DEFAULT 'active'
        )
    """,
    "backtests": """
        CREATE TABLE IF NOT EXISTS backtests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            strategy_name TEXT NOT NULL,
            run_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            job_id TEXT,
            campaign_id INTEGER,
            timeframe TEXT,
            timerange TEXT,
            stoploss REAL,
            trailing_stop BOOLEAN,
            total_trades INTEGER,
            winrate REAL,
            profit_total REAL,
            profit_total_pct REAL,
            profit_factor REAL,
            max_drawdown_abs REAL,
            max_drawdown_account REAL,
            sharpe REAL,
            sortino REAL,
            calmar REAL,
            cagr REAL,
            expectancy REAL,
            expectancy_ratio REAL,
            sqn REAL,
            performance_score REAL,
            score_grade TEXT,
            score_rating TEXT,
            score_risk_adjusted REAL,
            score_profitability REAL,
            score_consistency REAL,
            score_risk_management REAL,
            score_sample_size REAL,
            json_file_path TEXT,
            strategy_file_path TEXT,
            config_file_path TEXT,
            scoring_version TEXT,
            scoring_config_hash TEXT,
            FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE NO ACTION
        )
    """,
    "backtest_jobs": """
        CREATE TABLE IF NOT EXISTS backtest_jobs (
            id TEXT PRIMARY KEY,
            strategy_name TEXT NOT NULL,
            timeframe TEXT,
            status TEXT DEFAULT 'queued',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            error_message TEXT,
            result_id INTEGER,
            campaign_id INTEGER,
            log_file_path TEXT,
            FOREIGN KEY (result_id) REFERENCES backtests(id) ON DELETE NO ACTION,
            FOREIGN KEY (campaign_id) REFERENCES campaigns(id) ON DELETE NO ACTION
        )
    """,
    "backtest_batches": """
        CREATE TABLE IF NOT EXISTS backtest_batches (
            id TEXT PRIMARY KEY,
            rq_job_id TEXT,
            status TEXT DEFAULT 'queued',
            total_count INTEGER DEFAULT 0,
            completed_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            timeframes TEXT,
            mode TEXT,
            log_file_path TEXT,
            error_message TEXT
        )
    """,
    "backtest_batch_items": """
        CREATE TABLE IF NOT EXISTS backtest_batch_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            result_ids TEXT,
            error_message TEXT,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (batch_id) REFERENCES backtest_batches(id) ON DELETE NO ACTION
        )
    """,
    "trades": """
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            backtest_id INTEGER NOT NULL,
            pair TEXT NOT NULL,
            open_date TEXT,
            close_date TEXT,
            open_rate REAL,
            close_rate REAL,
            amount REAL,
            profit_abs REAL,
            profit_pct REAL,
            trade_duration INTEGER,
            sell_reason TEXT,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION
        )
    """,
    "backtest_deletion_authorizations": """
        CREATE TABLE IF NOT EXISTS backtest_deletion_authorizations (
            backtest_id INTEGER PRIMARY KEY,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
}


BACKTEST_COLUMNS = {
    "run_date": "TIMESTAMP",
    "job_id": "TEXT",
    "campaign_id": "INTEGER REFERENCES campaigns(id) ON DELETE NO ACTION",
    "timeframe": "TEXT",
    "timerange": "TEXT",
    "stoploss": "REAL",
    "trailing_stop": "BOOLEAN",
    "total_trades": "INTEGER",
    "winrate": "REAL",
    "profit_total": "REAL",
    "profit_total_pct": "REAL",
    "profit_factor": "REAL",
    "max_drawdown_abs": "REAL",
    "max_drawdown_account": "REAL",
    "sharpe": "REAL",
    "sortino": "REAL",
    "calmar": "REAL",
    "cagr": "REAL",
    "expectancy": "REAL",
    "expectancy_ratio": "REAL",
    "sqn": "REAL",
    "performance_score": "REAL",
    "score_grade": "TEXT",
    "score_rating": "TEXT",
    "score_risk_adjusted": "REAL",
    "score_profitability": "REAL",
    "score_consistency": "REAL",
    "score_risk_management": "REAL",
    "score_sample_size": "REAL",
    "json_file_path": "TEXT",
    "strategy_file_path": "TEXT",
    "config_file_path": "TEXT",
    "scoring_version": "TEXT",
    "scoring_config_hash": "TEXT",
}

JOB_COLUMNS = {
    "timeframe": "TEXT",
    "status": "TEXT DEFAULT 'queued'",
    "created_at": "TIMESTAMP",
    "started_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "error_message": "TEXT",
    "result_id": "INTEGER REFERENCES backtests(id) ON DELETE NO ACTION",
    "campaign_id": "INTEGER REFERENCES campaigns(id) ON DELETE NO ACTION",
    "log_file_path": "TEXT",
}

CAMPAIGN_COLUMNS = {
    "description": "TEXT",
    "created_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "status": "TEXT DEFAULT 'active'",
}

BATCH_COLUMNS = {
    "rq_job_id": "TEXT",
    "status": "TEXT DEFAULT 'queued'",
    "total_count": "INTEGER DEFAULT 0",
    "completed_count": "INTEGER DEFAULT 0",
    "failed_count": "INTEGER DEFAULT 0",
    "created_at": "TIMESTAMP",
    "started_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "timeframes": "TEXT",
    "mode": "TEXT",
    "log_file_path": "TEXT",
    "error_message": "TEXT",
}

BATCH_ITEM_COLUMNS = {
    "status": "TEXT DEFAULT 'pending'",
    "result_ids": "TEXT",
    "error_message": "TEXT",
    "started_at": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
}

TRADE_COLUMNS = {
    "open_date": "TEXT",
    "close_date": "TEXT",
    "open_rate": "REAL",
    "close_rate": "REAL",
    "amount": "REAL",
    "profit_abs": "REAL",
    "profit_pct": "REAL",
    "trade_duration": "INTEGER",
    "sell_reason": "TEXT",
}

SCORE_HISTORY_SQL = """
    CREATE TABLE IF NOT EXISTS backtest_scores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        backtest_id INTEGER NOT NULL,
        scoring_version TEXT NOT NULL,
        metric_schema TEXT NOT NULL,
        config_hash TEXT NOT NULL,
        data_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('complete', 'rejected', 'unavailable')),
        total_score REAL,
        grade TEXT,
        rating TEXT,
        recommendation TEXT NOT NULL,
        expectancy_r REAL,
        expectancy_sample_size INTEGER NOT NULL DEFAULT 0,
        components_json TEXT NOT NULL,
        deal_breakers_json TEXT,
        unavailable_reasons_json TEXT,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION,
        UNIQUE (backtest_id, scoring_version, config_hash, data_hash)
    )
"""

SCORE_MIRROR_COLUMNS = {
    "scoring_data_hash": "TEXT",
    "scoring_metric_schema": "TEXT",
    "score_status": "TEXT",
    "score_recommendation": "TEXT",
    "score_expectancy_r": "REAL",
    "score_expectancy_sample_size": "INTEGER",
    "score_deal_breakers_json": "TEXT",
    "score_unavailable_reasons_json": "TEXT",
}

RESEARCH_PROVENANCE_COLUMNS = {
    "strategy_source_hash": "TEXT",
    "strategy_resolver": "TEXT",
    "strategy_resolver_version": "TEXT",
    "strategy_metadata_json": "TEXT",
    "effective_market_type": "TEXT",
    "effective_timeframe": "TEXT",
    "experiment_family": "TEXT",
    "evaluation_role": "TEXT NOT NULL DEFAULT 'research'",
    "trial_id": "TEXT",
}

RESULT_PROVENANCE_COLUMNS = {
    "provenance_identity_hash": "TEXT",
    "result_artifact_hash": "TEXT",
    "strategy_artifact_hash": "TEXT",
    "config_artifact_hash": "TEXT",
    "parameters_json": "TEXT",
    "provenance_json": "TEXT",
    "origin_zip_path": "TEXT",
    "origin_zip_hash": "TEXT",
}

CLEANUP_TABLE_SQL = {
    "result_cleanup_operations": """
        CREATE TABLE IF NOT EXISTS result_cleanup_operations (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL CHECK(status IN ('previewed', 'running', 'completed', 'partial', 'failed')),
            result_ids_json TEXT NOT NULL,
            preview_json TEXT NOT NULL,
            result_json TEXT,
            retire_sources INTEGER NOT NULL DEFAULT 0,
            initiated_by TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            error_message TEXT
        )
    """,
    "retired_strategy_sources": """
        CREATE TABLE IF NOT EXISTS retired_strategy_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cleanup_operation_id TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            original_path TEXT NOT NULL UNIQUE,
            retired_path TEXT NOT NULL UNIQUE,
            source_hash TEXT NOT NULL,
            retired_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            restored_at TIMESTAMP,
            FOREIGN KEY (cleanup_operation_id) REFERENCES result_cleanup_operations(id) ON DELETE NO ACTION
        )
    """,
    "cleanup_strategy_locks": """
        CREATE TABLE IF NOT EXISTS cleanup_strategy_locks (
            strategy_name TEXT PRIMARY KEY,
            cleanup_operation_id TEXT NOT NULL,
            acquired_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (cleanup_operation_id) REFERENCES result_cleanup_operations(id) ON DELETE NO ACTION
        )
    """,
}

AI_TABLE_SQL = {
    "analysis_runs": """
        CREATE TABLE IF NOT EXISTS analysis_runs (
            id TEXT PRIMARY KEY,
            backtest_id INTEGER,
            scope_type TEXT NOT NULL DEFAULT 'result',
            status TEXT NOT NULL DEFAULT 'queued',
            source_identity_hash TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            output_schema_version TEXT NOT NULL,
            tool_version TEXT NOT NULL,
            provider TEXT NOT NULL,
            requested_model TEXT NOT NULL,
            resolved_model TEXT,
            model_parameters_json TEXT NOT NULL DEFAULT '{}',
            analysis_json TEXT,
            error_category TEXT,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION,
            CHECK (scope_type IN ('result', 'strategy', 'family', 'campaign')),
            CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled'))
        )
    """,
    "backtest_analyses": """
        CREATE TABLE IF NOT EXISTS backtest_analyses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            backtest_id INTEGER UNIQUE NOT NULL,
            analysis_json TEXT NOT NULL,
            performance_score REAL,
            risk_rating TEXT,
            tradability_score REAL,
            overall_verdict TEXT,
            model_used TEXT,
            provider TEXT,
            tokens_used INTEGER,
            cost_usd REAL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            analysis_run_id TEXT,
            provenance_json TEXT,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION,
            FOREIGN KEY (analysis_run_id) REFERENCES analysis_runs(id) ON DELETE NO ACTION
        )
    """,
    "analysis_conversations": """
        CREATE TABLE IF NOT EXISTS analysis_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            backtest_id INTEGER NOT NULL,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
            content TEXT NOT NULL,
            tokens_used INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION
        )
    """,
    "analysis_cache": """
        CREATE TABLE IF NOT EXISTS analysis_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cache_key TEXT UNIQUE NOT NULL,
            result_json TEXT NOT NULL,
            backtest_id INTEGER,
            provider TEXT NOT NULL,
            requested_model TEXT NOT NULL,
            resolved_model TEXT,
            model TEXT,
            source_identity_hash TEXT NOT NULL,
            result_artifact_hash TEXT,
            strategy_artifact_hash TEXT,
            config_artifact_hash TEXT,
            comparative_context_hash TEXT NOT NULL,
            scoring_version TEXT,
            scoring_config_hash TEXT,
            scoring_data_hash TEXT,
            validation_schema_version TEXT NOT NULL,
            validation_method_version TEXT NOT NULL,
            chart_schema_version TEXT NOT NULL,
            chart_method_version TEXT NOT NULL,
            activity_schema_version TEXT NOT NULL,
            activity_method_version TEXT NOT NULL,
            benchmark_version TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            output_schema_version TEXT NOT NULL,
            tool_version TEXT NOT NULL,
            model_parameters_hash TEXT NOT NULL,
            provenance_json TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP NOT NULL,
            hit_count INTEGER DEFAULT 0,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id) ON DELETE NO ACTION
        )
    """,
    "analysis_usage": """
        CREATE TABLE IF NOT EXISTS analysis_usage (
            date DATE PRIMARY KEY NOT NULL,
            analyses_count INTEGER DEFAULT 0,
            tokens_used INTEGER DEFAULT 0,
            cost_usd REAL DEFAULT 0.0,
            anthropic_count INTEGER DEFAULT 0,
            openai_count INTEGER DEFAULT 0,
            local_count INTEGER DEFAULT 0,
            openrouter_count INTEGER DEFAULT 0,
            cache_hits INTEGER DEFAULT 0,
            cache_misses INTEGER DEFAULT 0
        )
    """,
}

AI_TABLE_COLUMNS = {
    "backtest_analyses": {
        "analysis_run_id": "TEXT REFERENCES analysis_runs(id) ON DELETE NO ACTION",
        "provenance_json": "TEXT",
        "strategy_family": "TEXT",
        "strategy_subfamily": "TEXT",
        "family_confidence": "REAL",
        "family_rationale": "TEXT",
        "source_identity_hash": "TEXT",
        "prompt_version": "TEXT",
        "output_schema_version": "TEXT",
        "updated_at": "TIMESTAMP",
    },
    "analysis_cache": {
        "backtest_id": "INTEGER REFERENCES backtests(id) ON DELETE NO ACTION",
        "requested_model": "TEXT",
        "resolved_model": "TEXT",
        "source_identity_hash": "TEXT",
        "result_artifact_hash": "TEXT",
        "strategy_artifact_hash": "TEXT",
        "config_artifact_hash": "TEXT",
        "comparative_context_hash": "TEXT",
        "scoring_version": "TEXT",
        "scoring_config_hash": "TEXT",
        "scoring_data_hash": "TEXT",
        "validation_schema_version": "TEXT",
        "validation_method_version": "TEXT",
        "chart_schema_version": "TEXT",
        "chart_method_version": "TEXT",
        "activity_schema_version": "TEXT",
        "activity_method_version": "TEXT",
        "benchmark_version": "TEXT",
        "prompt_version": "TEXT",
        "output_schema_version": "TEXT",
        "tool_version": "TEXT",
        "model_parameters_hash": "TEXT",
        "provenance_json": "TEXT",
    },
    "analysis_usage": {"openrouter_count": "INTEGER DEFAULT 0"},
}

AI_PROVIDER_METADATA_COLUMNS = {
    "backtest_analyses": {
        "requested_model": "TEXT", "resolved_model": "TEXT",
        "upstream_provider": "TEXT", "response_id": "TEXT",
        "evidence_schema_version": "TEXT", "evidence_packet_hash": "TEXT",
    },
    "analysis_cache": {"upstream_provider": "TEXT", "response_id": "TEXT"},
    "analysis_usage": {
        "input_tokens": "INTEGER DEFAULT 0", "output_tokens": "INTEGER DEFAULT 0",
        "cached_tokens": "INTEGER DEFAULT 0", "reasoning_tokens": "INTEGER DEFAULT 0",
        "unknown_cost_count": "INTEGER DEFAULT 0",
    },
}

AI_REQUIRED_COLUMNS = {
    "analysis_runs": {
        "id", "backtest_id", "status", "source_identity_hash", "prompt_version",
        "output_schema_version", "tool_version", "provider", "requested_model",
    },
    "backtest_analyses": {
        "backtest_id", "analysis_json", "provenance_json", "strategy_family",
        "family_confidence", "source_identity_hash", "prompt_version",
        "output_schema_version",
    },
    "analysis_conversations": {"backtest_id", "session_id", "role", "content"},
    "analysis_cache": {
        "cache_key", "result_json", "backtest_id", "source_identity_hash",
        "comparative_context_hash", "validation_schema_version",
        "validation_method_version", "chart_schema_version", "chart_method_version",
        "activity_schema_version", "activity_method_version", "benchmark_version",
        "prompt_version", "output_schema_version",
        "tool_version", "requested_model", "model_parameters_hash", "provenance_json",
    },
    "analysis_usage": {"date", "analyses_count", "openrouter_count", "cache_hits"},
}

JOB_PROVENANCE_COLUMNS = {
    **RESEARCH_PROVENANCE_COLUMNS,
}

BATCH_ITEM_PROVENANCE_COLUMNS = {
    **RESEARCH_PROVENANCE_COLUMNS,
}

RESOURCE_SAFETY_JOB_COLUMNS = {
    "terminal_reason_code": "TEXT",
    "resource_telemetry_json": "TEXT",
}

RESOURCE_SAFETY_BATCH_COLUMNS = {
    "cut_off_count": "INTEGER NOT NULL DEFAULT 0",
    "aborted_count": "INTEGER NOT NULL DEFAULT 0",
    "canceled_at": "TIMESTAMP",
}

RESOURCE_SAFETY_BATCH_ITEM_COLUMNS = {
    "rq_job_id": "TEXT",
    "terminal_reason_code": "TEXT",
    "resource_telemetry_json": "TEXT",
}

INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_strategy_name ON backtests(strategy_name)",
    "CREATE INDEX IF NOT EXISTS idx_timeframe ON backtests(timeframe)",
    "CREATE INDEX IF NOT EXISTS idx_run_date ON backtests(run_date DESC)",
    "CREATE INDEX IF NOT EXISTS idx_profit ON backtests(profit_total_pct DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sharpe ON backtests(sharpe DESC)",
    "CREATE INDEX IF NOT EXISTS idx_campaign ON backtests(campaign_id)",
    "CREATE INDEX IF NOT EXISTS idx_backtest_job ON backtests(job_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_status ON backtest_jobs(status)",
    "CREATE INDEX IF NOT EXISTS idx_job_created ON backtest_jobs(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_job_result ON backtest_jobs(result_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_campaign ON backtest_jobs(campaign_id)",
    "CREATE INDEX IF NOT EXISTS idx_batch_status ON backtest_batches(status)",
    "CREATE INDEX IF NOT EXISTS idx_batch_created ON backtest_batches(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_batch_item_batch ON backtest_batch_items(batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_batch_item_status ON backtest_batch_items(status)",
    "CREATE INDEX IF NOT EXISTS idx_trade_backtest ON trades(backtest_id)",
    "CREATE INDEX IF NOT EXISTS idx_trade_pair ON trades(pair)",
    "CREATE INDEX IF NOT EXISTS idx_campaign_status ON campaigns(status)",
)

REQUIRED_FOREIGN_KEYS = {
    "backtests": {("campaign_id", "campaigns", "id", "NO ACTION")},
    "backtest_jobs": {
        ("result_id", "backtests", "id", "NO ACTION"),
        ("campaign_id", "campaigns", "id", "NO ACTION"),
    },
    "backtest_batch_items": {
        ("batch_id", "backtest_batches", "id", "NO ACTION")
    },
    "trades": {("backtest_id", "backtests", "id", "NO ACTION")},
}


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _require_columns(
    connection: sqlite3.Connection, table: str, required: set[str]
) -> None:
    missing = required - _columns(connection, table)
    if missing:
        raise MigrationError(
            f"historical table {table} is missing required identity columns: "
            f"{', '.join(sorted(missing))}"
        )


def _add_missing_columns(
    connection: sqlite3.Connection, table: str, definitions: dict[str, str]
) -> None:
    existing = _columns(connection, table)
    for name, definition in definitions.items():
        if name not in existing:
            connection.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}')


def _recover_interrupted_backtests(connection: sqlite3.Connection) -> None:
    current_exists = _table_exists(connection, "backtests")
    temporary_exists = _table_exists(connection, "backtests_new")
    if temporary_exists and not current_exists:
        connection.execute("ALTER TABLE backtests_new RENAME TO backtests")
        return
    if temporary_exists and current_exists:
        row_count = int(connection.execute("SELECT COUNT(*) FROM backtests_new").fetchone()[0])
        if row_count:
            raise MigrationError(
                "both backtests and non-empty backtests_new exist; refusing to guess "
                "which interrupted-migration data is authoritative"
            )
        connection.execute("DROP TABLE backtests_new")


def _migration_core_schema(connection: sqlite3.Connection) -> None:
    connection.execute(CORE_TABLE_SQL["campaigns"])
    _require_columns(connection, "campaigns", {"id", "name"})
    _add_missing_columns(connection, "campaigns", CAMPAIGN_COLUMNS)
    _recover_interrupted_backtests(connection)
    connection.execute(CORE_TABLE_SQL["backtests"])
    _require_columns(connection, "backtests", {"id", "strategy_name"})
    _add_missing_columns(connection, "backtests", BACKTEST_COLUMNS)

    connection.execute(CORE_TABLE_SQL["backtest_jobs"])
    _require_columns(connection, "backtest_jobs", {"id", "strategy_name"})
    _add_missing_columns(connection, "backtest_jobs", JOB_COLUMNS)

    connection.execute(CORE_TABLE_SQL["backtest_batches"])
    _require_columns(connection, "backtest_batches", {"id"})
    _add_missing_columns(connection, "backtest_batches", BATCH_COLUMNS)
    connection.execute(CORE_TABLE_SQL["backtest_batch_items"])
    _require_columns(
        connection, "backtest_batch_items", {"id", "batch_id", "strategy_name"}
    )
    _add_missing_columns(connection, "backtest_batch_items", BATCH_ITEM_COLUMNS)
    connection.execute(CORE_TABLE_SQL["trades"])
    _require_columns(connection, "trades", {"id", "backtest_id", "pair"})
    _add_missing_columns(connection, "trades", TRADE_COLUMNS)


def _foreign_key_contract(connection: sqlite3.Connection) -> dict[str, set[tuple[str, str, str, str]]]:
    result: dict[str, set[tuple[str, str, str, str]]] = {}
    for table in REQUIRED_FOREIGN_KEYS:
        result[table] = {
            (str(row[3]), str(row[2]), str(row[4]), str(row[6]).upper())
            for row in connection.execute(f'PRAGMA foreign_key_list("{table}")')
        }
    return result


def _verify_foreign_key_contract(connection: sqlite3.Connection) -> None:
    actual = _foreign_key_contract(connection)
    errors: list[str] = []
    for table, required in REQUIRED_FOREIGN_KEYS.items():
        missing = required - actual.get(table, set())
        for source, parent, target, delete_action in sorted(missing):
            errors.append(
                f"{table}.{source} -> {parent}.{target} ON DELETE {delete_action}"
            )
    if errors:
        raise MigrationError("required foreign keys are missing: " + "; ".join(errors))


def _migration_foreign_keys_and_indexes(connection: sqlite3.Connection) -> None:
    _verify_foreign_key_contract(connection)
    for statement in INDEX_SQL:
        connection.execute(statement)


def _migration_unknown_score_provenance(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        UPDATE backtests
        SET scoring_version = 'unknown'
        WHERE performance_score IS NOT NULL
          AND (scoring_version IS NULL OR trim(scoring_version) = '')
        """
    )


def _verify_score_history_contract(connection: sqlite3.Connection) -> None:
    if not _table_exists(connection, "backtest_scores"):
        raise MigrationError("required table is missing: backtest_scores")
    foreign_keys = {
        (str(row[3]), str(row[2]), str(row[4]), str(row[6]).upper())
        for row in connection.execute('PRAGMA foreign_key_list("backtest_scores")')
    }
    required = ("backtest_id", "backtests", "id", "NO ACTION")
    if required not in foreign_keys:
        raise MigrationError(
            "required foreign key is missing: "
            "backtest_scores.backtest_id -> backtests.id ON DELETE NO ACTION"
        )


def _migration_immutable_score_history(connection: sqlite3.Connection) -> None:
    _add_missing_columns(connection, "backtests", SCORE_MIRROR_COLUMNS)
    connection.execute(SCORE_HISTORY_SQL)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backtest_scores_result_version "
        "ON backtest_scores(backtest_id, scoring_version, created_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backtest_scores_ranking "
        "ON backtest_scores(scoring_version, status, total_score DESC)"
    )
    connection.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_backtest_scores_immutable_update
        BEFORE UPDATE ON backtest_scores
        BEGIN
            SELECT RAISE(ABORT, 'backtest_scores rows are immutable');
        END
        """
    )
    connection.execute(
        """
        CREATE TRIGGER IF NOT EXISTS trg_backtest_scores_immutable_delete
        BEFORE DELETE ON backtest_scores
        BEGIN
            SELECT RAISE(ABORT, 'backtest_scores rows are immutable');
        END
        """
    )
    _verify_score_history_contract(connection)


def _migration_research_provenance(connection: sqlite3.Connection) -> None:
    """Add authoritative strategy identity and experiment-selection metadata."""
    _add_missing_columns(connection, "backtests", RESEARCH_PROVENANCE_COLUMNS)
    _add_missing_columns(connection, "backtest_jobs", JOB_PROVENANCE_COLUMNS)
    _add_missing_columns(
        connection, "backtest_batch_items", BATCH_ITEM_PROVENANCE_COLUMNS
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backtest_experiment_evidence "
        "ON backtests(experiment_family, timeframe, evaluation_role, run_date DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backtest_source_hash "
        "ON backtests(strategy_source_hash)"
    )
    connection.execute(
        "UPDATE backtests SET evaluation_role = 'research' "
        "WHERE evaluation_role IS NULL OR trim(evaluation_role) = ''"
    )
    connection.execute(
        "UPDATE backtest_jobs SET evaluation_role = 'research' "
        "WHERE evaluation_role IS NULL OR trim(evaluation_role) = ''"
    )


def _verify_research_provenance_contract(connection: sqlite3.Connection) -> None:
    for table, definitions in (
        ("backtests", RESEARCH_PROVENANCE_COLUMNS),
        ("backtest_jobs", JOB_PROVENANCE_COLUMNS),
        ("backtest_batch_items", BATCH_ITEM_PROVENANCE_COLUMNS),
    ):
        missing = set(definitions) - _columns(connection, table)
        if missing:
            raise MigrationError(
                f"{table} is missing research provenance columns: "
                + ", ".join(sorted(missing))
            )


def _migration_ai_analysis_schema(connection: sqlite3.Connection) -> None:
    """Install the AI persistence contract while preserving legacy AI rows."""
    for table in (
        "analysis_runs",
        "backtest_analyses",
        "analysis_conversations",
        "analysis_cache",
        "analysis_usage",
    ):
        connection.execute(AI_TABLE_SQL[table])
        if table in AI_TABLE_COLUMNS:
            _add_missing_columns(connection, table, AI_TABLE_COLUMNS[table])

    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_analysis_runs_backtest ON analysis_runs(backtest_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_analysis_runs_status ON analysis_runs(status, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_analysis_backtest ON backtest_analyses(backtest_id)",
        "CREATE INDEX IF NOT EXISTS idx_conversation_backtest ON analysis_conversations(backtest_id, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_conversation_session ON analysis_conversations(session_id, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_cache_expires ON analysis_cache(expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_cache_backtest ON analysis_cache(backtest_id, created_at DESC)",
    ):
        connection.execute(statement)

    connection.execute("DROP VIEW IF EXISTS expired_cache_entries")
    connection.execute(
        "CREATE VIEW expired_cache_entries AS "
        "SELECT id, cache_key, created_at, expires_at FROM analysis_cache "
        "WHERE expires_at < datetime('now')"
    )
    connection.execute("DROP VIEW IF EXISTS daily_cost_summary")
    connection.execute(
        "CREATE VIEW daily_cost_summary AS SELECT date, analyses_count, cost_usd, "
        "ROUND(cost_usd / NULLIF(analyses_count, 0), 4) AS avg_cost_per_analysis, "
        "anthropic_count, openai_count, local_count, openrouter_count, cache_hits, "
        "cache_misses, ROUND(100.0 * cache_hits / NULLIF(cache_hits + cache_misses, 0), 1) "
        "AS cache_hit_rate_pct FROM analysis_usage ORDER BY date DESC"
    )
    _verify_ai_schema_contract(connection)


def _migration_simplified_analysis_workflow(connection: sqlite3.Connection) -> None:
    """Add automatic run provenance and durable AI classification fields."""
    _add_missing_columns(connection, "backtests", RESULT_PROVENANCE_COLUMNS)
    _add_missing_columns(
        connection,
        "backtest_analyses",
        {
            "strategy_family": "TEXT",
            "strategy_subfamily": "TEXT",
            "family_confidence": "REAL",
            "family_rationale": "TEXT",
            "source_identity_hash": "TEXT",
            "prompt_version": "TEXT",
            "output_schema_version": "TEXT",
            "updated_at": "TIMESTAMP",
        },
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_backtest_provenance_identity "
        "ON backtests(provenance_identity_hash)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_analysis_strategy_family "
        "ON backtest_analyses(strategy_family, updated_at DESC)"
    )


def _verify_simplified_workflow_contract(connection: sqlite3.Connection) -> None:
    missing = set(RESULT_PROVENANCE_COLUMNS) - _columns(connection, "backtests")
    if missing:
        raise MigrationError(
            "backtests is missing automatic provenance columns: "
            + ", ".join(sorted(missing))
        )


def _migration_atomic_result_replacement(connection: sqlite3.Connection) -> None:
    """Permit only transaction-authorized deletion of immutable score history."""
    connection.execute(CORE_TABLE_SQL["backtest_deletion_authorizations"])
    connection.execute("DROP TRIGGER IF EXISTS trg_backtest_scores_immutable_delete")
    connection.execute(
        """
        CREATE TRIGGER trg_backtest_scores_immutable_delete
        BEFORE DELETE ON backtest_scores
        WHEN NOT EXISTS (
            SELECT 1 FROM backtest_deletion_authorizations
            WHERE backtest_id = OLD.backtest_id
        )
        BEGIN
            SELECT RAISE(ABORT, 'backtest_scores rows are immutable');
        END
        """
    )


def _verify_atomic_result_replacement_contract(connection: sqlite3.Connection) -> None:
    if not _table_exists(connection, "backtest_deletion_authorizations"):
        raise MigrationError("required table is missing: backtest_deletion_authorizations")
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' "
        "AND name='trg_backtest_scores_immutable_delete'"
    ).fetchone()
    trigger_sql = str(row[0] or "") if row else ""
    if "backtest_deletion_authorizations" not in trigger_sql:
        raise MigrationError("score-history delete authorization trigger is missing")


def _verify_ai_schema_contract(connection: sqlite3.Connection) -> None:
    for table, required in AI_REQUIRED_COLUMNS.items():
        if not _table_exists(connection, table):
            raise MigrationError(f"required AI table is missing: {table}")
        missing = required - _columns(connection, table)
        if missing:
            raise MigrationError(
                f"{table} is missing AI schema columns: " + ", ".join(sorted(missing))
            )


def _migration_grounded_ai_and_provider_metadata(connection: sqlite3.Connection) -> None:
    """Persist grounded evidence and provider routing/usage metadata additively."""
    for table, columns in AI_PROVIDER_METADATA_COLUMNS.items():
        _add_missing_columns(connection, table, columns)
    connection.execute("DROP VIEW IF EXISTS daily_cost_summary")
    connection.execute(
        "CREATE VIEW daily_cost_summary AS SELECT date, analyses_count, cost_usd, "
        "unknown_cost_count, input_tokens, output_tokens, cached_tokens, reasoning_tokens, "
        "anthropic_count, openai_count, local_count, openrouter_count, cache_hits, cache_misses "
        "FROM analysis_usage ORDER BY date DESC"
    )
    _verify_ai_schema_contract(connection)
    for table, required in AI_PROVIDER_METADATA_COLUMNS.items():
        missing = set(required) - _columns(connection, table)
        if missing:
            raise MigrationError(f"{table} is missing provider metadata: {', '.join(sorted(missing))}")


def _migration_safe_result_cleanup(connection: sqlite3.Connection) -> None:
    """Add bounded-result indexes, ZIP provenance, and durable cleanup manifests."""
    _add_missing_columns(
        connection,
        "backtests",
        {"origin_zip_path": "TEXT", "origin_zip_hash": "TEXT"},
    )
    for statement in CLEANUP_TABLE_SQL.values():
        connection.execute(statement)
    for statement in (
        "CREATE INDEX IF NOT EXISTS idx_backtest_score_grade_date ON backtests(score_grade, run_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_market_date ON backtests(effective_market_type, run_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_strategy_date ON backtests(strategy_name, run_date DESC)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_zip_hash ON backtests(origin_zip_hash)",
        "CREATE INDEX IF NOT EXISTS idx_cleanup_status_created ON result_cleanup_operations(status, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_retired_strategy_active ON retired_strategy_sources(restored_at, retired_at DESC)",
    ):
        connection.execute(statement)


def _verify_safe_result_cleanup_contract(connection: sqlite3.Connection) -> None:
    missing = {"origin_zip_path", "origin_zip_hash"} - _columns(connection, "backtests")
    if missing:
        raise MigrationError("backtests is missing ZIP provenance: " + ", ".join(sorted(missing)))
    for table in CLEANUP_TABLE_SQL:
        if not _table_exists(connection, table):
            raise MigrationError(f"required cleanup table is missing: {table}")


def _migration_backtest_personal_notes(connection: sqlite3.Connection) -> None:
    """Store the personal Markdown note on its owning backtest result."""
    _add_missing_columns(connection, "backtests", {"personal_note": "TEXT"})


def _verify_backtest_personal_notes_contract(connection: sqlite3.Connection) -> None:
    if "personal_note" not in _columns(connection, "backtests"):
        raise MigrationError("backtests is missing personal_note")


def _migration_backtest_resource_safety(connection: sqlite3.Connection) -> None:
    """Persist isolated batch jobs and controlled resource cutoffs."""
    _add_missing_columns(connection, "backtest_jobs", RESOURCE_SAFETY_JOB_COLUMNS)
    _add_missing_columns(connection, "backtest_batches", RESOURCE_SAFETY_BATCH_COLUMNS)
    _add_missing_columns(
        connection, "backtest_batch_items", RESOURCE_SAFETY_BATCH_ITEM_COLUMNS
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_batch_item_rq_job "
        "ON backtest_batch_items(rq_job_id)"
    )


def _verify_backtest_resource_safety_contract(connection: sqlite3.Connection) -> None:
    required = {
        "backtest_jobs": set(RESOURCE_SAFETY_JOB_COLUMNS),
        "backtest_batches": set(RESOURCE_SAFETY_BATCH_COLUMNS),
        "backtest_batch_items": set(RESOURCE_SAFETY_BATCH_ITEM_COLUMNS),
    }
    for table, columns in required.items():
        missing = columns - _columns(connection, table)
        if missing:
            raise MigrationError(
                f"{table} is missing resource-safety columns: "
                + ", ".join(sorted(missing))
            )


def _migration_strategy_favorites(connection: sqlite3.Connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS strategy_favorites (
            strategy_name TEXT NOT NULL PRIMARY KEY
        )
    """)


def _migration_favorites_by_timeframe(connection: sqlite3.Connection) -> None:
    connection.execute("ALTER TABLE strategy_favorites RENAME TO strategy_favorites_legacy")
    connection.execute("""
        CREATE TABLE strategy_favorites (
            strategy_name TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            PRIMARY KEY (strategy_name, timeframe)
        )
    """)
    # Earlier records did not track the clicked timeframe. Carry them forward on the League entry.
    connection.execute("""
        INSERT INTO strategy_favorites (strategy_name, timeframe)
        SELECT f.strategy_name, b.timeframe
        FROM strategy_favorites_legacy f
        JOIN backtests b ON b.id = (
            SELECT candidate.id
            FROM backtests candidate
            WHERE candidate.strategy_name = f.strategy_name
              AND candidate.timeframe IS NOT NULL AND candidate.timeframe != ''
            ORDER BY CAST(candidate.performance_score AS REAL) DESC,
                     candidate.run_date DESC, candidate.id DESC
            LIMIT 1
        )
    """)
    connection.execute("DROP TABLE strategy_favorites_legacy")


def _migration_scoring_profiles(connection):
    connection.execute("""
        CREATE TABLE scoring_profiles (
            config_hash TEXT PRIMARY KEY NOT NULL,
            config_json TEXT NOT NULL,
            active INTEGER NOT NULL CHECK (active IN (0, 1))
        )
    """)
    connection.execute("CREATE UNIQUE INDEX idx_active_scoring_profile ON scoring_profiles(active) WHERE active = 1")


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "core_schema", "2026-08-16-core-schema-v1", _migration_core_schema),
    Migration(
        2,
        "foreign_key_contract_and_indexes",
        "2026-08-16-no-action-fk-and-indexes-v1",
        _migration_foreign_keys_and_indexes,
    ),
    Migration(
        3,
        "mark_unknown_score_provenance",
        "2026-08-16-score-provenance-v1",
        _migration_unknown_score_provenance,
    ),
    Migration(
        4,
        "immutable_score_history",
        "2026-08-16-scoring-v2-history-v1",
        _migration_immutable_score_history,
    ),
    Migration(
        5,
        "research_provenance_and_selection_bias",
        "2026-08-16-authoritative-strategy-and-experiment-v1",
        _migration_research_provenance,
    ),
    Migration(
        6,
        "ai_analysis_and_cache_provenance",
        "2026-08-17-ai-analysis-cache-provenance-v2",
        _migration_ai_analysis_schema,
    ),
    Migration(
        7,
        "simplified_analysis_workflow",
        "2026-08-17-automatic-provenance-and-ai-family-v1",
        _migration_simplified_analysis_workflow,
    ),
    Migration(
        8,
        "atomic_result_replacement",
        "2026-08-17-authorized-score-delete-and-atomic-overwrite-v1",
        _migration_atomic_result_replacement,
    ),
    Migration(
        9,
        "grounded_ai_and_provider_metadata",
        "2026-08-17-grounded-ai-openrouter-provider-metadata-v1",
        _migration_grounded_ai_and_provider_metadata,
    ),
    Migration(
        10,
        "safe_result_cleanup",
        "2026-08-21-safe-result-cleanup-and-zip-provenance-v1",
        _migration_safe_result_cleanup,
    ),
    Migration(
        11,
        "backtest_personal_notes",
        "2026-08-22-backtest-personal-markdown-note-v1",
        _migration_backtest_personal_notes,
    ),
    Migration(
        12,
        "backtest_resource_safety",
        "2026-09-27-isolated-batches-resource-cutoff-v1",
        _migration_backtest_resource_safety,
    ),
    Migration(
        13,
        "strategy_favorites",
        "2026-12-09-strategy-favorites-v1",
        _migration_strategy_favorites,
    ),
    Migration(
        14,
        "favorites_by_timeframe",
        "2026-12-09-favorites-by-timeframe-v1",
        _migration_favorites_by_timeframe,
    ),
    Migration(15, "scoring_profiles", "2026-12-09-scoring-profiles-v1", _migration_scoring_profiles),
)

LATEST_SCHEMA_VERSION = MIGRATIONS[-1].version


def connect_database(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database_path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=30000")
    connection.execute("PRAGMA foreign_keys=ON")
    if int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) != 1:
        connection.close()
        raise MigrationError("failed to enable SQLite foreign-key enforcement")
    return connection


def _ensure_migration_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TIMESTAMP NOT NULL,
            duration_ms INTEGER NOT NULL
        )
        """
    )


def _read_applied(connection: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    if not _table_exists(connection, "schema_migrations"):
        return {}
    return {
        int(row["version"]): row
        for row in connection.execute(
            "SELECT version, name, checksum, applied_at, duration_ms "
            "FROM schema_migrations ORDER BY version"
        )
    }


def _validate_history(
    applied: dict[int, sqlite3.Row], migrations: Sequence[Migration]
) -> None:
    definitions = {migration.version: migration for migration in migrations}
    unknown = sorted(set(applied) - set(definitions))
    if unknown:
        raise MigrationError(f"database contains unknown migration versions: {unknown}")
    expected_prefix = list(range(1, max(applied, default=0) + 1))
    if sorted(applied) != expected_prefix:
        raise MigrationError("schema migration history is not contiguous")
    for version, row in applied.items():
        migration = definitions[version]
        if row["name"] != migration.name or row["checksum"] != migration.checksum:
            raise MigrationError(f"migration {version:03d} definition checksum/name drift")


def _database_checks(connection: sqlite3.Connection) -> tuple[str, list[sqlite3.Row]]:
    quick_rows = connection.execute("PRAGMA quick_check").fetchall()
    quick = "\n".join(str(row[0]) for row in quick_rows)
    foreign_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    return quick, foreign_violations


def _default_backup_dir(database_path: Path) -> Path:
    install_root = database_path.parent.parent
    return install_root / "backups" / "migrations"


def _create_preflight_backup(
    connection: sqlite3.Connection,
    database_path: Path,
    backup_dir: Path,
    current_version: int,
    target_version: int,
) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    filename = (
        f"stratscorer-pre-migration-v{current_version}-to-v{target_version}-"
        f"{timestamp}-{os.getpid()}.db"
    )
    final_path = backup_dir / filename
    partial_path = backup_dir / f".{filename}.partial"
    backup_connection = sqlite3.connect(partial_path)
    try:
        connection.backup(backup_connection)
        quick = backup_connection.execute("PRAGMA quick_check").fetchone()[0]
        if quick != "ok":
            raise MigrationError(f"preflight backup quick_check returned {quick!r}")
        foreign_violations = backup_connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()
        if foreign_violations:
            raise MigrationError(
                "preflight backup foreign_key_check returned "
                f"{len(foreign_violations)} violation(s)"
            )
    except Exception:
        backup_connection.close()
        partial_path.unlink(missing_ok=True)
        raise
    else:
        backup_connection.close()
    os.chmod(partial_path, 0o600)
    partial_path.replace(final_path)
    return final_path


def validate_schema(
    connection: sqlite3.Connection,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> dict[str, object]:
    if int(connection.execute("PRAGMA foreign_keys").fetchone()[0]) != 1:
        raise MigrationError("foreign-key enforcement is disabled on this connection")
    applied = _read_applied(connection)
    _validate_history(applied, migrations)
    latest = migrations[-1].version
    if sorted(applied) != list(range(1, latest + 1)):
        raise MigrationError(
            f"schema is incomplete: applied version {max(applied, default=0)}, expected {latest}"
        )
    missing_tables = sorted(
        (set(CORE_TABLE_SQL) | set(AI_TABLE_SQL) | {"schema_migrations", "backtest_scores", "strategy_favorites"})
        - {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    )
    if missing_tables:
        raise MigrationError("required tables are missing: " + ", ".join(missing_tables))
    _verify_foreign_key_contract(connection)
    _verify_score_history_contract(connection)
    _verify_research_provenance_contract(connection)
    _verify_ai_schema_contract(connection)
    _verify_simplified_workflow_contract(connection)
    _verify_atomic_result_replacement_contract(connection)
    _verify_safe_result_cleanup_contract(connection)
    _verify_backtest_personal_notes_contract(connection)
    _verify_backtest_resource_safety_contract(connection)
    if latest >= 14 and "timeframe" not in _columns(connection, "strategy_favorites"):
        raise MigrationError("strategy_favorites is missing its timeframe column")
    if latest >= 15 and not {"config_hash", "config_json", "active"} <= _columns(connection, "scoring_profiles"):
        raise MigrationError("scoring_profiles schema is incomplete")
    quick, foreign_violations = _database_checks(connection)
    if quick != "ok":
        raise MigrationError(f"PRAGMA quick_check returned {quick!r}")
    if foreign_violations:
        raise MigrationError(
            f"PRAGMA foreign_key_check returned {len(foreign_violations)} violation(s)"
        )
    return {
        "current_version": latest,
        "latest_version": latest,
        "quick_check": quick,
        "foreign_key_violations": 0,
        "foreign_keys_enabled": 1,
    }


def run_migrations(
    database_path: str | Path,
    backup_dir: str | Path | None = None,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> dict[str, object]:
    database_path = Path(database_path).resolve()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    existed_with_data = database_path.exists() and database_path.stat().st_size > 0
    connection = connect_database(database_path)
    backup_path: Path | None = None
    applied_names: list[str] = []
    try:
        quick, foreign_violations = _database_checks(connection)
        if quick != "ok":
            raise MigrationError(f"pre-migration quick_check returned {quick!r}")
        if foreign_violations:
            raise MigrationError(
                f"pre-migration foreign_key_check returned {len(foreign_violations)} violation(s)"
            )

        before_lock = _read_applied(connection)
        _validate_history(before_lock, migrations)
        pending_before_lock = [m for m in migrations if m.version not in before_lock]
        if not pending_before_lock:
            status = validate_schema(connection, migrations)
            status.update(
                {
                    "applied": [],
                    "backup_path": None,
                    "database_path": str(database_path),
                }
            )
            return status
        if pending_before_lock and existed_with_data:
            destination = Path(backup_dir) if backup_dir else _default_backup_dir(database_path)
            backup_path = _create_preflight_backup(
                connection,
                database_path,
                destination.resolve(),
                max(before_lock, default=0),
                migrations[-1].version,
            )

        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN EXCLUSIVE")
        try:
            _ensure_migration_table(connection)
            applied = _read_applied(connection)
            _validate_history(applied, migrations)
            for migration in migrations:
                if migration.version in applied:
                    continue
                started = monotonic()
                migration.apply(connection)
                duration_ms = int((monotonic() - started) * 1000)
                connection.execute(
                    "INSERT INTO schema_migrations "
                    "(version, name, checksum, applied_at, duration_ms) VALUES (?, ?, ?, ?, ?)",
                    (
                        migration.version,
                        migration.name,
                        migration.checksum,
                        datetime.now(timezone.utc).isoformat(),
                        duration_ms,
                    ),
                )
                applied_names.append(f"{migration.version:03d}_{migration.name}")

            quick, foreign_violations = _database_checks(connection)
            if quick != "ok":
                raise MigrationError(f"post-migration quick_check returned {quick!r}")
            if foreign_violations:
                raise MigrationError(
                    f"post-migration foreign_key_check returned "
                    f"{len(foreign_violations)} violation(s)"
                )
            _verify_foreign_key_contract(connection)
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.execute("PRAGMA foreign_keys=ON")

        status = validate_schema(connection, migrations)
        status.update(
            {
                "applied": applied_names,
                "backup_path": str(backup_path) if backup_path else None,
                "database_path": str(database_path),
            }
        )
        return status
    finally:
        connection.close()


def check_schema(database_path: str | Path) -> dict[str, object]:
    database_path = Path(database_path).resolve(strict=True)
    connection = connect_database(database_path)
    try:
        status = validate_schema(connection)
        status["database_path"] = str(database_path)
        return status
    finally:
        connection.close()


def _configured_database_path() -> Path:
    sys.path.insert(0, str(Path(__file__).parent.parent))
    import CONFIG  # pylint: disable=import-outside-toplevel

    return Path(CONFIG.db_dir) / "stratscorer.db"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", help="Path to stratscorer.db")
    parser.add_argument("--backup-dir", help="Directory for pre-migration DB snapshots")
    parser.add_argument(
        "--check", action="store_true", help="Verify current schema without changing it"
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    database_path = Path(args.database) if args.database else _configured_database_path()
    try:
        if args.check:
            result = check_schema(database_path)
            print("No database changes were made.")
        else:
            result = run_migrations(database_path, args.backup_dir)
            if result["applied"]:
                for migration in result["applied"]:
                    print(f"Applied migration: {migration}")
            else:
                print("No pending migrations.")
            if result["backup_path"]:
                print(f"Pre-migration backup: {result['backup_path']}")
        print(
            f"Schema version: {result['current_version']}/{result['latest_version']}"
        )
        print(f"Foreign keys enabled: {result['foreign_keys_enabled']}")
        print(f"PRAGMA quick_check: {result['quick_check']}")
        print(
            "PRAGMA foreign_key_check violations: "
            f"{result['foreign_key_violations']}"
        )
        print("MIGRATION RESULT: PASS")
        return 0
    except (OSError, sqlite3.Error, MigrationError) as exc:
        print(f"MIGRATION RESULT: FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
