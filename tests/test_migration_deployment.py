"""Deployment gates for explicit database migrations."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

from migrations.run_migrations import run_migrations


ROOT = Path(__file__).parents[1]


def read(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_runtime_paths_do_not_apply_migrations():
    assert "database.init_db()" not in read("app.py")
    assert "database.init_db()" not in read("results_manager.py")
    assert "run_migrations(" not in read("results_manager.py")


def test_install_and_update_apply_then_verify_migrations():
    installer = read("deployment/install.sh")
    updater = read("deployment/update.sh")
    for content in (installer, updater):
        assert "python\" -m migrations.run_migrations" in content or \
            "python -m migrations.run_migrations" in content
        assert "--database" in content
        assert "--backup-dir" in content
        assert "--check" in content
    assert "Services remain stopped" in updater
    assert "Authoritative migration runner is missing" in updater


def test_update_recalculates_and_verifies_v2_before_starting_services():
    updater = read("deployment/update.sh")
    assert 'SCORING_RECALCULATOR="$INSTALL_DIR/recalculate_scores.py"' in updater
    assert 'runuser -u stratscorer' in updater
    assert "SCORING V2" not in updater  # status is emitted by the Python verifier
    recalculation = updater.index('"$SCORING_RECALCULATOR"')
    normal_restart = updater.index("# Step 8: Restart services")
    assert recalculation < normal_restart
    assert "Scoring v2 recalculation or verification failed" in updater
    assert "Services remain stopped" in updater


def test_services_refuse_incomplete_schema():
    for unit in (
        "deployment/systemd/stratscorer-web.service",
        "deployment/systemd/stratscorer-worker.service",
    ):
        content = read(unit)
        assert "ExecStartPre=" in content
        assert "migrations.run_migrations" in content
        assert "--check" in content


def test_standalone_worker_requires_current_schema(tmp_path):
    """Run the real schema check and record whether the worker is invoked."""
    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "activate").write_text(
        'export PATH="$PWD/.venv/bin:$PATH"\n'
        'python() { "$WORKER_TEST_PYTHON" "$@"; }\n'
    )
    worker = bin_dir / "rq"
    worker.write_text("#!/bin/sh\necho 'Worker invoked' \"$@\"\n")
    worker.chmod(0o755)
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "STRATSCORER_DB_DIR": str(tmp_path / "data"),
        "WORKER_TEST_PYTHON": sys.executable,
    }
    # The worker resolves its venv and service files relative to the launcher.
    for name in ("start_worker.sh", "deployment/runtime.sh", "deployment/config/environment"):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, target)
    (tmp_path / "deployment/config/runtime.env").write_text(
        "REDIS_HOST=127.0.0.2\nREDIS_PORT=22831\nREDIS_DB=6\n"
    )
    for key in ("REDIS_HOST", "REDIS_PORT", "REDIS_DB"):
        env.pop(key, None)
    command = ["bash", str(tmp_path / "start_worker.sh")]

    failed = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert failed.returncode != 0
    assert "MIGRATION RESULT: FAIL" in failed.stderr
    assert "Worker invoked" not in failed.stdout

    run_migrations(tmp_path / "data" / "stratscorer.db")
    passed = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert passed.returncode == 0, passed.stderr
    assert "MIGRATION RESULT: PASS" in passed.stdout
    assert "Worker invoked" in passed.stdout
    assert "--url redis://127.0.0.2:22831/6" in passed.stdout


def test_health_check_includes_schema_and_foreign_key_gates():
    content = read("deployment/health-check.sh")
    assert "migrations.run_migrations" in content
    assert "PRAGMA foreign_key_check" in content
    assert 'SCHEMA_OK="1"' not in content
    assert "SCHEMA_OK=1" in content
