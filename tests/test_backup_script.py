import os
import json
import sqlite3
import subprocess
import time
import shutil
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "deployment" / "backup.sh"


def create_fixture(tmp_path):
    install_dir = tmp_path / "stratscorer"
    user_data_dir = tmp_path / "user_data"
    (install_dir / "data").mkdir(parents=True)
    (install_dir / "trade_data_jsons").mkdir()
    (install_dir / "strategy_and_config_files").mkdir()
    (user_data_dir / "strategies").mkdir(parents=True)
    (install_dir / "migrations").mkdir()
    (install_dir / "deployment").mkdir()
    (install_dir / "templates").mkdir()
    (install_dir / "static").mkdir()

    (install_dir / "trade_data_jsons" / "result.json").write_text(
        '{"strategy": {"Example": {}}}'
    )
    (install_dir / "strategy_and_config_files" / "result.py").write_text("pass\n")
    (install_dir / "strategy_and_config_files" / "result_config.json").write_text("{}")
    (user_data_dir / "strategies" / "Example.py").write_text("class Example: pass\n")
    (install_dir / "CONFIG.py").write_text("web_port = 5000\n")
    (install_dir / "scoring_config_v1.json").write_text("{}")
    (user_data_dir / "spot2026_config.json").write_text("{}")
    (user_data_dir / "futures2026_config.json").write_text("{}")
    for filename in (
        "app.py",
        "tasks.py",
        "main.py",
        "database.py",
        "scoring.py",
        "validation.py",
        "report_export.py",
        "requirements.txt",
    ):
        (install_dir / filename).write_text(f"# {filename}\n")
    (install_dir / "migrations" / "001.sql").write_text("SELECT 1;\n")
    (install_dir / "deployment" / "environment").write_text("TEST=1\n")
    (install_dir / "templates" / "report.html").write_text("<html></html>\n")
    (install_dir / "static" / "report.js").write_text("// report\n")

    db_path = install_dir / "data" / "stratscorer.db"
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE backtests (
            id INTEGER PRIMARY KEY,
            json_file_path TEXT,
            strategy_file_path TEXT,
            config_file_path TEXT
        );
        CREATE TABLE trades (
            id INTEGER PRIMARY KEY,
            backtest_id INTEGER REFERENCES backtests(id)
        );
        INSERT INTO backtests VALUES (
            1,
            '/opt/ss26/trade_data_jsons/result.json',
            '/opt/ss26/strategy_and_config_files/result.py',
            '/opt/ss26/strategy_and_config_files/result_config.json'
        );
        INSERT INTO trades VALUES (1, 1);
        INSERT INTO trades VALUES (2, 1);
        """
    )
    connection.commit()
    connection.close()
    return install_dir, user_data_dir


def run_backup(install_dir, user_data_dir, destination, *extra_args, env_overrides=None):
    environment = {**os.environ, "LC_ALL": "C"}
    environment.update(env_overrides or {})
    return subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "--install-dir",
            str(install_dir),
            "--user-data-dir",
            str(user_data_dir),
            "--destination",
            str(destination),
            *extra_args,
        ],
        text=True,
        capture_output=True,
        env=environment,
    )


def test_backup_creates_and_verifies_complete_snapshot(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"

    result = run_backup(install_dir, user_data_dir, destination)

    assert result.returncode == 0, result.stderr
    assert "BACKUP RESULT: PASS" in result.stdout
    backups = [path for path in destination.iterdir() if path.is_dir()]
    assert len(backups) == 1
    backup = backups[0]
    assert (backup / "stratscorer.db").is_file()
    assert (backup / "files.tar.gz").is_file()
    assert (backup / "COMPLETE").is_file()
    manifest = json.loads((backup / "MANIFEST.json").read_text())
    assert manifest["status"] == "PASS"
    assert manifest["artifact_reconciliation"]["references"] == 3
    assert manifest["artifact_reconciliation"]["missing"] == []
    assert "Database integrity: PASS" in (backup / "REPORT.txt").read_text()
    assert "Backtest rows: 1" in (backup / "REPORT.txt").read_text()
    assert "Trade rows: 2" in (backup / "REPORT.txt").read_text()
    checksum = subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS"],
        cwd=backup,
        text=True,
        capture_output=True,
    )
    assert checksum.returncode == 0

    verification = subprocess.run(
        ["bash", str(SCRIPT), "verify", str(backup)],
        text=True,
        capture_output=True,
    )
    assert verification.returncode == 0, verification.stderr
    assert "Backup verification completed" in verification.stdout


def test_list_and_status_report_completed_backup(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    assert run_backup(install_dir, user_data_dir, destination).returncode == 0

    listing = subprocess.run(
        ["bash", str(SCRIPT), "list", "--destination", str(destination)],
        text=True,
        capture_output=True,
    )
    status = subprocess.run(
        ["bash", str(SCRIPT), "status", "--destination", str(destination)],
        text=True,
        capture_output=True,
    )

    assert listing.returncode == 0
    assert "COMPLETE" in listing.stdout
    assert status.returncode == 0
    assert "Verification status: PASS" in status.stdout
    assert "Backtest rows: 1" in status.stdout

    latest = subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "verify",
            "latest",
            "--destination",
            str(destination),
        ],
        text=True,
        capture_output=True,
    )
    assert latest.returncode == 0, latest.stderr
    assert "Backup verification completed" in latest.stdout


def test_backup_fails_without_publishing_when_database_is_corrupt(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    (install_dir / "data" / "stratscorer.db").write_text("not a sqlite database")

    result = run_backup(install_dir, user_data_dir, destination)

    assert result.returncode != 0
    assert "BACKUP RESULT: FAIL" in result.stderr
    assert not any(path.is_dir() for path in destination.iterdir())


def test_backup_fails_when_database_artifact_is_missing(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    (install_dir / "trade_data_jsons" / "result.json").unlink()

    result = run_backup(install_dir, user_data_dir, destination)

    assert result.returncode != 0
    assert "Manifest status: FAIL" in result.stdout
    assert not any(path.is_dir() for path in destination.iterdir())


def test_prune_removes_only_old_completed_backups(tmp_path):
    destination = tmp_path / "backups"
    old_complete = destination / "stratscorer-20200101-000000"
    old_incomplete = destination / "stratscorer-20200101-000001"
    recent_complete = destination / "stratscorer-20990101-000000"
    for path in (old_complete, old_incomplete, recent_complete):
        path.mkdir(parents=True)
    (old_complete / "COMPLETE").write_text("complete\n")
    (recent_complete / "COMPLETE").write_text("complete\n")
    old_timestamp = time.time() - 40 * 24 * 60 * 60
    os.utime(old_complete, (old_timestamp, old_timestamp))
    os.utime(old_incomplete, (old_timestamp, old_timestamp))

    result = subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "prune",
            "--destination",
            str(destination),
            "--retention-days",
            "30",
            "--yes",
        ],
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stderr
    assert not old_complete.exists()
    assert old_incomplete.exists()
    assert recent_complete.exists()


def test_replication_refuses_same_filesystem(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    replica = tmp_path / "replica"

    result = run_backup(
        install_dir,
        user_data_dir,
        destination,
        "--replicate-to",
        str(replica),
    )

    assert result.returncode != 0
    assert "same filesystem" in result.stderr
    assert "primary backup exists" in result.stderr
    assert any(path.is_dir() and (path / "COMPLETE").exists() for path in destination.iterdir())


def test_gpg_encrypted_bundle_can_be_verified_by_restore_dry_run(tmp_path):
    if shutil.which("gpg") is None:
        return
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    gpg_home = tmp_path / "gnupg"
    gpg_home.mkdir(mode=0o700)
    environment = {**os.environ, "GNUPGHOME": str(gpg_home), "LC_ALL": "C"}
    identity = "StratScorer Backup Test <backup-test@example.invalid>"
    generated = subprocess.run(
        [
            "gpg",
            "--batch",
            "--pinentry-mode",
            "loopback",
            "--passphrase",
            "",
            "--quick-generate-key",
            identity,
            "rsa2048",
            "encr",
            "1d",
        ],
        text=True,
        capture_output=True,
        env=environment,
    )
    assert generated.returncode == 0, generated.stderr

    backup = run_backup(
        install_dir,
        user_data_dir,
        destination,
        "--encrypt-recipient",
        identity,
        env_overrides={"GNUPGHOME": str(gpg_home)},
    )
    assert backup.returncode == 0, backup.stderr
    encrypted = next(destination.glob("*.tar.gz.gpg"))
    restored = subprocess.run(
        [
            "bash",
            str(Path(__file__).parents[1] / "deployment" / "restore.sh"),
            str(encrypted),
            "--install-dir",
            str(install_dir),
            "--user-data-dir",
            str(user_data_dir),
            "--dry-run",
        ],
        text=True,
        capture_output=True,
        env=environment,
    )
    assert restored.returncode == 0, restored.stderr
    assert "RESTORE DRY RUN: PASS" in restored.stdout, restored.stderr + restored.stdout


def test_failed_backup_records_status_and_invokes_alert_hook(tmp_path):
    install_dir, user_data_dir = create_fixture(tmp_path)
    destination = tmp_path / "backups"
    alert_marker = tmp_path / "alert-invoked"
    (install_dir / "data" / "stratscorer.db").write_text("not a database")

    result = run_backup(
        install_dir,
        user_data_dir,
        destination,
        env_overrides={
            "STRATSCORER_BACKUP_ALERT_COMMAND": f"touch '{alert_marker}'"
        },
    )

    assert result.returncode != 0
    assert alert_marker.exists()
    assert "result=FAIL" in (destination / "LAST-STATUS").read_text()


def test_mcp_snapshot_restore(tmp_path, monkeypatch):
    """Recover an online policy snapshot without replaying pending actions."""
    import mcp_control as control

    root, user = create_fixture(tmp_path)
    (root / "requirements-mcp.txt").write_text("mcp\n")
    (root / "mcp_web.py").touch()
    monkeypatch.setenv("STRATSCORER_DB_DIR", str(root / "data"))
    for enabled in (False, True):
        dest = tmp_path / str(enabled)
        with control.store() as db:
            control.configure(db, enabled=enabled, source=True, writes=True)
            db.execute("INSERT OR REPLACE INTO proposals(id,state) VALUES ('old','pending')")
            db.execute("INSERT OR REPLACE INTO clients VALUES ('saved','[]')")
        result = run_backup(root, user, dest)
        assert result.returncode == 0, result.stderr
        backup = next(dest.glob("stratscorer-*"))
        shutil.rmtree(root / "data/mcp")
        result = subprocess.run(["bash", str(SCRIPT.with_name("restore.sh")), str(backup),
                                 "--install-dir", str(root), "--user-data-dir", str(user),
                                 "--yes", "--no-service-control"], text=True, capture_output=True,
                                env={**os.environ, "STRATSCORER_SERVICE_USER": "fixture-no-user"})
        assert result.returncode == 0, result.stderr
        with control.store() as db:
            assert control.settings(db) == dict(enabled=False, writes=False, source=False)
            assert db.execute("SELECT state FROM proposals").fetchone()[0] == "rejected"
            assert db.execute("SELECT id FROM clients").fetchone()[0] == "saved"
            control.configure(db, enabled=enabled)
            assert control.settings(db)["enabled"] == enabled
        time.sleep(1)
    (root / "data/mcp/control.sqlite").write_bytes(b"bad")
    assert run_backup(root, user, tmp_path / "corrupt").returncode != 0
