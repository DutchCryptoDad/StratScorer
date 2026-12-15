"""Regression gates for the direct trusted-LAN web deployment."""

from pathlib import Path
import getpass
import os
import pty
import shlex
import subprocess
import sys

import pytest


ROOT = Path(__file__).parents[1]


def read(relative_path):
    return (ROOT / relative_path).read_text(encoding="utf-8")


def test_production_service_runs_app_directly_with_controlled_shutdown():
    unit = read("deployment/systemd/stratscorer-web.service")
    assert "/python /opt/ss26/app.py" in unit
    assert "gunicorn" not in unit.lower()
    assert "nginx.service" not in unit
    assert "TimeoutStopSec=30s" in unit
    assert "KillSignal=SIGTERM" in unit
    assert "KillMode=mixed" in unit


def test_local_default_keeps_existing_http_port():
    environment = read("deployment/config/environment")
    assert "WEB_HOST=127.0.0.1" in environment
    assert "WEB_PORT=5000" in environment
    assert "FLASK_DEBUG=0" in environment
    assert "web_host = \"127.0.0.1\"" in read("CONFIG.py")


def test_installed_mcp_is_enabled_by_default():
    """Keep MCP on the shared web service for fresh installations."""
    environment = read("deployment/config/environment").splitlines()
    assert [line for line in environment if line.startswith("MCP_WEB=")] == ["MCP_WEB=1"]
    assert "EnvironmentFile=/opt/ss26/deployment/config/environment" in read(
        "deployment/systemd/stratscorer-web.service")
    for script in ("install", "update"):
        text = read(f"deployment/{script}.sh")
        assert "deployment/prepare-mcp.sh" in text
        assert "deployment/check-mcp.sh" in text


def test_debugger_and_reloader_are_forced_off():
    application = read("app.py")
    assert "debug=True" not in application
    assert "app.run(" not in application
    assert "run_web(app, host, port, maintenance)" in application
    assert "DEBUG=False" in application
    assert "PROPAGATE_EXCEPTIONS=False" in application
    assert "os.getenv('WEB_HOST', CONFIG.web_host)" in application


def test_wsgi_dependency_and_direct_http_only():
    requirements = read("requirements.txt").lower()
    installer = read("deployment/install.sh").lower()
    updater = read("deployment/update.sh").lower()
    assert "waitress==" in requirements
    assert "from waitress import serve" in installer and "from waitress import serve" in updater
    assert "gunicorn" not in requirements
    assert "nginx" not in installer
    assert "openssl" not in installer
    assert "configure-web-proxy" not in updater
    assert not (ROOT / "deployment/nginx").exists()
    assert not (ROOT / "deployment/config/gunicorn.conf.py").exists()
    assert not (ROOT / "wsgi.py").exists()


def test_health_and_update_gate_direct_http_runtime():
    health = read("deployment/health-check.sh")
    updater = read("deployment/update.sh")
    for entry in (health, updater):
        assert 'source "$INSTALL_DIR/deployment/http-readiness.sh"' in entry
        script = entry + read("deployment/http-readiness.sh")
        assert "http://127.0.0.1:$WEB_PORT/healthz" in script
        assert "RUNTIME_OK" in script
        assert "https://127.0.0.1" not in script
    assert "Werkzeug Debugger" in health
    assert "Refusing to update without a verified recovery point" in updater


def test_installer_provisions_the_checkout_without_external_backtest_paths():
    installer = read("deployment/install.sh")
    web = read("deployment/systemd/stratscorer-web.service")
    worker = read("deployment/systemd/stratscorer-worker.service")

    assert "ufw allow" not in installer
    assert "ufw allow 443/tcp" not in installer
    assert "Copying application" not in installer
    assert "sed -i" not in installer
    assert "verify_freqtrade" not in installer
    assert installer.index('deployment/check-permissions.sh"\n') < installer.index(
        "    install_services\n"
    )
    assert "/opt/ss26/backups" not in web
    for unit in (web, worker):
        assert "WorkingDirectory=/opt/ss26" in unit
        assert "/opt/ss26/data/stratscorer.db --check" in unit
        assert " -/opt/user_data" in unit


def test_install_and_health_require_a_live_redis_response():
    """Use a Redis protocol response as the install and health gate."""
    installer = read("deployment/install.sh")
    health = read("deployment/health-check.sh")
    for script in (installer, health):
        assert 'redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" -n "$REDIS_DB" PING' in script
        assert "== PONG" in script
    assert "Redis persistence verified" not in installer
    assert 'if [ "$REDIS_OK" == "1" ] &&' in health
    assert "Core StratScorer services and database are healthy" in health


