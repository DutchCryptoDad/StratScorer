"""Publish the read-only SDK on the Flask web port via a private Unix socket."""

from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Thread
import time

from flask import abort, request, Response

import mcp_control as control


def _local_host(authority, port):
    """Accept literal interface addresses without trusting forwarded headers or DNS."""
    hostname, _, service = authority.rpartition(":")
    if service != str(port):
        return False
    if hostname in ("localhost", "127.0.0.1"):
        return True
    try:
        address = IPv4Address(hostname)
        if address.is_unspecified or address.is_multicast or address.is_reserved:
            return False
        # Wildcard binds have no single LAN IP in the WSGI environment.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((str(address), 0))
        return True
    except (ValueError, OSError):
        return False


class LocalConnection(HTTPConnection):
    """Connect only to the SDK child owned by this web process."""

    def __init__(self, path, port):
        super().__init__("127.0.0.1", port, timeout=65)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def install_route(app, path, port, ready=None):
    """Forward bounded stateless MCP requests without client-supplied credentials."""
    if os.getenv("MCP_ONLY_LAN") == "1":
        @app.before_request
        def private_development_ui():
            """Keep the rest of the development server local."""
            if request.remote_addr != "127.0.0.1" and request.path not in ("/mcp", "/healthz"):
                abort(403)

    # The SDK reads this same server over loopback. Never occupy every
    # worker with a request waiting on its own downstream HTTP calls.
    slots = BoundedSemaphore(6)

    @app.route("/mcp", methods=["POST", "GET", "DELETE"])
    def web_mcp():
        if not _local_host(request.host, port):
            abort(421)
        if request.headers.get("Origin") not in (None, "http://" + request.host):
            abort(403)
        if request.method != "POST":
            return Response(status=405, headers={"Allow": "POST"})
        request.max_content_length = 512 * 1024
        if request.content_length is None:
            abort(411)
        body = request.get_data()
        headers = {key: request.headers[key] for key in
                   ("Accept", "Content-Type", "MCP-Protocol-Version") if key in request.headers}
        headers["X-MCP-Peer"] = request.remote_addr or "unknown"
        if not slots.acquire(blocking=False):
            return Response(status=503, headers={"Retry-After": "1", "Cache-Control": "no-store"})
        try:
            # Cold SDK imports can be slow on small hosts. Only arriving MCP
            # requests wait for first startup. Web liveness remains independent.
            if ready is not None and not ready.wait(timeout=15):
                abort(503)
            return forward(body, headers)
        finally:
            slots.release()

    def forward(body, headers):
        conn = LocalConnection(path, port)
        try:
            conn.request("POST", "/mcp", body, headers)
            reply = conn.getresponse()
            payload = reply.read()
            if payload and reply.status == 200:
                try:
                    data = json.loads(payload)
                    rejected = "error" in data or data.get("result", {}).get("isError")
                except (ValueError, AttributeError, TypeError):
                    rejected = True
            else:
                rejected = reply.status >= 400
            if rejected:
                with control.store() as db:
                    control.record(db, headers["X-MCP-Peer"], "protocol", "-", "rejected")
            return Response(payload, status=reply.status,
                            content_type=reply.getheader("Content-Type", "application/json"),
                            headers={"Cache-Control": "no-store"})
        except (OSError, HTTPException):
            abort(503)
        finally:
            conn.close()


@contextmanager
def shared_endpoint(app, port):
    """Start and stop the isolated SDK with the web service."""
    if os.getenv("MCP_WEB") != "1":
        yield
        return
    root = Path(__file__).resolve().parent
    os.environ.setdefault("STRATSCORER_DB_DIR", str(root / "data"))
    with TemporaryDirectory(prefix="ss-mcp-") as directory:
        path = str(Path(directory) / "sdk.sock")
        env = {key: os.environ[key] for key in
               ("PATH", "STRATSCORER_DB_DIR", "MCP_READ_API_PORT") if key in os.environ}
        env.update(MCP_TRANSPORT="lan-readonly", STRATSCORER_API_PORT=str(port),
                   MCP_WEB_SOCKET=path, MCP_PARENT_PID=str(os.getpid()), PYTHONDONTWRITEBYTECODE="1")
        python = os.getenv("MCP_PYTHON", str(root / ".venv-mcp/bin/python"))
        if env.pop("MCP_READ_API_PORT", None) is not None:
            app.logger.warning("Ignoring development upstream for the shared web endpoint")
        stop, ready = Event(), Event()
        install_route(app, path, port, ready)

        def supervise():
            delay = 1
            while not stop.is_set():
                started = time.monotonic()
                child = None
                try:
                    with control.store() as db:
                        if "enabled" not in control.settings(db):
                            control.configure(db, enabled=True)
                    Path(path).unlink(missing_ok=True)
                    child = subprocess.Popen([python, str(root / "stratscorer_mcp.py")], env=env)
                    while not stop.wait(0.1):
                        if child.poll() is not None:
                            raise RuntimeError("SDK exited")
                        if os.path.exists(path):
                            ready.set()
                        elif time.monotonic() - started > 15:
                            raise RuntimeError("SDK socket unavailable")
                except Exception as exc:
                    app.logger.error("MCP unavailable (%s), retry in %ds", type(exc).__name__, delay)
                    ready.set()
                finally:
                    if child is not None and child.poll() is None:
                        child.terminate()
                        try:
                            child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait()
                if time.monotonic() - started > 60:
                    delay = 1
                stop.wait(delay)
                delay = min(delay * 2, 60)

        thread = Thread(target=supervise, name="mcp-supervisor", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=12)
