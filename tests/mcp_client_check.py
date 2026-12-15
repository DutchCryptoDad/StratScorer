"""Client side of test_mcp_stdio_tools, run with the MCP interpreter."""

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    """Verify tool discovery, typed arguments, bounded projections and failures."""
    params = StdioServerParameters(
        command=sys.executable, args=["stratscorer_mcp.py"],
        env={"STRATSCORER_API_PORT": sys.argv[1]},
    )
    requests = {
        "get_system_health": {}, "get_queue_status": {}, "list_strategies": {},
        "get_strategy_coverage": {}, "get_rankings": {"limit": 1},
        "search_results": {"q": "TestStrategy", "limit": 1, "page": 2},
        "get_result": {"result_id": 1}, "compare_results": {"result_ids": [1, 2]},
        "get_trade_stats": {"result_id": 1}, "get_period_performance": {"result_id": 1},
        "get_btc_benchmark": {"result_id": 1}, "get_market_regime_analysis": {"result_id": 1},
        "get_validation": {"result_id": 1}, "get_scoring_weights": {}, "list_campaigns": {},
    }
    requests.update({
        "get_trade_history": {"result_id": 1}, "get_equity_curve": {"result_id": 1, "limit": 1},
        "analyze_correlation": {"result_id": 1, "other_id": 2},
        "analyze_robustness": {"result_id": 1},
        "simulate_scoring_weights": {"result_id": 1},
    })
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == set(requests) | {"get_strategy_source", "compare_strategy_versions"}
        assert all(tool.annotations.readOnlyHint for tool in tools)
        data = {}
        for name, args in requests.items():
            if name == "simulate_scoring_weights":
                args["weights"] = data["get_scoring_weights"]["weights"]
            reply = await client.call_tool(name, args)
            assert not reply.isError, (name, reply.content)
            assert "private-" not in str(reply) and "file_path" not in str(reply)
            data[name] = reply.structuredContent
        assert data["get_result"]["profit_total_pct"] == 50
        assert data["get_result"]["metadata"]["starting_balance"] == 1000
        assert data["get_result"]["score_evidence"]["source"] == "historical"
        assert data["simulate_scoring_weights"]["score_evidence"]["source"] == "simulation"
        assert data["get_trade_history"]["items"][0]["trade_id"] > 0
        assert data["get_equity_curve"]["mark_to_market"]["status"] == "unavailable"
        assert data["analyze_correlation"]["mark_to_market"]["status"] == "unavailable"
        for component, checks in data["analyze_robustness"]["components"].items():
            assert data["get_validation"][component] == checks
            assert checks["checks"] and "equity_percentiles" not in checks
        assert "daily" not in data["get_btc_benchmark"]
        reply = await client.call_tool("get_btc_benchmark", {"result_id": 1, "page": 2, "limit": 50})
        assert not reply.isError
        day = reply.structuredContent["daily"]["items"][0]
        assert day["date"] == "2024-02-20" and day["base_date"] == "2024-02-19"
        assert data["search_results"]["total"] == 2
        assert len(data["search_results"]["results"]) == 1
        assert len(data["get_rankings"]["rankings"]) == 1
        assert "timeframe" in data["compare_results"]["different_fields"]
        assert data["get_btc_benchmark"]["metrics"]["strategy"]["total_return_pct"] > 4.99
        assert data["get_trade_history"]["items"][0]["profit_ratio"] == .1
        assert data["get_trade_stats"]["items"][0]["avg_profit_pct"] == 10
        assert data["get_trade_stats"]["items"][0]["avg_profit_ratio"] == .1
        assert data["get_trade_history"]["items"][0]["profit_percent"] == 10
        assert data["get_equity_curve"]["drawdown_metrics"]["trade_absolute"]["amount"] == 50
        assert data["get_market_regime_analysis"]["coverage"]["included_trade_count"] == 2
        assert data["analyze_robustness"]["cost_coverage"]["excluded_trade_count"] == 2
        assert data["get_period_performance"]["periods"]["years"][0]["base_date"] == "2024-01-01"
        assert data["get_equity_curve"]["items"][0]["balance"] == 1000
        assert data["analyze_correlation"]["pearson"] > .999
        assert "limitations" in data["analyze_robustness"]["validation"]
        for name, args in [
            ("get_strategy_source", {"result_id": 1}),
            ("simulate_scoring_weights", {"result_id": 1, "weights": {}}),
            ("get_result", {"result_id": -1}), ("get_result", {"result_id": 9999}),
            ("get_validation", {"result_id": 3}), ("search_results", {"limit": 500}),
            ("compare_results", {"result_ids": [1, 1]}), ("start_backtest", {}),
        ]:
            reply = await client.call_tool(name, args)
            assert reply.isError, name
            assert "/test/path.json" not in str(reply)


if __name__ == "__main__":
    asyncio.run(check())
