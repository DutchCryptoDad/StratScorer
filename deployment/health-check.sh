#!/bin/bash
#
# StratScorer Health Check Script
# Monitors all services and provides comprehensive status report
#

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

INSTALL_DIR="/opt/ss26"
source "$INSTALL_DIR/deployment/runtime.sh" || exit 1
load_runtime || exit 1
source "$INSTALL_DIR/deployment/http-readiness.sh" || exit 1

# Symbols
CHECK="✓"
CROSS="✗"
WARN="⚠"
SCHEMA_OK=0
HTTP_OK=0
RUNTIME_OK=0
REDIS_OK=0

echo ""
echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
echo -e "${BLUE}           StratScorer Health Check Report                 ${NC}"
echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
echo ""

# Check Redis
echo -e "${BLUE}Redis Service:${NC}"
if systemctl is-active stratscorer-redis >/dev/null 2>&1; then
    PID=$(systemctl show stratscorer-redis --property=MainPID --value)
    UPTIME=$(systemctl show stratscorer-redis --property=ActiveEnterTimestamp --value)
    echo -e "  ${GREEN}${CHECK}${NC} Status: Running (PID: $PID)"
    echo -e "  ${GREEN}${CHECK}${NC} Started: $UPTIME"

    # Test Redis connection
    if [[ "$(timeout 5s redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" -n "$REDIS_DB" PING 2>/dev/null)" == PONG ]]; then
        REDIS_OK=1
        echo -e "  ${GREEN}${CHECK}${NC} Connection: Responding to PING"
    else
        echo -e "  ${RED}${CROSS}${NC} Connection: Not responding"
    fi
else
    echo -e "  ${RED}${CROSS}${NC} Status: Not running"
fi
echo ""

# Check Worker
echo -e "${BLUE}Worker Service:${NC}"
if systemctl is-active stratscorer-worker >/dev/null 2>&1; then
    PID=$(systemctl show stratscorer-worker --property=MainPID --value)
    UPTIME=$(systemctl show stratscorer-worker --property=ActiveEnterTimestamp --value)
    echo -e "  ${GREEN}${CHECK}${NC} Status: Running (PID: $PID)"
    echo -e "  ${GREEN}${CHECK}${NC} Started: $UPTIME"

    # Check job statistics from Redis
    if [[ "$REDIS_OK" == "1" ]]; then
        QUEUED=$(redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" -n "$REDIS_DB" llen rq:queue:backtests 2>/dev/null || echo "0")
        echo -e "  ${BLUE}ℹ${NC} Queued Jobs: $QUEUED"
    fi
else
    echo -e "  ${RED}${CROSS}${NC} Status: Not running"
fi
echo ""

# Check Web Service
echo -e "${BLUE}Web Service:${NC}"
if systemctl is-active stratscorer-web >/dev/null 2>&1; then
    PID=$(systemctl show stratscorer-web --property=MainPID --value)
    UPTIME=$(systemctl show stratscorer-web --property=ActiveEnterTimestamp --value)
    echo -e "  ${GREEN}${CHECK}${NC} Status: Running (PID: $PID)"
    echo -e "  ${GREEN}${CHECK}${NC} Started: $UPTIME"

    EXEC_START=$(systemctl show stratscorer-web --property=ExecStart --value)
    if [[ "$EXEC_START" == *"python"*"app.py"* ]]; then
        RUNTIME_OK=1
        echo -e "  ${GREEN}${CHECK}${NC} Runtime: Waitress web entry point configured"
    else
        echo -e "  ${RED}${CROSS}${NC} Runtime: Expected Waitress entry point not detected"
    fi

    if [[ "$RUNTIME_OK" == 1 ]] && web_health_matches_installation &&
       SAFE_ERROR=$(curl --silent --show-error --max-time 3 --noproxy '*' \
           http://127.0.0.1:$WEB_PORT/__health_check_missing__) &&
       [[ "$SAFE_ERROR" != *"Werkzeug Debugger"* ]] &&
       [[ "$SAFE_ERROR" != *"Traceback (most recent call last)"* ]]; then
        HTTP_OK=1
        echo -e "  ${GREEN}${CHECK}${NC} HTTP: Port $WEB_PORT responds without debugger markers"
    else
        echo -e "  ${RED}${CROSS}${NC} HTTP: Check the service PID, installed version, port $WEB_PORT and error response"
    fi
else
    echo -e "  ${RED}${CROSS}${NC} Status: Not running"
fi
echo ""

if [[ "$HTTP_OK" == 1 ]]; then
    bash "$INSTALL_DIR/deployment/check-mcp.sh" "$INSTALL_DIR" || HTTP_OK=0
else
    echo "MCP check skipped. Local web service not verified. Inspect sudo ss -ltnp 'sport = :$WEB_PORT'."
fi

# Check Database
echo -e "${BLUE}Database:${NC}"
if [ -f "$INSTALL_DIR/data/stratscorer.db" ]; then
    DB_SIZE=$(du -h "$INSTALL_DIR/data/stratscorer.db" | cut -f1)
    BACKTEST_COUNT=$(sqlite3 "$INSTALL_DIR/data/stratscorer.db" "SELECT COUNT(*) FROM backtests;" 2>/dev/null || echo "0")
    JOB_COUNT=$(sqlite3 "$INSTALL_DIR/data/stratscorer.db" "SELECT COUNT(*) FROM backtest_jobs;" 2>/dev/null || echo "0")
    DB_CHECK=$(sqlite3 "$INSTALL_DIR/data/stratscorer.db" "PRAGMA quick_check;" 2>/dev/null || echo "failed")
    FK_CHECK=$(sqlite3 "$INSTALL_DIR/data/stratscorer.db" "PRAGMA foreign_key_check;" 2>/dev/null || echo "failed")

    echo -e "  ${GREEN}${CHECK}${NC} File: $INSTALL_DIR/data/stratscorer.db"
    echo -e "  ${GREEN}${CHECK}${NC} Size: $DB_SIZE"
    echo -e "  ${BLUE}ℹ${NC} Backtests: $BACKTEST_COUNT"
    echo -e "  ${BLUE}ℹ${NC} Jobs: $JOB_COUNT"
    [ "$DB_CHECK" = "ok" ] && echo -e "  ${GREEN}${CHECK}${NC} Integrity: PASS" || echo -e "  ${RED}${CROSS}${NC} Integrity: $DB_CHECK"
    [ -z "$FK_CHECK" ] && echo -e "  ${GREEN}${CHECK}${NC} Foreign keys: PASS" || echo -e "  ${RED}${CROSS}${NC} Foreign keys: violations found"
    if [ -x "$INSTALL_DIR/.venv/bin/python" ] && \
       SCHEMA_STATUS=$(cd "$INSTALL_DIR" && "$INSTALL_DIR/.venv/bin/python" -m migrations.run_migrations \
           --database "$INSTALL_DIR/data/stratscorer.db" --check 2>&1); then
        SCHEMA_OK=1
        echo -e "  ${GREEN}${CHECK}${NC} Migration status: current"
        echo "$SCHEMA_STATUS" | sed 's/^/    /'
    else
        echo -e "  ${RED}${CROSS}${NC} Migration status: incomplete or invalid"
        echo "${SCHEMA_STATUS:-migration runner unavailable}" | sed 's/^/    /'
    fi
else
    echo -e "  ${RED}${CROSS}${NC} Database file not found"
fi
echo ""

# Check verified backup status
echo -e "${BLUE}Backup Recovery:${NC}"
if [ -x "$INSTALL_DIR/deployment/backup.sh" ]; then
    "$INSTALL_DIR/deployment/backup.sh" status --destination "$INSTALL_DIR/backups" 2>&1 | sed 's/^/  /'
else
    echo -e "  ${YELLOW}${WARN}${NC} Backup utility not found"
fi
echo ""

# Check Freqtrade
echo -e "${BLUE}Freqtrade:${NC}"
if [ -d "/opt/freqtrade" ]; then
    echo -e "  ${GREEN}${CHECK}${NC} Directory: /opt/freqtrade"

    if [ -f "/opt/freqtrade/.venv/bin/python" ]; then
        echo -e "  ${GREEN}${CHECK}${NC} Virtual Environment: Found"
        FT_VERSION=$(/opt/freqtrade/.venv/bin/freqtrade --version 2>/dev/null | head -n1 || echo "Unknown")
        echo -e "  ${BLUE}ℹ${NC} Version: $FT_VERSION"
    else
        echo -e "  ${RED}${CROSS}${NC} Virtual Environment: Not found"
    fi
else
    echo -e "  ${RED}${CROSS}${NC} Freqtrade not found at /opt/freqtrade"
fi
echo ""

# Check Disk Space
echo -e "${BLUE}Disk Space:${NC}"
DISK_USAGE=$(df -h "$INSTALL_DIR" | tail -1 | awk '{print $5}' | sed 's/%//')
DISK_AVAIL=$(df -h "$INSTALL_DIR" | tail -1 | awk '{print $4}')

if [ "$DISK_USAGE" -lt 80 ]; then
    echo -e "  ${GREEN}${CHECK}${NC} Usage: ${DISK_USAGE}% (Available: $DISK_AVAIL)"
elif [ "$DISK_USAGE" -lt 90 ]; then
    echo -e "  ${YELLOW}${WARN}${NC} Usage: ${DISK_USAGE}% (Available: $DISK_AVAIL) - Consider cleanup"
else
    echo -e "  ${RED}${CROSS}${NC} Usage: ${DISK_USAGE}% (Available: $DISK_AVAIL) - Critical!"
fi
echo ""

# Check Logs
echo -e "${BLUE}Logs:${NC}"
if [ -d "$INSTALL_DIR/logs" ]; then
    LOG_COUNT=$(find "$INSTALL_DIR/logs" -name "*.log" | wc -l)
    LOG_SIZE=$(du -sh "$INSTALL_DIR/logs" 2>/dev/null | cut -f1)
    echo -e "  ${GREEN}${CHECK}${NC} Directory: $INSTALL_DIR/logs"
    echo -e "  ${BLUE}ℹ${NC} Log Files: $LOG_COUNT"
    echo -e "  ${BLUE}ℹ${NC} Total Size: $LOG_SIZE"
else
    echo -e "  ${YELLOW}${WARN}${NC} Logs directory not found"
fi
echo ""

# Overall Status
echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
WORKER_OK=$(systemctl is-active stratscorer-worker >/dev/null 2>&1 && echo "1" || echo "0")
WEB_OK=$(systemctl is-active stratscorer-web >/dev/null 2>&1 && echo "1" || echo "0")
RECONCILER_OK=0
"$INSTALL_DIR/.venv/bin/python" -IB "$INSTALL_DIR/reconciler_health.py" && RECONCILER_OK=1

if [ "$REDIS_OK" == "1" ] && [ "$WORKER_OK" == "1" ] && \
   [ "$WEB_OK" == "1" ] && [ "$RECONCILER_OK" == "1" ] && [ "$SCHEMA_OK" == "1" ] && \
   [ "$HTTP_OK" == "1" ] && [ "$RUNTIME_OK" == "1" ]; then
    echo -e "${GREEN}Overall Status: Core StratScorer services and database are healthy${NC}"
    exit 0
else
    echo -e "${RED}Overall Status: A service or database safety gate failed${NC}"
    echo ""
    echo "Run 'sudo systemctl status stratscorer-{redis,worker,web}' for details"
    exit 1
fi
