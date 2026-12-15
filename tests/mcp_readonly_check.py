"""Exercise anonymous reads from outside the configured server network."""

import asyncio
import os
from pathlib import Path
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path.cwd()))
os.environ.pop("MCP_LAN_CIDR", None)
os.environ.update(MCP_TRANSPORT="lan-readonly", MCP_LAN_IP="10.77.1.7")
import mcp_control as control
import mcp_lan
from stratscorer_mcp import server


async def check():
    """Verify that the listener has no dependence on client grants or subnets."""
    transport = server.streamable_http_app()
    app = mcp_lan.restrict(transport, read_only=True)
    url = "http://10.77.1.7:5002/mcp"
    with control.store() as db:
        control.configure(db, enabled=True, writes=True, source=True)
    routed = httpx.ASGITransport(app=app, client=("10.3.2.1", 9002))
    async with transport.router.lifespan_context(transport):
        async with httpx.AsyncClient(transport=routed) as http:
            assert (await http.get(url.replace("/mcp", "/admin"))).status_code == 403
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    names = {tool.name for tool in (await client.list_tools()).tools}
                    assert len(names) == 18
                    assert not names.intersection({"simulate_scoring_weights", "analyze_correlation"})
                    assert not names.intersection(control.ACTIONS)
                    assert not names.intersection({"get_strategy_source", "compare_strategy_versions"})
                    result = await client.call_tool("search_results", {"limit": 1})
                    assert result.structuredContent["total"] == 3, result
                    async def query(name, **args):
                        reply = await client.call_tool(name, args)
                        assert not reply.isError, reply
                        return reply.structuredContent

                    league = await query("get_rankings", limit=5)
                    assert league["view"] == "league" and league["total"] == 2
                    async with httpx.AsyncClient(trust_env=False) as web:
                        url_api = "http://127.0.0.1:" + os.environ["MCP_READ_API_PORT"]
                        expected = (await web.get(url_api + "/api/league")).json()
                    assert [r["id"] for r in league["rankings"]] == [r["id"] for r in expected]
                    second = await query("get_rankings", page=2, limit=1)
                    assert second["rankings"] == league["rankings"][1:]
                    assert second["rankings"][0]["rank"] == 2
                    assert (await query("get_rankings", view="median"))["total"] == 3
                    runs = (await query("search_results"))["results"]
                    assert {r["timeframe"] for r in runs} == {"1h", "4h", "1d"}
                    for run in runs:
                        detail = await query("get_result", result_id=run["id"])
                        assert detail["timeframe"] == run["timeframe"]
                    assert (await query("search_results", timeframe="4h"))["total"] == 1
                    assert (await client.call_tool("get_result", {"result_id": 9999})).isError
                    http.headers["Authorization"] = "Bearer ignored"
                    assert (await client.call_tool("get_strategy_source", {"result_id": 1})).isError
                    assert (await client.call_tool("create_campaign", {
                        "request_id": "test-key", "name": "Denied"})).isError
            with control.store() as db:
                assert db.execute("SELECT 1 FROM audit WHERE client='ip:10.3.2.1'").fetchone()
                assert not db.execute("SELECT 1 FROM proposals").fetchone()
                control.configure(db, enabled=False)
            assert (await http.get(url)).status_code == 403


if __name__ == "__main__":
    asyncio.run(check())
