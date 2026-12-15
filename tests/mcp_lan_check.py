"""Run an authenticated MCP exchange over a simulated private IPv4 link."""

import asyncio
import os
from pathlib import Path
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path.cwd()))
os.environ.update(MCP_TRANSPORT="lan", MCP_LAN_IP="10.77.1.7", MCP_LAN_CIDR="10.77.1.0/24")
import mcp_control as control
import mcp_lan
from stratscorer_mcp import server


async def check():
    """Check network guards, tool access, credential rotation and shutdown."""
    for ip, cidr in [("0.0.0.0", "0.0.0.0/0"), ("127.0.0.1", "127.0.0.0/8"),
                     ("203.0.113.1", "203.0.113.0/24"), ("10.77.1.7", "10.77.2.0/24")]:
        os.environ.update(MCP_LAN_IP=ip, MCP_LAN_CIDR=cidr)
        try:
            mcp_lan.addresses()
        except ValueError:
            continue
        raise AssertionError("Invalid network accepted")
    os.environ.update(MCP_LAN_IP="10.77.1.7", MCP_LAN_CIDR="10.77.1.0/24")
    transport = server.streamable_http_app()
    app = mcp_lan.restrict(transport)
    url = "http://10.77.1.7:5002/mcp"
    with control.store() as db:
        control.configure(db, enabled=True)
        token = control.issue_lan_token(db, "lan:client")
    external = httpx.ASGITransport(app=app, client=("10.77.2.11", 9001))
    async with httpx.AsyncClient(transport=external) as http:
        assert (await http.get(url, headers={"X-Forwarded-For": "10.77.1.2",
                                             "Authorization": "Bearer " + token})).status_code == 403
    local = httpx.ASGITransport(app=app, client=("10.77.1.44", 9002))
    async with transport.router.lifespan_context(transport):
        async with httpx.AsyncClient(transport=local) as http:
            assert (await http.get(url)).status_code == 401
            http.headers["Authorization"] = "Bearer ss26_" + "x" * 43
            assert (await http.get(url)).status_code == 401
            http.headers["Authorization"] = "Bearer " + token
            for headers in ({"Host": "invalid.local"}, {"Origin": "http://other.invalid"}):
                assert (await http.get(url, headers=headers)).status_code in (403, 421)
            assert (await http.get(url.replace("/mcp", "/admin"))).status_code == 403
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    assert len((await client.list_tools()).tools) == 28
                    result = await client.call_tool("search_results", {"limit": 1})
                    assert result.structuredContent["total"] == 3, result
                    assert (await client.call_tool("get_strategy_source", {"result_id": 1})).isError
                    assert (await client.call_tool("create_campaign", {
                        "request_id": "test-key", "name": "Denied"})).isError
            with control.store() as db:
                assert db.execute("SELECT COUNT(*) FROM audit WHERE client='lan:client' AND outcome='ok'").fetchone()[0]
                new_token = control.issue_lan_token(db, "lan:client")
            assert (await http.get(url)).status_code == 401
            http.headers["Authorization"] = "Bearer " + new_token
            with control.store() as db:
                control.configure(db, enabled=False)
            assert (await http.get(url)).status_code == 401
            with control.store() as db:
                control.configure(db, enabled=True)
                control.grant(db, "lan:client", [])
                control.grant(db, "lan:client", ["read"])
                assert not db.execute("SELECT * FROM lan_tokens").fetchall()
                assert token not in str(list(db.iterdump()))
            assert (await http.get(url)).status_code == 401


if __name__ == "__main__":
    asyncio.run(check())
