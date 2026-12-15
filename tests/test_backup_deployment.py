from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_backup_timer_is_installed_but_not_automatically_enabled():
    installer = (ROOT / "deployment" / "install.sh").read_text()
    assert "stratscorer-{backup,reconciler}.timer" in installer
    assert "systemctl enable stratscorer-backup.timer" not in installer
    assert "rsync" in installer
    assert "gnupg" in installer


def test_backup_service_uses_verified_command_and_environment():
    service = (
        ROOT / "deployment" / "systemd" / "stratscorer-backup.service"
    ).read_text()
    timer = (ROOT / "deployment" / "systemd" / "stratscorer-backup.timer").read_text()
    environment = (
        ROOT / "deployment" / "config" / "backup-environment"
    ).read_text()
    assert "ExecStart=/opt/ss26/deployment/backup.sh create" in service
    assert "EnvironmentFile=-/opt/ss26/deployment/config/backup-environment" in service
    assert "Persistent=true" in timer
    assert "STRATSCORER_BACKUP_RETENTION_DAYS=30" in environment


def test_deployment_scripts_do_not_reference_obsolete_database_name():
    scripts = ROOT / "deployment"
    offenders = []
    for path in scripts.glob("*.sh"):
        if "backtests.db" in path.read_text():
            offenders.append(path.name)
    assert offenders == []


def test_restore_contains_post_start_report_smoke_checks():
    restore = (ROOT / "deployment" / "restore.sh").read_text()
    assert 'report/$first_result_id' in restore
    assert 'api/result/$first_result_id' in restore


def test_restore_quiesces_scheduled_writers_before_snapshot():
    """Exercise the actual service control with a local systemctl stand-in."""
    import subprocess

    source = (ROOT / "deployment" / "restore.sh").read_text()
    functions = source[source.index("was_previously_active()"):source.index("rollback_current_state()")]
    stop = source[source.index('    local_service=""'):source.index('    pass "Production services are stopped"')]
    harness = """
        set -eu
        CONTROL_SERVICES=1
        SERVICES_PREVIOUSLY_ACTIVE=""
        log() { :; }
        fail() { exit 21; }
        systemctl() {
            if [[ $1 == is-active ]]; then
                [[ $3 != stratscorer-backup.* ]]
            elif [[ $1 == show ]]; then
                if [[ $5 == stratscorer-backup.service ]]; then
                    echo "${backup_state_mock:-inactive}"
                elif [[ $5 == stratscorer-backup.timer ]]; then
                    echo inactive
                elif [[ $5 == stratscorer-reconciler.service ]]; then
                    echo activating
                else
                    echo active
                fi
            else
                echo "$@"
            fi
        }
    """
    timers = "start_previous_timers" if "start_previous_timers()" in functions else ":"
    result = subprocess.run(
        ["bash", "-c", harness + functions + stop + "\nstart_previous_services\n" + timers],
        check=True, capture_output=True, text=True,
    )
    calls = result.stdout.splitlines()
    assert calls.index("stop stratscorer-reconciler.timer") < calls.index("stop stratscorer-reconciler.service")
    assert calls.index("stop stratscorer-reconciler.service") < calls.index("stop stratscorer-redis")
    assert calls.index("start stratscorer-redis") < calls.index("start stratscorer-reconciler.timer")
    assert "start stratscorer-reconciler.service" not in calls
    assert "start stratscorer-backup.timer" not in calls
    busy = subprocess.run(
        ["bash", "-c", harness + functions + "backup_state_mock=activating\n" + stop],
        capture_output=True, text=True,
    )
    assert busy.returncode == 21
    assert "stop stratscorer-web" not in busy.stdout


