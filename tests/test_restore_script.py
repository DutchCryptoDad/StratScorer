import os
import sqlite3
import subprocess
import shutil
from pathlib import Path

from tests.test_backup_script import create_fixture, run_backup


RESTORE_SCRIPT = Path(__file__).parents[1] / "deployment" / "restore.sh"


def create_backup(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    backup_result = run_backup(install_dir, user_data_dir, destination)
    assert backup_result.returncode == 0, backup_result.stderr
    backup = next(path for path in destination.iterdir() if path.is_dir())
    return install_dir, user_data_dir, backup


def run_restore(install_dir, user_data_dir, backup, *extra_args, env_overrides=None):
    environment = {**os.environ, **(env_overrides or {})}
    return subprocess.run(
        [
            "bash",
            str(RESTORE_SCRIPT),
            str(backup),
            "--install-dir",
            str(install_dir),
            "--user-data-dir",
            str(user_data_dir),
            *extra_args,
        ],
        text=True,
        capture_output=True,
        env=environment,
    )


def test_dry_run_verifies_without_changing_production(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    result_file = install_dir / "trade_data_jsons" / "result.json"
    result_file.write_text("changed")

    result = run_restore(install_dir, user_data_dir, backup, "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "RESTORE DRY RUN: PASS" in result.stdout
    assert result_file.read_text() == "changed"


def test_restore_recovers_database_and_archived_files(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    result_file = install_dir / "trade_data_jsons" / "result.json"
    result_file.write_text("changed")
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    connection.execute("DELETE FROM backtests")
    connection.commit()
    connection.close()

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--yes",
        "--no-service-control",
    )

    assert result.returncode == 0, result.stderr
    assert "RESTORE RESULT: PASS" in result.stdout
    assert result_file.read_text() == '{"strategy": {"Example": {}}}'
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    assert connection.execute("SELECT COUNT(*) FROM backtests").fetchone()[0] == 1
    connection.close()


def test_restore_rejects_tampered_backup_before_changes(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    live_db = install_dir / "data" / "stratscorer.db"
    original_database = live_db.read_bytes()
    (backup / "files.tar.gz").write_bytes(b"tampered")

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--yes",
        "--no-service-control",
    )

    assert result.returncode != 0
    assert "RESTORE RESULT: FAIL" in result.stderr
    assert live_db.read_bytes() == original_database


def test_database_only_restore_preserves_files(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    result_file = install_dir / "trade_data_jsons" / "result.json"
    original_result = result_file.read_text()
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    connection.execute("DELETE FROM trades")
    connection.commit()
    connection.close()

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--database-only",
        "--yes",
        "--no-service-control",
    )

    assert result.returncode == 0, result.stderr
    assert "Selection: database only" in result.stdout
    assert result_file.read_text() == original_result
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    assert connection.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 2
    connection.close()


def test_files_only_restore_preserves_database(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    result_file = install_dir / "trade_data_jsons" / "result.json"
    result_file.write_text('{"strategy": {"Changed": {}}}')
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    connection.execute("DELETE FROM trades")
    connection.commit()
    connection.close()

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--files-only",
        "--yes",
        "--no-service-control",
    )

    assert result.returncode == 0, result.stderr
    assert "Selection: files only" in result.stdout
    assert result_file.read_text() == '{"strategy": {"Example": {}}}'
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    assert connection.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 0
    connection.close()


def test_clean_host_restore_recreates_runtime_and_code(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    for child in list(install_dir.iterdir()):
        if child.name != "backups":
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    shutil.rmtree(user_data_dir)
    user_data_dir.mkdir()

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--yes",
        "--no-service-control",
    )

    assert result.returncode == 0, result.stderr
    assert (install_dir / "data" / "stratscorer.db").is_file()
    assert (install_dir / "app.py").is_file()
    assert (install_dir / "migrations" / "001.sql").is_file()
    assert (user_data_dir / "strategies" / "Example.py").is_file()
    connection = sqlite3.connect(install_dir / "data" / "stratscorer.db")
    assert connection.execute("SELECT COUNT(*) FROM backtests").fetchone()[0] == 1
    connection.close()


def test_post_change_failure_rolls_back_all_archive_targets(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    result_file = install_dir / "trade_data_jsons" / "result.json"
    result_file.write_text("live-before-restore")
    previously_absent = install_dir / "static" / "report.js"
    previously_absent.unlink()

    real_python = shutil.which("python3")
    assert real_python
    wrapper_dir = install_dir / ".venv" / "bin"
    wrapper_dir.mkdir(parents=True)
    wrapper = wrapper_dir / "python"
    wrapper.write_text(
        "#!/bin/sh\n"
        'if [ "$2" = verify-restored-files ]; then exit 97; fi\n'
        f'exec "{real_python}" "$@"\n'
    )
    wrapper.chmod(0o755)

    result = run_restore(
        install_dir,
        user_data_dir,
        backup,
        "--yes",
        "--no-service-control",
    )

    assert result.returncode != 0
    assert "applying automatic rollback" in result.stderr
    assert result_file.read_text() == "live-before-restore"
    assert not previously_absent.exists()


def test_recovery_assets(tmp_path):
    """Recover an application, prompt and daily series into empty roots."""
    import sys
    from tests.test_btc_benchmark import _strategy, _write_btc

    root, user = create_fixture(tmp_path)
    source = Path(__file__).resolve().parents[1]
    for path in source.glob("*.py"):
        shutil.copy(path, root)
    shutil.copytree(source / "migrations", root / "migrations", dirs_exist_ok=True)
    shutil.copy(source / "requirements-mcp.txt", root)
    dest = tmp_path / "bundles"
    assert run_backup(root, user, dest).returncode != 0
    shutil.copytree(source / "prompts", root / "prompts")
    btc = root / "data/BTC_USDT-1d.feather"
    _write_btc(btc)
    expected = btc.read_bytes()
    result = run_backup(root, user, dest)
    assert result.returncode == 0, result.stderr
    backup = next(dest.glob("stratscorer-*"))
    for folder in (root, user):
        shutil.rmtree(folder)
        folder.mkdir()
    result = run_restore(root, user, backup, "--yes", "--no-service-control",
                         env_overrides={"STRATSCORER_SERVICE_USER": "fixture-no-user"})
    assert result.returncode == 0, result.stderr
    assert "RESTORE RESULT: INCOMPLETE" in result.stdout  # SDK absent on this host
    assert btc.read_bytes() == expected
    prompt = Path("prompts/strategy_review.md")
    assert (root / prompt).read_bytes() == (source / prompt).read_bytes()
    import json
    check = subprocess.run([sys.executable, "-B", "-c", """
from pathlib import Path
import json
import sys
import zipfile
import analysis_service
import btc_benchmark
import report_export
import CONFIG
assert Path(analysis_service.__file__).parent == Path.cwd()
strategy = json.load(sys.stdin)
path = btc_benchmark.benchmark_path(CONFIG.btc_benchmark_file, CONFIG.db_dir)
result = btc_benchmark.build_btc_benchmark(strategy, path)
assert result['status'] == 'complete'
assert abs(result['metrics']['strategy']['total_return_pct'] - 5) < 1e-6
assert result['metrics']['btc']['total_return_pct'] > 0
report_export.export_strategy_report(1, {'strategy': {'Example': strategy}}, {},
                                     {'strategy_name': 'Example', 'timeframe': '1h'}, 'check.docx')
assert 'word/document.xml' in zipfile.ZipFile('check.docx').namelist()
"""], input=json.dumps(_strategy()), text=True, capture_output=True, cwd=root,
        env={**os.environ, "PYTHONPATH": "", "STRATSCORER_DB_DIR": str(root / "data")})
    assert check.returncode == 0, check.stderr


def test_files_restore_warns_about_later_strategies(tmp_path):
    install_dir, user_data_dir, backup = create_backup(tmp_path)
    later = user_data_dir / "strategies" / "Later.py"
    later.write_text("# added after backup")
    for option in ("--dry-run", "--yes"):
        result = run_restore(install_dir, user_data_dir, backup, option, "--no-service-control")
        assert result.returncode == 0, result.stderr
        assert later.read_text() == "# added after backup"
        assert "Additional strategies and results can remain" in result.stderr
        assert "Files outside backup (strategies): 1" in result.stdout
    destination = tmp_path / "next"
    assert run_backup(install_dir, user_data_dir, destination).returncode == 0
    inventory = next(destination.glob("*/FILE-LIST.txt")).read_text().splitlines()
    assert str(later).lstrip("/") in inventory
    result = run_restore(install_dir, user_data_dir, backup, "--dry-run", "--database-only")
    assert result.returncode == 0
    assert "Files outside backup" not in result.stdout


def test_rejected_operation_preserves_existing_locks(tmp_path):
    """Neither command may clear a lock owned by an earlier invocation."""
    install, user, backup = create_backup(tmp_path)
    restore_lock = install / "backups" / ".stratscorer-restore.lock"
    backup_lock = backup.parent / ".stratscorer-backup.lock"
    restore_lock.mkdir(parents=True)
    backup_lock.mkdir()
    assert run_restore(install, user, backup, "--yes", "--no-service-control").returncode
    assert run_backup(install, user, backup.parent).returncode
    assert restore_lock.is_dir() and backup_lock.is_dir()


def test_exclusive_installation_lock_blocks_writes_but_allows_preview(tmp_path):
    """Use a real flock, even when backup destinations differ."""
    import fcntl

    install, user, backup = create_backup(tmp_path)
    fd = os.open(install, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert run_restore(install, user, backup, "--dry-run").returncode == 0
        for result in (run_restore(install, user, backup, "--yes", "--no-service-control"),
                       run_backup(install, user, tmp_path / "other")):
            assert result.returncode != 0
            assert "Another backup or restore is running" in result.stderr
    finally:
        os.close(fd)
