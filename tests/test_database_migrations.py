"""Regression tests for transactional migrations and SQLite FK enforcement."""

import multiprocessing
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

import CONFIG
import database
from migrations.run_migrations import (
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    Migration,
    MigrationError,
    check_schema,
    run_migrations,
)


def table_names(connection):
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _columns_for_test(connection, table):
    return {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}


def schema_snapshot(connection):
    return connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()


def create_historical_database(path):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA foreign_keys=ON;
        CREATE TABLE campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            completed_at TIMESTAMP,
            status TEXT DEFAULT 'active'
        );
        CREATE TABLE backtests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            strategy_name TEXT NOT NULL,
            run_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            job_id TEXT,
            campaign_id INTEGER,
            timeframe TEXT,
            performance_score REAL,
            score_grade TEXT,
            score_rating TEXT,
            json_file_path TEXT,
            strategy_file_path TEXT,
            config_file_path TEXT,
            FOREIGN KEY (campaign_id) REFERENCES campaigns(id)
        );
        CREATE TABLE backtest_jobs (
            id TEXT PRIMARY KEY,
            strategy_name TEXT NOT NULL,
            result_id INTEGER,
            campaign_id INTEGER,
            FOREIGN KEY (result_id) REFERENCES backtests(id),
            FOREIGN KEY (campaign_id) REFERENCES campaigns(id)
        );
        CREATE TABLE backtest_batches (
            id TEXT PRIMARY KEY,
            status TEXT DEFAULT 'queued'
        );
        CREATE TABLE backtest_batch_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            strategy_name TEXT NOT NULL,
            FOREIGN KEY (batch_id) REFERENCES backtest_batches(id)
        );
        CREATE TABLE trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            backtest_id INTEGER NOT NULL,
            pair TEXT NOT NULL,
            profit_abs REAL,
            FOREIGN KEY (backtest_id) REFERENCES backtests(id)
        );
        INSERT INTO campaigns (id, name) VALUES (7, 'historical');
        INSERT INTO backtests (
            id, strategy_name, job_id, campaign_id, timeframe,
            performance_score, score_grade, score_rating,
            json_file_path, strategy_file_path, config_file_path
        ) VALUES (
            42, 'HistoricalStrategy', 'job-42', 7, '4h',
            88.5, 'A', 'Strong', '/results/42.json', '/strategies/42.py',
            '/configs/42.json'
        );
        INSERT INTO backtest_jobs (id, strategy_name, result_id, campaign_id)
            VALUES ('job-42', 'HistoricalStrategy', 42, 7);
        INSERT INTO trades (id, backtest_id, pair, profit_abs)
            VALUES (99, 42, 'BTC/USDT', 12.5);
        INSERT INTO backtest_batches (id) VALUES ('batch-1');
        INSERT INTO backtest_batch_items (id, batch_id, strategy_name)
            VALUES (3, 'batch-1', 'HistoricalStrategy');
        """
    )
    connection.commit()
    connection.close()


def migration_process(database_path, backup_dir, output_queue):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "migrations.run_migrations",
            "--database",
            database_path,
            "--backup-dir",
            backup_dir,
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    output_queue.put((result.returncode, result.stdout, result.stderr))


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="stratscorer-migration-")
        self.root = Path(self.temporary.name)
        self.database_path = self.root / "db" / "stratscorer.db"
        self.backup_dir = self.root / "backups"

    def tearDown(self):
        self.temporary.cleanup()

    def test_fresh_schema_is_complete_and_repeated_run_is_read_only(self):
        first = run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.execute("INSERT INTO backtests (id, strategy_name) VALUES (11, 'KeepMe')")
        connection.commit()
        before_schema = schema_snapshot(connection)
        before_row = connection.execute("SELECT * FROM backtests WHERE id=11").fetchone()
        connection.close()

        second = run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        after_schema = schema_snapshot(connection)
        after_row = connection.execute("SELECT * FROM backtests WHERE id=11").fetchone()
        connection.close()

        self.assertEqual(first["current_version"], LATEST_SCHEMA_VERSION)
        self.assertEqual(first["applied"], [
            "001_core_schema",
            "002_foreign_key_contract_and_indexes",
            "003_mark_unknown_score_provenance",
            "004_immutable_score_history",
            "005_research_provenance_and_selection_bias",
            "006_ai_analysis_and_cache_provenance",
            "007_simplified_analysis_workflow",
            "008_atomic_result_replacement",
            "009_grounded_ai_and_provider_metadata",
            "010_safe_result_cleanup",
            "011_backtest_personal_notes",
            "012_backtest_resource_safety",
            "013_strategy_favorites",
            "014_favorites_by_timeframe",
            "015_scoring_profiles",
        ])
        self.assertEqual(second["applied"], [])
        self.assertEqual(before_schema, after_schema)
        self.assertEqual(before_row, after_row)
        self.assertEqual(list(self.backup_dir.glob("*.db")), [])

        connection = sqlite3.connect(self.database_path)
        job_columns = _columns_for_test(connection, "backtest_jobs")
        batch_columns = _columns_for_test(connection, "backtest_batches")
        item_columns = _columns_for_test(connection, "backtest_batch_items")
        connection.close()
        self.assertIn("terminal_reason_code", job_columns)
        self.assertIn("cut_off_count", batch_columns)
        self.assertIn("rq_job_id", item_columns)

    def test_strategy_favorites_upgrade_keeps_the_league_timeframe(self):
        """Old strategy-wide stars become one favorite on the existing League winner."""
        run_migrations(self.database_path, self.backup_dir, migrations=MIGRATIONS[:13])
        with sqlite3.connect(self.database_path) as connection:
            connection.executemany(
                "INSERT INTO backtests (id, strategy_name, timeframe, performance_score, run_date) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (101, "Example", "1h", 82, "2026-12-01"),
                    (102, "Example", "4h", 82, "2026-12-02"),
                    (103, "Example", "1d", 50, "2026-12-03"),
                ],
            )
            connection.execute("INSERT INTO strategy_favorites VALUES ('Example')")
        result = run_migrations(self.database_path, self.backup_dir)

        self.assertEqual(result["applied"], ["014_favorites_by_timeframe", "015_scoring_profiles"])
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute("SELECT strategy_name, timeframe FROM strategy_favorites").fetchall(),
                [("Example", "4h")],
            )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM backtests").fetchone()[0], 3)

    def test_version_10_upgrade_adds_personal_note_and_preserves_results(self):
        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "INSERT INTO backtests (id, strategy_name) VALUES (43, 'NoteUpgradeFixture')"
        )
        connection.execute("DELETE FROM schema_migrations WHERE version >= 11")
        connection.execute("DROP TABLE strategy_favorites")
        connection.execute("DROP TABLE scoring_profiles")
        connection.execute("ALTER TABLE backtests DROP COLUMN personal_note")
        connection.commit()
        connection.close()

        result = run_migrations(self.database_path, self.backup_dir)

        connection = sqlite3.connect(self.database_path)
        columns = _columns_for_test(connection, "backtests")
        row = connection.execute(
            "SELECT strategy_name, personal_note FROM backtests WHERE id = 43"
        ).fetchone()
        connection.close()
        self.assertEqual(result["applied"], [
            "011_backtest_personal_notes", "012_backtest_resource_safety",
            "013_strategy_favorites", "014_favorites_by_timeframe", "015_scoring_profiles"
        ])
        self.assertIn("personal_note", columns)
        self.assertEqual(row, ("NoteUpgradeFixture", None))

        backup = sqlite3.connect(result["backup_path"])
        self.assertNotIn("personal_note", _columns_for_test(backup, "backtests"))
        self.assertEqual(
            backup.execute("SELECT strategy_name FROM backtests WHERE id = 43").fetchone()[0],
            "NoteUpgradeFixture",
        )
        backup.close()

    def test_historical_upgrade_preserves_ids_links_scores_paths_and_rows(self):
        self.database_path.parent.mkdir(parents=True)
        create_historical_database(self.database_path)

        result = run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        backtest = connection.execute("SELECT * FROM backtests WHERE id=42").fetchone()
        trade = connection.execute("SELECT * FROM trades WHERE id=99").fetchone()
        job = connection.execute("SELECT * FROM backtest_jobs WHERE id='job-42'").fetchone()
        item = connection.execute("SELECT * FROM backtest_batch_items WHERE id=3").fetchone()
        versions = connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
        migrated_tables = table_names(connection)
        connection.close()

        self.assertEqual(backtest["strategy_name"], "HistoricalStrategy")
        self.assertEqual(backtest["performance_score"], 88.5)
        self.assertEqual(backtest["scoring_version"], "unknown")
        self.assertIsNone(backtest["scoring_config_hash"])
        self.assertEqual(backtest["evaluation_role"], "research")
        self.assertIsNone(backtest["strategy_source_hash"])
        self.assertEqual(backtest["json_file_path"], "/results/42.json")
        self.assertEqual(backtest["strategy_file_path"], "/strategies/42.py")
        self.assertEqual(backtest["config_file_path"], "/configs/42.json")
        self.assertEqual(trade["backtest_id"], 42)
        self.assertEqual(job["result_id"], 42)
        self.assertEqual(job["campaign_id"], 7)
        self.assertEqual(item["batch_id"], "batch-1")
        self.assertEqual([row[0] for row in versions], list(range(1, LATEST_SCHEMA_VERSION + 1)))
        self.assertTrue(
            {"analysis_runs", "analysis_cache", "analysis_conversations"}.issubset(
                migrated_tables
            )
        )
        backup_path = Path(result["backup_path"])
        self.assertTrue(backup_path.is_file())
        backup = sqlite3.connect(backup_path)
        self.assertEqual(
            backup.execute("SELECT strategy_name FROM backtests WHERE id=42").fetchone()[0],
            "HistoricalStrategy",
        )
        self.assertNotIn("schema_migrations", table_names(backup))
        self.assertEqual(backup.execute("PRAGMA quick_check").fetchone()[0], "ok")
        backup.close()
        self.assertEqual(check_schema(self.database_path)["foreign_key_violations"], 0)

    def test_legacy_ai_cache_rows_survive_canonical_upgrade(self):
        self.database_path.parent.mkdir(parents=True)
        create_historical_database(self.database_path)
        connection = sqlite3.connect(self.database_path)
        connection.executescript(
            """
            CREATE TABLE analysis_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cache_key TEXT UNIQUE NOT NULL,
                result_json TEXT NOT NULL,
                provider TEXT,
                model TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP NOT NULL,
                hit_count INTEGER DEFAULT 0
            );
            CREATE TABLE analysis_usage (
                date DATE PRIMARY KEY NOT NULL,
                analyses_count INTEGER DEFAULT 0,
                tokens_used INTEGER DEFAULT 0,
                cost_usd REAL DEFAULT 0.0,
                anthropic_count INTEGER DEFAULT 0,
                openai_count INTEGER DEFAULT 0,
                local_count INTEGER DEFAULT 0,
                cache_hits INTEGER DEFAULT 0,
                cache_misses INTEGER DEFAULT 0
            );
            INSERT INTO analysis_cache
                (cache_key, result_json, provider, model, expires_at, hit_count)
            VALUES ('legacy-key', '{}', 'local', 'old-model', '2099-01-01', 4);
            """
        )
        connection.commit()
        connection.close()

        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        cache = connection.execute(
            "SELECT cache_key, model, hit_count, provenance_json FROM analysis_cache"
        ).fetchone()
        usage_columns = _columns_for_test(connection, "analysis_usage")
        connection.close()

        self.assertEqual(cache["cache_key"], "legacy-key")
        self.assertEqual(cache["model"], "old-model")
        self.assertEqual(cache["hit_count"], 4)
        self.assertIsNone(cache["provenance_json"])
        self.assertIn("openrouter_count", usage_columns)

    def test_failed_migration_rolls_back_every_change_and_retains_backup(self):
        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.execute("INSERT INTO backtests (id, strategy_name) VALUES (5, 'Original')")
        connection.commit()
        connection.close()

        def fail_after_changes(connection):
            connection.execute("UPDATE backtests SET strategy_name='Mutated' WHERE id=5")
            connection.execute("CREATE TABLE should_rollback (id INTEGER)")
            raise MigrationError("injected failure")

        failing = (*MIGRATIONS, Migration(LATEST_SCHEMA_VERSION + 1, "injected_failure", "test-v1", fail_after_changes))
        with self.assertRaisesRegex(MigrationError, "injected failure"):
            run_migrations(self.database_path, self.backup_dir, failing)

        connection = sqlite3.connect(self.database_path)
        self.assertEqual(
            connection.execute("SELECT strategy_name FROM backtests WHERE id=5").fetchone()[0],
            "Original",
        )
        self.assertNotIn("should_rollback", table_names(connection))
        self.assertEqual(
            connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0],
            LATEST_SCHEMA_VERSION,
        )
        self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
        connection.close()
        self.assertEqual(len(list(self.backup_dir.glob("*.db"))), 1)
        self.assertEqual(list(self.backup_dir.glob("*.partial")), [])

    def test_interrupted_legacy_rename_is_recovered_without_losing_rows(self):
        self.database_path.parent.mkdir(parents=True)
        connection = sqlite3.connect(self.database_path)
        connection.execute(
            "CREATE TABLE backtests_new (id INTEGER PRIMARY KEY, strategy_name TEXT NOT NULL, "
            "performance_score REAL, json_file_path TEXT)"
        )
        connection.execute(
            "INSERT INTO backtests_new VALUES (71, 'Recovered', 77.0, '/recovered.json')"
        )
        connection.commit()
        connection.close()

        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        row = connection.execute(
            "SELECT id, strategy_name, performance_score, json_file_path, scoring_version "
            "FROM backtests"
        ).fetchone()
        self.assertEqual(row, (71, "Recovered", 77.0, "/recovered.json", "unknown"))
        self.assertNotIn("backtests_new", table_names(connection))
        connection.close()

    def test_ambiguous_interrupted_table_fails_without_data_loss(self):
        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        connection.execute("DELETE FROM schema_migrations")
        connection.execute(
            "CREATE TABLE backtests_new (id INTEGER PRIMARY KEY, strategy_name TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO backtests_new VALUES (99, 'DoNotGuess')")
        connection.commit()
        connection.close()

        with self.assertRaisesRegex(MigrationError, "refusing to guess"):
            run_migrations(self.database_path, self.backup_dir)

        connection = sqlite3.connect(self.database_path)
        self.assertEqual(
            connection.execute("SELECT strategy_name FROM backtests_new WHERE id=99").fetchone()[0],
            "DoNotGuess",
        )
        self.assertIn("backtests", table_names(connection))
        connection.close()

    def test_application_connections_enforce_foreign_keys_and_delete_contract(self):
        original_db_dir = CONFIG.db_dir
        CONFIG.db_dir = str(self.database_path.parent)
        try:
            database.init_db()
            first = database.get_db_connection()
            second = database.get_db_connection()
            self.assertEqual(first.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(second.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError):
                first.execute(
                    "INSERT INTO trades (backtest_id, pair) VALUES (99999, 'BTC/USDT')"
                )
            first.rollback()
            with self.assertRaises(sqlite3.IntegrityError):
                first.execute(
                    "INSERT INTO backtest_jobs (id, strategy_name, campaign_id) "
                    "VALUES ('orphan-job', 'Broken', 99999)"
                )
            first.rollback()
            with self.assertRaises(sqlite3.IntegrityError):
                first.execute(
                    "INSERT INTO backtest_batch_items (batch_id, strategy_name) "
                    "VALUES ('missing-batch', 'Broken')"
                )
            first.rollback()
            first.close()
            second.close()

            connection = database.get_db_connection()
            connection.execute("INSERT INTO campaigns (id, name) VALUES (1, 'protected')")
            connection.execute(
                "INSERT INTO backtests (id, strategy_name, campaign_id) VALUES (10, 'DeleteMe', 1)"
            )
            connection.execute(
                "INSERT INTO trades (backtest_id, pair) VALUES (10, 'ETH/USDT')"
            )
            connection.execute(
                "INSERT INTO backtest_jobs (id, strategy_name, result_id) "
                "VALUES ('linked-job', 'DeleteMe', 10)"
            )
            connection.execute(
                "INSERT INTO backtest_scores ("
                "backtest_id, scoring_version, metric_schema, config_hash, "
                "data_hash, status, recommendation, components_json"
                ") VALUES (10, 'v2.0', 'test', 'config', 'data', "
                "'complete', 'test', '{}')"
            )
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM campaigns WHERE id=1")
            connection.rollback()
            with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
                connection.execute("DELETE FROM backtest_scores WHERE backtest_id=10")
            connection.rollback()
            connection.close()

            database.delete_backtest(10)
            connection = database.get_db_connection()
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM backtests WHERE id=10").fetchone()[0], 0
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM trades WHERE backtest_id=10").fetchone()[0], 0
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM backtest_scores WHERE backtest_id=10"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM backtest_deletion_authorizations"
                ).fetchone()[0],
                0,
            )
            self.assertIsNone(
                connection.execute(
                    "SELECT result_id FROM backtest_jobs WHERE id='linked-job'"
                ).fetchone()[0]
            )
            connection.close()
        finally:
            CONFIG.db_dir = original_db_dir

    def test_incomplete_schema_check_is_read_only_and_fails(self):
        self.database_path.parent.mkdir(parents=True)
        connection = sqlite3.connect(self.database_path)
        connection.execute("CREATE TABLE sentinel (value TEXT)")
        connection.execute("INSERT INTO sentinel VALUES ('unchanged')")
        connection.commit()
        connection.close()

        with self.assertRaisesRegex(MigrationError, "schema is incomplete"):
            check_schema(self.database_path)

        connection = sqlite3.connect(self.database_path)
        self.assertEqual(connection.execute("SELECT value FROM sentinel").fetchone()[0], "unchanged")
        self.assertEqual(table_names(connection), {"sentinel"})
        connection.close()

    def test_two_concurrent_runners_produce_one_complete_history(self):
        self.database_path.parent.mkdir(parents=True)
        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        processes = [
            context.Process(
                target=migration_process,
                args=(str(self.database_path), str(self.backup_dir), queue),
            )
            for _ in range(2)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(30)
            self.assertEqual(process.exitcode, 0)
        outputs = [queue.get(timeout=5) for _ in processes]
        self.assertTrue(all(returncode == 0 for returncode, _, _ in outputs), outputs)

        connection = sqlite3.connect(self.database_path)
        versions = connection.execute(
            "SELECT version, COUNT(*) FROM schema_migrations GROUP BY version ORDER BY version"
        ).fetchall()
        connection.close()
        self.assertEqual(
            versions,
            [(version, 1) for version in range(1, LATEST_SCHEMA_VERSION + 1)],
        )

    def test_score_history_schema_is_immutable_and_preserves_active_v1_columns(self):
        run_migrations(self.database_path, self.backup_dir)
        connection = sqlite3.connect(self.database_path)
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(backtests)")
        }
        self.assertTrue(
            {
                "scoring_data_hash",
                "scoring_metric_schema",
                "score_status",
                "score_recommendation",
                "score_expectancy_r",
                "score_expectancy_sample_size",
                "score_deal_breakers_json",
                "score_unavailable_reasons_json",
            }.issubset(columns)
        )
        connection.execute("INSERT INTO backtests (id, strategy_name) VALUES (1, 'ScoreMe')")
        connection.execute(
            """
            INSERT INTO backtest_scores (
                backtest_id, scoring_version, metric_schema, config_hash,
                data_hash, status, recommendation, components_json
            ) VALUES (1, 'v1.0', 'stratscorer.score.v1-legacy', 'config',
                      'data', 'complete', 'legacy', '{}')
            """
        )
        connection.commit()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            connection.execute(
                "UPDATE backtest_scores SET total_score=99 WHERE backtest_id=1"
            )
        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            connection.execute("DELETE FROM backtest_scores WHERE backtest_id=1")
        connection.close()
        self.assertEqual(check_schema(self.database_path)["foreign_keys_enabled"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
