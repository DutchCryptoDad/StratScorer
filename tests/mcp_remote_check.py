"""Remote protocol checks with a real TLS listener and simulated OAuth tenant."""

import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path.cwd()))
import mcp_control as control

root = Path(os.environ["STRATSCORER_DB_DIR"])
cert, key = root / "cert.pem", root / "key.pem"


class Tenant(BaseHTTPRequestHandler):
    """Simulate introspection for a deterministic set of test tokens."""

    def do_POST(self):
        """Return synthetic claims over TLS."""
        token = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())["token"][0]
        claims = dict(active=token != "inactive", iss=os.environ["MCP_ISSUER"],
                      aud=os.environ["MCP_RESOURCE"], client_id="tester", scope="read source" if token == "source-token" else "read",
                      exp=int(time.time()) + 600)
        claims.update({"expired": {"exp": 1}, "wrong": {"aud": "other"},
                       "issuer": {"iss": "other"}, "unknown": {"client_id": "other"},
                       "limited": {"scope": "other"}}.get(token, {}))
        if token == "write-token":
            claims.update(scope="read campaign run abort note upload", sub="tester-sub")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(claims).encode())


async def check():
    """Exercise metadata, TLS, token verification, tools and live revocation."""
    url = os.environ["MCP_RESOURCE"]
    ctx = ssl.create_default_context(cafile=str(cert))
    async with httpx.AsyncClient(verify=ctx, trust_env=False) as http:
        for _ in range(100):
            try:
                meta = await http.get(url.replace("/mcp", "/.well-known/oauth-protected-resource/mcp"))
                break
            except httpx.ConnectError:
                await asyncio.sleep(.1)
        assert meta.json()["resource"] == url, meta.text
        with control.store() as db:
            assert control.settings(db)["heartbeat"] > time.time() - 30
        assert (await http.get(url)).status_code == 401
        for token in ("inactive", "expired", "wrong", "issuer", "unknown", "limited"):
            resp = await http.get(url, headers={"Authorization": "Bearer " + token})
            assert resp.status_code == (403 if token == "limited" else 401), (token, resp)
        http.headers["Authorization"] = "Bearer private-token"
        for headers in ({"Origin": "https://other.invalid"}, {"Host": "invalid.local"}):
            assert (await http.get(url, headers=headers)).status_code in (403, 421)
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                assert len((await session.list_tools()).tools) >= 15
                with control.store() as db:
                    control.configure(db, source=True)
                    control.grant(db, "tester", ["read", "source"])
                assert (await session.call_tool("get_strategy_source", {"result_id": 1})).isError
                http.headers["Authorization"] = "Bearer source-token"
                source = await session.call_tool("get_strategy_source", {"result_id": 1})
                assert source.structuredContent["lines"] == ["period = 1"], source
                diff = await session.call_tool("compare_strategy_versions", {"result_id": 1, "other_id": 2})
                assert "+period = 2" in diff.structuredContent["lines"]
                actions = {
                    "create_campaign": {"name": "new study"},
                    "start_backtest": {"strategy": "Demo", "timeframes": ["1h"]},
                    "start_batch": {"strategies": ["Demo"], "timeframes": ["1h"]},
                    "abort_backtest": {"job_id": "job-12345"},
                    "add_result_note": {"result_id": 1, "note": "private-note"},
                    "upload_strategy": {"filename": "Demo.py", "source": "private-code"},
                }
                assert actions.keys() == {t.name for t in (await session.list_tools()).tools
                                          if not t.annotations.readOnlyHint}
                args = {"request_id": "request-123", "name": "new study"}
                assert (await session.call_tool("create_campaign", args)).isError
                http.headers["Authorization"] = "Bearer write-token"
                with control.store() as db:
                    control.grant(db, "tester", control.SCOPES)
                assert (await session.call_tool("create_campaign", args)).isError
                with control.store() as db:
                    control.configure(db, writes=True)
                for name, body in actions.items():
                    body["request_id"] = "propose-" + name
                    first = await session.call_tool(name, body)
                    assert not first.isError and first.structuredContent["state"] == "pending", first
                    repeat = await session.call_tool(name, body)
                    assert repeat.structuredContent == first.structuredContent
                args.update(request_id="propose-create_campaign", name="changed")
                assert (await session.call_tool("create_campaign", args)).isError
                assert (await session.call_tool("upload_strategy", {
                    "request_id": "reject-123", "filename": "../bad.py", "source": "bad"})).isError
                answer = await session.call_tool("search_results", {"q": "private-query"})
                assert not answer.isError, answer
        with control.store() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM audit")]
            assert rows[-1]["client"] == "tester" and rows[-1]["outcome"] == "ok"
            assert "private-" not in str(rows)
            control.grant(db, "tester", [])
        assert (await http.get(url)).status_code == 401
        with control.store() as db:
            control.grant(db, "tester", ["read"])
            control.configure(db, enabled=False)
        assert (await http.get(url)).status_code == 401


if __name__ == "__main__":
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)], check=True, stderr=subprocess.PIPE)
    tenant = ThreadingHTTPServer(("127.0.0.1", 0), Tenant)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    tenant.socket = tls.wrap_socket(tenant.socket, server_side=True)
    threading.Thread(target=tenant.serve_forever, daemon=True).start()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    issuer = f"https://127.0.0.1:{tenant.server_port}"
    os.environ.update(MCP_RESOURCE=f"https://127.0.0.1:{port}/mcp", MCP_ISSUER=issuer,
                      MCP_INTROSPECTION=issuer + "/introspect", MCP_CA_FILE=str(cert),
                      MCP_CLIENT_ID="test", MCP_CLIENT_SECRET="dummy", MCP_TRANSPORT="streamable-http")
    with control.store() as db:
        control.configure(db, enabled=True, port=port)
        control.grant(db, "tester", ["read"])
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "stratscorer_mcp:application",
                                "--factory", "--port", str(port), "--ssl-keyfile", str(key),
                                "--ssl-certfile", str(cert)])
    try:
        asyncio.run(check())
    finally:
        process.terminate()
        process.wait(timeout=10)
        tenant.shutdown()
        with control.store() as db:
            assert control.settings(db)["heartbeat"] == 0
