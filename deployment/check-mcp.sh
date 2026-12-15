#!/usr/bin/env bash
set -eu
cd "${1:-/opt/ss26}"
if grep -qx 'MCP_WEB=1' deployment/config/environment; then
    INSTALL_DIR="$PWD"
    source "$INSTALL_DIR/deployment/http-readiness.sh"
    for attempt in 1 2 3 4; do
        web_health_matches_installation || {
            echo "MCP check refused. Cannot verify local service ownership and version." >&2
            exit 1
        }
        .venv/bin/python clients/lan/check_mcp.py --url http://127.0.0.1:$WEB_PORT/mcp \
            --policy data/mcp/control.sqlite && exit 0
        sleep "$attempt"
    done
    exit 1
fi
echo "Shared MCP route not configured"