def test_restore_stops_restarted_writers_before_rollback():
    """A late web failure must never roll data back under active writers."""
    import subprocess

    source = (ROOT / "deployment" / "restore.sh").read_text()
    functions = source[source.index("was_previously_active()"):source.index("while (( $#")]
    harness = """
        set -eu
        RESTORE_MUTATED=1 RESTORE_SUCCEEDED=0 SERVICES_RESTARTED=1 CONTROL_SERVICES=1
        LOCK_DIR="" DECRYPTED_ROOT="" ROLLBACK_DIR="example"
        SERVICES_PREVIOUSLY_ACTIVE="stratscorer-web stratscorer-redis stratscorer-backup.timer"
        warn() { echo "$@" >&2; }
        systemctl() { [[ $1 == is-active ]] && return 0; echo "$@"; [[ "$*" != "$failure" ]]; }
        check_web_recovery() { echo "checked $1"; }
        rollback_current_state() { echo rollback; [[ $failure != rollback ]]; echo restored; }
        failure=$1
        exit 19
    """
    for failure in ("", "stop stratscorer-web", "rollback"):
        result = subprocess.run(["bash", "-c", functions + harness, "test", failure],
                                capture_output=True, text=True)
        assert result.returncode == 19
        calls = result.stdout.splitlines()
        if failure:
            assert "Recovery incomplete" in result.stderr
            assert not any(call.startswith("start ") for call in calls)
            assert ("rollback" in calls) == (failure == "rollback")
            assert "restored" not in calls
        else:
            assert calls == ["stop stratscorer-web", "stop stratscorer-redis", "rollback",
                             "restored", "start stratscorer-redis", "start stratscorer-web", "checked rollback",
                             "start stratscorer-backup.timer"]


def test_rollback_rechecks_web_and_policy_before_resuming_timers(tmp_path):
    """Exercise late failures with a private server and no host service control."""
    import os
    import sqlite3
    import subprocess
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(500 if self.path == broken else 200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok","version":"fixture"}')

        def do_POST(self):
            requests.append(self.path)
            self.send_response(403)
            self.end_headers()

    source = (ROOT / "deployment" / "restore.sh").read_text()
    functions = source[source.index("was_previously_active()"):source.index("while (( $#")]
    (tmp_path / "app.py").write_text('APP_VERSION = "fixture"\n')
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").symlink_to(sys.executable)
    (tmp_path / "clients").symlink_to(ROOT / "clients")
    config = tmp_path / "deployment/config"
    config.mkdir(parents=True)
    (config / "environment").write_text((ROOT / "deployment/config/environment").read_text())
    (tmp_path / "data/mcp").mkdir(parents=True)
    db = sqlite3.connect(tmp_path / "data/stratscorer.db")
    db.executescript("CREATE TABLE backtests(id INTEGER); INSERT INTO backtests VALUES(7);")
    db.close()
    policy = sqlite3.connect(tmp_path / "data/mcp/control.sqlite")
    policy.executescript("CREATE TABLE settings(key,value); INSERT INTO settings VALUES('enabled','false');")
    policy.close()
    harness = """
        set -eu
        RESTORE_MUTATED=1 RESTORE_SUCCEEDED=0 SERVICES_RESTARTED=1 CONTROL_SERVICES=1
        LOCK_DIR="" DECRYPTED_ROOT="" ROLLBACK_DIR="example"
        SERVICES_PREVIOUSLY_ACTIVE="stratscorer-web stratscorer-reconciler.timer"
        INSTALL_DIR=$1 SCRIPT_DIR=$2 PYTHON_BIN=$3 ORIGINAL_MCP_POLICY=$4 server_pid=$5
        warn() { echo "$@" >&2; }
        pass() { echo "$@"; }
        systemctl() {
            case $1 in
                is-active) return 0 ;;
                show) echo "$server_pid" ;;
                *) echo "$@" ;;
            esac
        }
        rollback_current_state() { echo rollback; }
        exit 19
    """
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        (config / "runtime.env").write_text(f"WEB_PORT={server.server_port}\n")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for broken, expected in (("", "false"), ("/report/7", "false"),
                                     ("/api/result/7", "false"), ("", "true")):
                requests.clear()
                result = subprocess.run(
                    ["bash", "-c", functions + harness, "test", tmp_path, ROOT / "deployment",
                     sys.executable, expected, str(os.getpid())], capture_output=True, text=True, timeout=15,
                )
                assert result.returncode == 19, result.stderr
                assert result.stdout.splitlines().count("rollback") == 1
                assert requests[:3] == ["/healthz", "/", "/report/7"]
                assert "start stratscorer-backup.timer" not in result.stdout
                if broken or expected == "true":
                    assert "Recovery incomplete" in result.stderr
                    assert "start stratscorer-reconciler.timer" not in result.stdout
                else:
                    assert requests[3:] == ["/api/result/7", "/mcp"]
                    assert "MCP disabled by operator policy" in result.stdout
                    assert "start stratscorer-reconciler.timer" in result.stdout
        finally:
            server.shutdown()
            thread.join()
