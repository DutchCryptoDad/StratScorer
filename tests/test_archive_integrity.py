"""Recovery regression for maintenance option 6, using only temporary data."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile

import CONFIG
import database
from tests.test_backup_script import create_fixture, run_backup
from tests.test_restore_script import run_restore


MENU = Path(__file__).parents[1] / "deployment/maintenance.sh"


def _snapshot(path):
    """Check all relationships and fingerprint every table with row multiplicity."""
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        summary = {}
        for (name,) in tables:
            quoted = name.replace('"', '""')
            rows = sorted(map(repr, db.execute(f'SELECT * FROM "{quoted}"')))
            summary[name] = len(rows), sha256(repr(rows).encode()).hexdigest()
        assert db.execute("SELECT count(*) FROM backtest_scores WHERE backtest_id=1").fetchone()[0] >= 2
        assert db.execute("SELECT count(*) FROM trades WHERE backtest_id=1").fetchone()[0] == 1
        return summary


def _prepare(root):
    """Use the migrated scoring fixture and separate evidence for each result."""
    # Exercise recovery across the historical and active scoring models.
    database.calculate_and_update_scores(version="v2.0")
    database.calculate_and_update_scores()
    path = root / "data/stratscorer.db"
    fields = ("json_file_path", "strategy_file_path", "config_file_path")
    originals = ("trade_data_jsons/result.json", "strategy_and_config_files/result.py",
                 "strategy_and_config_files/result_config.json")
    files = {}
    path.unlink()
    with closing(sqlite3.connect(Path(CONFIG.db_dir) / path.name)) as source, \
            closing(sqlite3.connect(path)) as db:
        source.backup(db)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("UPDATE backtests SET run_date='2000-01-01' WHERE id=1")
        db.execute("INSERT INTO trades(backtest_id, pair) VALUES (1, 'TEST/USDT')")
        for (key,) in db.execute("SELECT id FROM backtests").fetchall():
            for field, original in zip(fields, originals):
                template = root / original
                asset = template.with_name(f"{key}_{template.name}")
                asset.write_bytes(template.read_bytes() + b" " * key)
                files[key, field] = asset
                db.execute(f"UPDATE backtests SET {field}=? WHERE id=?", (str(asset), key))
        db.commit()
    return path, files


def test_archive_integrity(test_db, tmp_path):
    """Repeat the obsolete selection and verify that no evidence is moved."""
    root, _ = create_fixture(tmp_path)
    path, files = _prepare(root)
    expected = _snapshot(path)
    original = path.read_bytes()
    script = MENU.read_text().replace('INSTALL_DIR="/opt/ss26"', 'INSTALL_DIR="$1"')
    assert "/opt/" not in script
    for _ in range(2):
        result = subprocess.run(["bash", "-c", script, "test", str(root)],
                                input="6\nyes\n8\n", capture_output=True, text=True, timeout=10)
        assert result.returncode == 0
        assert "No results were changed" in result.stdout
        assert path.read_bytes() == original
        assert _snapshot(path) == expected
        assert all(asset.exists() for asset in files.values())
        assert not (root / "archive").exists()


def test_interrupted_snapshot_retry_and_restore(test_db, tmp_path):
    """Interrupt tar after SQLite backup, retry, verify and recover the full set."""
    root, user = create_fixture(tmp_path)
    path, files = _prepare(root)
    expected = _snapshot(path)
    hashes = {key: sha256(asset.read_bytes()).hexdigest() for key, asset in files.items()}
    destination = tmp_path / "backups"
    wrapper = tmp_path / "tar"
    wrapper.write_text('#!/bin/sh\nif [ "$1" = -czf ]; then touch "$0.started"; kill -TERM $$; fi\n'
                       'exec /usr/bin/tar "$@"\n')
    wrapper.chmod(0o700)
    attempt = run_backup(root, user, destination,
                         env_overrides={"PATH": f"{tmp_path}:{os.environ['PATH']}"})
    assert attempt.returncode != 0 and (tmp_path / "tar.started").exists()
    assert not any(item.is_dir() for item in destination.iterdir())
    assert _snapshot(path) == expected
    assert {key: sha256(asset.read_bytes()).hexdigest() for key, asset in files.items()} == hashes
    result = run_backup(root, user, destination)
    assert result.returncode == 0, result.stderr
    backup, = [item for item in destination.iterdir() if item.is_dir()]
    assert (backup / "COMPLETE").exists()
    assert _snapshot(path) == _snapshot(backup / path.name) == expected
    manifest = json.loads((backup / "MANIFEST.json").read_text())
    refs = manifest["artifact_reconciliation"]["artifacts"]
    assert len(refs) == len(files) == 3 * expected["backtests"][0]
    with tarfile.open(backup / "files.tar.gz") as archive:
        seen = set()
        for ref in refs:
            key = ref["backtest_id"], ref["field"]
            assert ref["stored_path"] == str(files[key])
            data = archive.extractfile(ref["archive_member"]).read()
            assert sha256(data).hexdigest() == ref["sha256"] == hashes[key]
            seen.add(key)
        assert seen == set(files)
    for asset in files.values():
        asset.unlink()
    # Simulate complete database loss without bypassing immutable score triggers.
    path.rename(tmp_path / "original.db")
    restored = run_restore(root, user, backup, "--yes", "--no-service-control")
    assert restored.returncode == 0, restored.stderr
    assert _snapshot(path) == expected
    assert {key: sha256(asset.read_bytes()).hexdigest() for key, asset in files.items()} == hashes