@pytest.mark.parametrize(("answer", "expected_status"), [
    (None, 0), ("y", 0), ("", 1),
])
def test_installer_offers_to_pause_for_missing_backtest_paths(tmp_path, answer, expected_status):
    """Exercise the real preflight with missing paths and terminal input."""
    command = [
        "bash", "-c",
        'source "$1"; FREQTRADE_DIR="$2/freqtrade"; USER_DATA_DIR="$2/user_data"; '
        'check_backtest_prerequisites',
        "bash", str(ROOT / "deployment/install.sh"), str(tmp_path),
    ]
    if answer is None:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=5)
        status, stdout, stderr = result.returncode, result.stdout, result.stderr
        assert "Continuing non-interactively" in stdout
    else:
        master, terminal = pty.openpty()
        try:
            with subprocess.Popen(command, stdin=terminal, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as process:
                os.write(master, (answer + "\n").encode())
                stdout, stderr = process.communicate(timeout=5)
                status = process.returncode
        finally:
            os.close(terminal)
            os.close(master)
        assert "[y/N]" in stderr
    assert status == expected_status
    assert "Freqtrade checkout is missing" in stdout
    assert "Freqtrade user data is missing" in stdout
    assert "git clone --branch stable --depth 1" in stdout
    assert "create-userdir --userdir" in stdout
    assert ("Installation paused" in stdout) == (expected_status == 1)


def test_permission_check_warns_about_external_paths_and_blocks_missing_runtime(tmp_path):
    """Check an isolated checkout as the test account."""
    checker = tmp_path / "deployment/check-permissions.sh"
    checker.parent.mkdir(parents=True)
    checker.write_text(read("deployment/check-permissions.sh").replace(
        "service_user=stratscorer", f"service_user={shlex.quote(getpass.getuser())}"
    ))
    python = tmp_path / ".venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    for directory in ("data/matplotlib", "logs", "redis", "trade_data_jsons",
                      "strategy_and_config_files", "deployment/config"):
        (tmp_path / directory).mkdir(parents=True)
    for filename in ("app.py", "deployment/config/environment", "deployment/config/redis.conf"):
        (tmp_path / filename).touch()
    (tmp_path / "CONFIG.py").write_text(
        f"ft_dir = {str(tmp_path / 'freqtrade')!r}\n"
        f"user_data_dir = {str(tmp_path / 'user_data')!r}\n"
    )

    cmd = ["bash", str(checker)]
    warning = subprocess.run(cmd, capture_output=True, text=True)
    assert warning.returncode == 0
    assert "Freqtrade directory is missing or inaccessible" in warning.stdout
    assert "--prepare-user-data" in warning.stdout

    (tmp_path / "logs").rmdir()
    failure = subprocess.run(cmd, capture_output=True, text=True)
    assert failure.returncode == 1
    assert str(tmp_path / "logs") in failure.stderr
    assert "namei -l" in failure.stderr


def test_updater_fast_forwards_production_checkout_after_verified_backup():
    updater = read("deployment/update.sh")

    assert 'git_checkout fetch origin main' in updater
    assert updater.index('bash "$BACKUP_SCRIPT"') < updater.index('git_checkout merge --ff-only')
    assert '--source-dir' not in updater
    assert 'rsync' not in updater
    assert not (ROOT / "sync-to-production.sh").exists()


