"""Check the shared MCP service directly without proxies or a model."""

import argparse
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

EXPECTED = set("""
get_system_health get_queue_status list_strategies get_strategy_coverage
get_rankings search_results get_result compare_results
get_trade_stats get_period_performance get_btc_benchmark get_market_regime_analysis
get_scoring_weights get_validation list_campaigns get_equity_curve
get_trade_history simulate_scoring_weights analyze_correlation analyze_robustness
""".split())


def validate(reply, number, method):
    """Reject transport success without a valid matching RPC result."""
    if number is None and reply.status == 202:
        return
    if reply.status != 200 or number is None:
        raise SystemExit(f"Unexpected HTTP {reply.status} at {method}")
    body = json.loads(reply.read())
    if (body.get("jsonrpc") != "2.0" or body.get("id") != number or "error" in body
            or not isinstance(body.get("result"), dict) or body["result"].get("isError")):
        raise SystemExit(f"MCP request failed at {method}")
    return body["result"]


def main():
    """Initialize a session and check tool discovery and read access."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="http://SERVER_IP:5000/mcp")
    parser.add_argument("--policy", type=Path, help="Local control.sqlite for deployment checks")
    parser.add_argument("--result-id", type=int, help="Known saved result on the target")
    options = parser.parse_args()
    target = urlsplit(options.url)
    if (target.scheme != "http" or not target.hostname or target.username is not None
            or target.path != "/mcp" or target.query or target.fragment):
        parser.error("Use http://HOST:PORT/mcp")
    enabled = True
    if options.policy:
        db = sqlite3.connect(options.policy.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            value = db.execute("SELECT value FROM settings WHERE key='enabled'").fetchone()
            if not value or value[0] not in ("true", "false"):
                raise SystemExit("Unknown MCP policy")
            enabled = value[0] == "true"
        finally:
            db.close()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

    def send(method, params, number=None):
        data = {"jsonrpc": "2.0", "method": method, "params": params}
        if number is not None:
            data["id"] = number
        connection = HTTPConnection(target.hostname, target.port, timeout=10)
        try:
            connection.request("POST", "/mcp", json.dumps(data), headers)
            reply = connection.getresponse()
            if not enabled:
                if reply.status != 403:
                    raise SystemExit("MCP policy mismatch")
                print("MCP disabled by operator policy")
                raise SystemExit(0)
            return validate(reply, number, method)
        finally:
            connection.close()

    result = send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "workstation-check", "version": "1"}}, 1)
    headers["MCP-Protocol-Version"] = result["protocolVersion"]
    print("Server:", result["serverInfo"]["name"])
    send("notifications/initialized", {})
    tools = send("tools/list", {}, 2)
    if (tools.get("nextCursor") or len(tools["tools"]) != 20
            or {item["name"] for item in tools["tools"]} != EXPECTED
            or any(t["annotations"]["readOnlyHint"] is not True for t in tools["tools"])):
        raise SystemExit("Expected exactly 20 read-only tools")
    print("Tools: 20 read-only")
    data = send("tools/call", {"name": "search_results", "arguments": {"limit": 1}}, 3)
    runs = data["structuredContent"]
    print("Saved results:", runs["total"])
    league = send("tools/call", {"name": "get_rankings", "arguments": {"limit": 5}}, 4)
    print("Strategy League:", league["structuredContent"]["total"])
    if bool(runs["results"]) != bool(runs["total"]):
        raise SystemExit("Inconsistent result count")
    if runs["results"] or options.result_id:
        key = options.result_id or runs["results"][0]["id"]
        detail = send("tools/call", {"name": "get_result", "arguments": {"result_id": key}}, 5)
        row = detail["structuredContent"]
        if row["id"] != key:
            raise SystemExit("Unexpected result")
        print("Verified result ID:", key)
    else:
        print("No saved runs. Check the configured API port against the intended website.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, sqlite3.Error, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise SystemExit(f"MCP check failed ({type(exc).__name__})") from None
