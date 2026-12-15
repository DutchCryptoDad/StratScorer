#!/usr/bin/env python3
"""Idempotently calculate, activate, and verify the default scoring version."""

from __future__ import annotations

from dataclasses import dataclass

import database
from scoring_service import DEFAULT_SCORING_VERSION, canonical_hash
from scoring_v2 import load_config


@dataclass(frozen=True)
class RecalculationReport:
    total_backtests: int
    history_rows: int
    complete: int
    rejected: int
    unavailable: int
    active_v2: int
    preserved_fallbacks: int
    unresolved: int
    recalculated: bool


def _current_config_hash() -> str:
    return canonical_hash(database.get_active_scoring_config() or load_config())


def _report(config_hash: str, recalculated: bool) -> RecalculationReport:
    connection = database.get_db_connection()
    total = connection.execute("SELECT COUNT(*) FROM backtests").fetchone()[0]
    rows = connection.execute(
        """
        WITH latest AS (
            SELECT scores.*
            FROM backtest_scores scores
            WHERE scores.scoring_version = ? AND scores.config_hash = ?
              AND scores.id = (
                  SELECT MAX(candidate.id)
                  FROM backtest_scores candidate
                  WHERE candidate.backtest_id = scores.backtest_id
                    AND candidate.scoring_version = scores.scoring_version
                    AND candidate.config_hash = scores.config_hash
              )
        )
        SELECT status, COUNT(*) AS count FROM latest GROUP BY status
        """,
        (DEFAULT_SCORING_VERSION, config_hash),
    ).fetchall()
    statuses = {row["status"]: row["count"] for row in rows}
    history_rows = sum(statuses.values())
    active_v2 = connection.execute(
        "SELECT COUNT(*) FROM backtests WHERE scoring_version = ?",
        (DEFAULT_SCORING_VERSION,),
    ).fetchone()[0]
    preserved_fallbacks = connection.execute(
        """
        WITH latest AS (
            SELECT score.*
            FROM backtest_scores score
            WHERE score.scoring_version = ? AND score.config_hash = ?
              AND score.id = (
                  SELECT MAX(candidate.id)
                  FROM backtest_scores candidate
                  WHERE candidate.backtest_id = score.backtest_id
                    AND candidate.scoring_version = score.scoring_version
                    AND candidate.config_hash = score.config_hash
              )
        )
        SELECT COUNT(*)
        FROM backtests backtest
        JOIN latest ON latest.backtest_id = backtest.id
        WHERE latest.status = 'unavailable'
          AND (
              backtest.scoring_version != ?
              OR backtest.scoring_config_hash != ?
          )
          AND backtest.performance_score IS NOT NULL
        """,
        (
            DEFAULT_SCORING_VERSION,
            config_hash,
            DEFAULT_SCORING_VERSION,
            config_hash,
        ),
    ).fetchone()[0]
    unresolved = connection.execute(
        """
        WITH latest AS (
            SELECT score.*
            FROM backtest_scores score
            WHERE score.scoring_version = ? AND score.config_hash = ?
              AND score.id = (
                  SELECT MAX(candidate.id)
                  FROM backtest_scores candidate
                  WHERE candidate.backtest_id = score.backtest_id
                    AND candidate.scoring_version = score.scoring_version
                    AND candidate.config_hash = score.config_hash
              )
        )
        SELECT COUNT(*)
        FROM backtests backtest
        LEFT JOIN latest ON latest.backtest_id = backtest.id
        WHERE latest.id IS NULL
           OR (
               latest.status IN ('complete', 'rejected')
               AND (
                   backtest.scoring_version != ?
                   OR backtest.scoring_config_hash != ?
               )
           )
           OR (
               latest.status = 'unavailable'
               AND backtest.performance_score IS NULL
               AND (
                   COALESCE(backtest.score_status, '') != 'unavailable'
                   OR COALESCE(backtest.scoring_config_hash, '') != ?
               )
           )
        """,
        (
            DEFAULT_SCORING_VERSION,
            config_hash,
            DEFAULT_SCORING_VERSION,
            config_hash,
            config_hash,
        ),
    ).fetchone()[0]
    connection.close()
    return RecalculationReport(
        total_backtests=total,
        history_rows=history_rows,
        complete=statuses.get("complete", 0),
        rejected=statuses.get("rejected", 0),
        unavailable=statuses.get("unavailable", 0),
        active_v2=active_v2,
        preserved_fallbacks=preserved_fallbacks,
        unresolved=unresolved,
        recalculated=recalculated,
    )


def recalculate_and_verify() -> RecalculationReport:
    """Recalculate only when the current v2 config lacks full DB coverage."""
    config_hash = _current_config_hash()
    before = _report(config_hash, recalculated=False)
    recalculated = (
        before.history_rows != before.total_backtests or before.unresolved != 0
    )
    if recalculated:
        database.calculate_and_update_scores(version=DEFAULT_SCORING_VERSION)
    report = _report(config_hash, recalculated=recalculated)
    if report.history_rows != report.total_backtests or report.unresolved:
        raise RuntimeError(
            "Scoring v2 verification failed: "
            f"history={report.history_rows}/{report.total_backtests}, "
            f"unresolved={report.unresolved}"
        )
    return report


def main() -> int:
    report = recalculate_and_verify()
    action = "recalculated" if report.recalculated else "already current"
    print(f"Default scoring version: {DEFAULT_SCORING_VERSION}")
    print(f"Backtests: {report.total_backtests}")
    print(f"V2 history coverage: {report.history_rows}/{report.total_backtests}")
    print(
        "V2 statuses: "
        f"complete={report.complete}, rejected={report.rejected}, "
        f"unavailable={report.unavailable}"
    )
    print(f"Active v2 scores: {report.active_v2}")
    print(f"Preserved usable fallbacks: {report.preserved_fallbacks}")
    print(f"Action: {action}")
    print("SCORING V2 RECALCULATION: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