def test_install_and_update_wait_for_http_startup(tmp_path):
    """Retry a refused connection and a stale version before accepting readiness."""
    for name in ("install", "update"):
        script = read(f"deployment/{name}.sh")
        assert 'source "$INSTALL_DIR/deployment/http-readiness.sh" || exit 1' in script
        assert script.index("wait_for_http_health") < script.index("bash deployment/check-mcp.sh")
    (tmp_path / "deployment/config").mkdir(parents=True)
    (tmp_path / "deployment/config/environment").write_text(read("deployment/config/environment"))
    helper = read("deployment/http-readiness.sh")
    assert "local deadline=$((SECONDS + 60))" in helper
    assert "while (( SECONDS < deadline ))" in helper
    assert "curl --fail --silent --show-error --max-time 2" in helper
    (tmp_path / "app.py").write_text('APP_VERSION = "test"\n')
    binaries = tmp_path / ".venv/bin"
    binaries.mkdir(parents=True)
    (binaries / "python").symlink_to(sys.executable)
    subprocess.run(["bash", "-ec", r"""
        INSTALL_DIR=$1
        source "$2"
        sleep() { :; }
        systemctl() { if [[ $1 == show ]]; then echo 123; fi; }
        ss() { echo 'LISTEN 0 128 127.0.0.1:5000 0.0.0.0:* users:(("python",pid=123,fd=5))'; }
        curl() {
            echo attempt >> calls
            case $(wc -l < calls) in
                1) return 7 ;;
                2) echo '{"status":"ok","version":"old"}' ;;
                3) echo '{"status":"ok","version":"test"}' ;;
                *) exit 1 ;;
            esac
        }
        wait_for_http_health
        test "$(wc -l < calls)" -eq 3
        sleep() { SECONDS=$((SECONDS + 61)); }
        if wait_for_http_health; then exit 1; fi
    """, "test", str(tmp_path), str(ROOT / "deployment/http-readiness.sh")],
                   cwd=tmp_path, check=True, timeout=10)


def test_safe_error_handler_does_not_expose_exception(client):
    import app as app_module

    app_module.app.config.update(DEBUG=False, PROPAGATE_EXCEPTIONS=False)
    with app_module.app.test_request_context("/api/failure"):
        response, status = app_module.internal_server_error(
            RuntimeError("sensitive failure detail")
        )
    assert status == 500
    assert response.get_json() == {"error": "Internal server error"}
    assert b"sensitive failure detail" not in response.get_data()


def test_health_endpoint_is_minimal(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "version": "v20261215j"}
    assert response.headers["Cache-Control"] == "no-store"


def test_admin_config_edits_are_saved_outside_versioned_defaults(client, monkeypatch, tmp_path):
    """Store a validated override without editing the Git checkout."""
    import CONFIG
    import json

    override = tmp_path / "backtest-settings.json"
    monkeypatch.setattr(CONFIG, "settings_file", override)
    original = read("CONFIG.py")
    defaults = client.get("/api/config/file").get_json()
    assert set(defaults) == {"data_download_timerange", "bt_tr", "bt_tf", "use_timeframe_detail", "timeframe_detail"}
    values = dict(defaults, bt_tr="20230101-20250101", data_download_timerange="20221201-20250101")
    assert client.post("/api/config/file", json=values).status_code == 200
    assert client.get("/api/config/file").get_json() == values
    assert b"20230101-20250101" in client.get("/run").data
    legacy = {key: value for key, value in values.items() if key != "data_download_timerange"}
    assert client.post("/api/config/file", json=legacy).status_code == 200
    assert client.get("/api/config/file").json == values
    saved = override.read_bytes()
    for change in ({"data_download_timerange": "20240101-20230101"}, {"content": "pass"}, {"bt_tf": ["1x"]}, {"bt_tr": "20230230-"},
                   {"bt_tf": "1h"}, {"ft_dir": "/"}, {"use_timeframe_detail": "false"}):
        assert client.post("/api/config/file", json={**values, **change}).status_code == 400
        assert override.read_bytes() == saved
    override.write_text(json.dumps(legacy))
    assert client.get("/api/config/file").json == dict(legacy, data_download_timerange=CONFIG.data_download_timerange)
    assert read("CONFIG.py") == original
    assert client.post("/api/system-params", json={}).status_code == 405


