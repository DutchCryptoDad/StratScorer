"""Exercise the actual threaded HTTP service and its isolated SDK subprocess."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

import pytest
import requests


ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.getenv("MCP_PYTHON", ROOT / ".venv-mcp/bin/python"))
# Only this isolated process adds a streaming fixture and short idle timeout.
PROGRAM = """
import os
from pathlib import Path
import time

from flask import Response
from app import app, maintenance
import database
import web_runtime

database.require_schema_current()
@app.get("/stream")
def stream():
    def lines():
        yield b"first\\n"
        for _ in range(500):
            if (Path(os.environ["STRATSCORER_DB_DIR"]) / "continue").exists():
                yield b"last\\n"
                return
            time.sleep(.02)
    return Response(lines())

serve = web_runtime.serve
def fast_timeouts(application, **kwargs):
    kwargs.update(channel_timeout=1, cleanup_interval=1)
    serve(application, **kwargs)

web_runtime.serve = fast_timeouts
web_runtime.run_web(app, "127.0.0.1", int(os.environ["WEB_PORT"]), maintenance)
"""


def _until(check, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except requests.ConnectionError:
            pass
        time.sleep(0.1)
    pytest.fail("HTTP service did not reach expected state")


def _sdk_children(process):
    pids = []
    for task in Path(f"/proc/{process.pid}/task").glob("*/children"):
        try:
            for child in task.read_text().split():
                if b"stratscorer_mcp.py" in Path(f"/proc/{child}/cmdline").read_bytes():
                    pids.append(int(child))
        except FileNotFoundError:
            continue
    return pids


@pytest.mark.skipif(not SDK.is_file(), reason="Install SDK dependencies to exercise the shared listener")
def test_wsgi_shared_port_stream_recovery_and_shutdown(test_db, tmp_path):
    """Check mixed traffic, idle timeout, one SDK, crash recovery and clean SIGTERM."""
    db = tmp_path / "db"
    (db / "CONFIG.local.py").write_text(
        f"spot_cfg = futures_cfg = strategies_dir = trade_data_jsons_dir = {str(tmp_path / 'fixture')!r}\n")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, STRATSCORER_DB_DIR=str(db), MCP_WEB="1", MCP_PYTHON=str(SDK),
               WEB_PORT=str(port), REDIS_HOST="127.0.0.1", REDIS_PORT="1",
               MPLCONFIGDIR=str(tmp_path / "mpl"))
    env.pop("MCP_READ_API_PORT", None)
    process = subprocess.Popen([sys.executable, "-c", PROGRAM], cwd=ROOT, env=env)

    def call(path):
        with requests.Session() as session:
            session.trust_env = False
            if path != "/mcp":
                return session.get(base + path, timeout=10)
            return session.post(base + path, timeout=25, headers={"Accept": "application/json, text/event-stream"},
                                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "search_results", "arguments": {"limit": 1}}})

    try:
        _until(lambda: call("/healthz").ok)
        _until(lambda: call("/mcp").ok)
        with requests.Session() as session:
            session.trust_env = False
            with session.get(base + "/stream", stream=True, timeout=15) as response:
                stream = response.iter_lines(chunk_size=1)
                assert next(stream) == b"first"
                with ThreadPoolExecutor(max_workers=8) as pool:
                    mixed = ["/", "/api/league", "/mcp", "/healthz"] * 2
                    for path, reply in zip(mixed, pool.map(call, mixed)):
                        assert reply.status_code == 200
                        if path == "/mcp":
                            assert reply.json()["result"]["structuredContent"]["total"] == 3
                (db / "continue").touch()
                assert list(stream) == [b"last"]
            assert session.post(base + "/mcp", headers={"Host": "invalid.local"}, timeout=5).status_code == 421
            assert session.get(base + "/admin", headers={"Host": "invalid.local",
                               "X-Forwarded-Host": "localhost"}, timeout=5).status_code == 403
        with socket.create_connection(("127.0.0.1", port), timeout=10) as idle:
            idle.sendall(b"GET /healthz HTTP/1.1\r\n")
            assert idle.recv(1) == b""
        previous, = _sdk_children(process)
        os.kill(previous, signal.SIGKILL)
        _until(lambda: call("/mcp").status_code == 503, timeout=5)
        assert call("/healthz").ok
        _until(lambda: call("/mcp").ok)
        current, = _sdk_children(process)
        assert current != previous
        subprocess.run([sys.executable, "clients/lan/check_mcp.py", "--url", base + "/mcp"],
                       cwd=ROOT, env=env, timeout=45, check=True)
    finally:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
    assert process.returncode == 0
    assert not Path(f"/proc/{current}").exists()
    with socket.socket() as check:
        assert check.connect_ex(("127.0.0.1", port)) != 0