@pytest.mark.parametrize("fail_at", ["venv", "pip", "waitress", "sdk", "none"])
@pytest.mark.parametrize("old_sdk", [True, False])
def test_update_rebuild_has_reversible_paths(tmp_path, fail_at, old_sdk):
    """Simulate each Python failure without calling pip or managing host services."""
    updater = read("deployment/update.sh")
    section = updater.split("# Step 4: Update Python dependencies", 1)[1]
    command = section.split('log_success "Dependencies updated"', 1)[0]
    for name in ([".venv", ".venv-mcp"] if old_sdk else [".venv"]):
        env = tmp_path / name
        (env / "bin").mkdir(parents=True)
        (env / "pyvenv.cfg").write_text("old")
    python = tmp_path / ".venv/bin/python"
    python.write_text('#!/bin/sh\necho "$PWD/base"\n')
    python.chmod(0o700)
    base = tmp_path / "base"
    base.write_text("""#!/bin/sh
set -e
mkdir -p .venv/bin
test "$FAIL_AT" != venv
echo current > .venv/pyvenv.cfg
cat > .venv/bin/python <<'SH'
#!/bin/sh
if [ "$1" = -m ]; then [ "$FAIL_AT" != pip ]; else [ "$FAIL_AT" != waitress ]; fi
SH
chmod +x .venv/bin/python
""")
    base.chmod(0o700)
    (tmp_path / "deployment").mkdir()
    (tmp_path / "deployment/install-requirements.sh").write_text(
        read("deployment/install-requirements.sh"))
    (tmp_path / "deployment/prepare-mcp.sh").write_text(
        'mkdir .venv-mcp\necho current > .venv-mcp/pyvenv.cfg\ntest "$FAIL_AT" != sdk\n')
    stub = 'log_info() { :; }; log_error() { :; }; INSTALL_DIR=$1; export FAIL_AT=$2; export PATH=/usr/bin:/bin; '
    result = subprocess.run(["bash", "-c", stub + command, "bash", str(tmp_path), fail_at], timeout=10)
    success = fail_at == "none"
    assert result.returncode == (0 if success else 1)
    previous, = tmp_path.glob(".venv.previous.*")
    retained = previous if success else tmp_path
    assert (retained / ".venv/pyvenv.cfg").read_text() == "old"
    assert (retained / ".venv-mcp").is_dir() == old_sdk
    if old_sdk:
        assert (retained / ".venv-mcp/pyvenv.cfg").read_text() == "old"
    if success:
        for name in (".venv", ".venv-mcp"):
            assert (tmp_path / name / "pyvenv.cfg").read_text().strip() == "current"


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_web_preflight_refuses_existing_forward_before_install(host):
    """Use an ephemeral port to model an SSH tunnel without touching real services."""
    import socket

    installer = read("deployment/install.sh")
    assert installer.index("    web_preflight") < installer.index("    install_dependencies\n")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen()
        script = read("deployment/runtime.sh")
        command = ["bash", "-ec", script + '\nWEB_HOST=$1 WEB_PORT=$2 REDIS_PORT=16379 web_preflight',
                   "test", host, str(port)]
        busy = subprocess.run(command, capture_output=True, text=True, timeout=5)
        assert busy.returncode and "SSH tunnel" in busy.stderr
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()
    subprocess.run(command, check=True, timeout=5)


@pytest.mark.parametrize("mode", ["inactive", "wrong-pid", "old-version", "valid"])
def test_mcp_probe_requires_local_web_identity(tmp_path, mode):
    """No MCP calls against an SSH tunnel or stale installation."""
    import shutil

    deployment = tmp_path / "deployment"
    (deployment / "config").mkdir(parents=True)
    (deployment / "config/environment").write_text(read("deployment/config/environment"))
    shutil.copy(ROOT / "deployment/runtime.sh", deployment)
    shutil.copy(ROOT / "deployment/http-readiness.sh", deployment)
    (tmp_path / "app.py").write_text('APP_VERSION = "current"\n')
    binaries = tmp_path / ".venv/bin"
    binaries.mkdir(parents=True)
    (binaries / "python").symlink_to(sys.executable)
    client = tmp_path / "clients/lan/check_mcp.py"
    client.parent.mkdir(parents=True)
    client.write_text("from pathlib import Path\nPath('queried').touch()\n")
    result = subprocess.run(["bash", "-c", r"""
        systemctl() {
            if [[ "$1" == show ]]; then echo 123; else [[ $mode != inactive ]]; fi
        }
        ss() {
            local pid=123
            if [[ $mode == wrong-pid ]]; then pid=1123; fi
            echo "LISTEN 0 128 0.0.0.0:5000 0.0.0.0:* users:((python,pid=$pid,fd=3))"
        }
        curl() {
            touch contacted
            if [[ $mode == old-version ]]; then
                echo '{"status":"ok","version":"stale"}'
            else
                echo '{"status":"ok","version":"current"}'
            fi
        }
        export -f systemctl ss curl
        bash "$1" "$2"
    """, "test", str(ROOT / "deployment/check-mcp.sh"), str(tmp_path)],
                            env={**os.environ, "mode": mode}, capture_output=True,
                            text=True, timeout=5)
    assert (result.returncode == 0) == (mode == "valid"), result.stderr
    assert (tmp_path / "contacted").exists() == (mode in {"valid", "old-version"})
    assert (tmp_path / "queried").exists() == (mode == "valid")


def test_interactive_port_conflict(tmp_path):
    """Retry invalid, Redis and occupied ports without contacting the current owner."""
    import socket

    script = tmp_path / "select"
    script.write_text(read("deployment/runtime.sh") + """
set -eu
WEB_HOST=127.0.0.1
WEB_PORT=$1
REDIS_PORT=16379
web_preflight || choose_alternate_port "$?" || exit 1
echo "selected=$WEB_PORT"
""")
    with socket.socket() as listener, socket.socket() as spare:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        busy = listener.getsockname()[1]
        spare.bind(("127.0.0.1", 0))
        available = spare.getsockname()[1]
        spare.close()
        command = ["script", "-qec", f"bash {shlex.quote(str(script))} {busy}", "/dev/null"]
        cancelled = subprocess.run(command, input="\n", text=True, capture_output=True, timeout=10)
        assert cancelled.returncode and "selected=" not in cancelled.stdout
        result = subprocess.run(command, input=f"abc\n80\n65536\n16379\n{busy}\n{available}\n",
                                text=True, capture_output=True, timeout=15, check=True)
        assert result.stdout.count("Enter a TCP port") == 3
        assert "Web and Redis must use different ports" in result.stdout
        assert f"selected={available}" in result.stdout
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()


@pytest.mark.parametrize("port", ["0", "999", "65536", "5001x", "05001", ""])
def test_invalid_runtime_port(tmp_path, port):
    """Reject invalid persistent overrides before calling any HTTP tool."""
    folder = tmp_path / "deployment/config"
    folder.mkdir(parents=True)
    (folder / "environment").write_text(read("deployment/config/environment"))
    (folder / "runtime.env").write_text(f"WEB_PORT={port}\n")
    result = subprocess.run(["bash", "-ec", 'INSTALL_DIR=$1; source "$2"; load_runtime',
                             "test", str(tmp_path), str(ROOT / "deployment/runtime.sh")],
                            capture_output=True, timeout=5)
    assert result.returncode and b"Invalid local service settings" in result.stderr


def test_mcp_preparation_checks_both_environments_without_home_cache(tmp_path):
    """Check both environments as the service user and propagate pip failures."""
    for name in (".venv", ".venv-mcp"):
        python = tmp_path / name / "bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to("/usr/bin/true")
    runuser = tmp_path / "runuser"
    runuser.write_text(
        '#!/bin/sh\n'
        'echo "$@"\n'
        'if [ "$4" = "$FAIL_PYTHON" ]; then exit 7; fi\n'
    )
    runuser.chmod(0o755)
    (tmp_path / "uv").symlink_to("/usr/bin/true")
    cmd = ["bash", ROOT / "deployment/prepare-mcp.sh", tmp_path]
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", FAIL_PYTHON="")
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    assert [line for line in result.stdout.splitlines() if line.startswith("-u ")][:2] == [
        f"-u stratscorer -- {tmp_path}/{name}/bin/python -m pip --no-cache-dir check"
        for name in (".venv", ".venv-mcp")
    ]
    env["FAIL_PYTHON"] = str(tmp_path / ".venv-mcp/bin/python")
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 7


@pytest.mark.parametrize("with_uv", [True, False])
@pytest.mark.parametrize("status", [0, 7])
def test_dependency_installer_choice(tmp_path, with_uv, status):
    """Select by PATH, keep hash checks and never retry a failure with another tool."""
    python = tmp_path / "python"
    tool = tmp_path / "uv"
    for executable in ([python, tool] if with_uv else [python]):
        executable.write_text('#!/bin/sh\necho "$0 $*" >> "$LOG"\nexit "$STATUS"\n')
        executable.chmod(0o755)
    requirements = tmp_path / "requirements.txt"
    log = tmp_path / "calls"
    result = subprocess.run(
        ["/bin/bash", ROOT / "deployment/install-requirements.sh", python, requirements],
        env={"PATH": str(tmp_path), "LOG": str(log), "STATUS": str(status)},
        capture_output=True, text=True)
    assert result.returncode == status
    call, = log.read_text().splitlines()
    assert call.endswith(f"--require-hashes --only-binary=:all: -r {requirements}")
    if with_uv:
        assert call.startswith(f"{tool} pip install ")
        assert f"--no-cache --link-mode copy --python {python}" in call
    else:
        assert call.startswith(f"{python} -m pip install ")
