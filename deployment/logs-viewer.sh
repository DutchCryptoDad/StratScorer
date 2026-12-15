#!/bin/bash
#
# StratScorer Logs Viewer
# Unified log viewing across all services
#

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

INSTALL_DIR="/opt/ss26"

show_usage() {
    echo "Usage: $0 [service] [options]"
    echo ""
    echo "Services:"
    echo "  redis    - View Redis server logs"
    echo "  worker   - View RQ worker logs"
    echo "  web      - View Flask web application logs"
    echo "  all      - View all service logs combined"
    echo "  jobs     - View backtest job logs"
    echo ""
    echo "Options:"
    echo "  -f, --follow     Follow logs in real-time (like tail -f)"
    echo "  -n, --lines N    Show last N lines (default: 50)"
    echo "  -h, --help       Show this help message"
    echo ""
    echo "Examples:"
    echo "  $0 web              # Show last 50 web logs"
    echo "  $0 worker -f        # Follow worker logs"
    echo "  $0 all -n 100       # Show last 100 lines from all services"
    echo "  $0 jobs             # List all job logs"
    echo ""
}

# Parse arguments
SERVICE="${1:-all}"
FOLLOW=""
LINES=50

shift 2>/dev/null || true
while [[ $# -gt 0 ]]; do
    case $1 in
        -f|--follow)
            FOLLOW="--follow"
            shift
            ;;
        -n|--lines)
            LINES="$2"
            shift 2
            ;;
        -h|--help)
            show_usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            show_usage
            exit 1
            ;;
    esac
done

# Function to show service logs
show_service_logs() {
    local service=$1
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo -e "${BLUE}  Logs for: stratscorer-${service}${NC}"
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo ""

    if systemctl is-active "stratscorer-${service}" >/dev/null 2>&1; then
        sudo journalctl -u "stratscorer-${service}" -n "$LINES" $FOLLOW --no-pager
    else
        echo -e "${RED}Service stratscorer-${service} is not running${NC}"
    fi
}

# Function to show job logs
show_job_logs() {
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo -e "${BLUE}  Backtest Job Logs${NC}"
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo ""

    if [ ! -d "$INSTALL_DIR/logs" ]; then
        echo -e "${RED}Logs directory not found: $INSTALL_DIR/logs${NC}"
        exit 1
    fi

    LOG_FILES=($(ls -t "$INSTALL_DIR/logs"/*.log 2>/dev/null))

    if [ ${#LOG_FILES[@]} -eq 0 ]; then
        echo "No job logs found"
        exit 0
    fi

    echo "Recent job logs (most recent first):"
    echo ""

    for i in "${!LOG_FILES[@]}"; do
        if [ $i -ge 20 ]; then break; fi  # Show max 20

        LOG_FILE="${LOG_FILES[$i]}"
        JOB_ID=$(basename "$LOG_FILE" .log)
        FILE_SIZE=$(du -h "$LOG_FILE" | cut -f1)
        FILE_DATE=$(stat -c %y "$LOG_FILE" | cut -d' ' -f1,2 | cut -d'.' -f1)

        # Get job info from database
        JOB_INFO=$(sqlite3 "$INSTALL_DIR/data/stratscorer.db" \
            "SELECT strategy_name, status FROM backtest_jobs WHERE id='$JOB_ID';" 2>/dev/null)

        if [ -n "$JOB_INFO" ]; then
            STRATEGY=$(echo "$JOB_INFO" | cut -d'|' -f1)
            STATUS=$(echo "$JOB_INFO" | cut -d'|' -f2)

            case $STATUS in
                completed)
                    STATUS_COLOR=$GREEN
                    ;;
                failed|aborted)
                    STATUS_COLOR=$RED
                    ;;
                started)
                    STATUS_COLOR=$YELLOW
                    ;;
                *)
                    STATUS_COLOR=$NC
                    ;;
            esac

            echo -e "$((i+1)). ${BLUE}$JOB_ID${NC} - $STRATEGY - ${STATUS_COLOR}$STATUS${NC} - $FILE_SIZE - $FILE_DATE"
        else
            echo -e "$((i+1)). ${BLUE}$JOB_ID${NC} - $FILE_SIZE - $FILE_DATE"
        fi
    done

    echo ""
    read -p "Enter job number to view (or press Enter to skip): " SELECTION

    if [ -n "$SELECTION" ] && [ "$SELECTION" -ge 1 ] && [ "$SELECTION" -le ${#LOG_FILES[@]} ]; then
        SELECTED_LOG="${LOG_FILES[$((SELECTION-1))]}"
        echo ""
        echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
        echo -e "${BLUE}  Log: $(basename "$SELECTED_LOG")${NC}"
        echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
        echo ""

        if [ -n "$FOLLOW" ]; then
            tail -f "$SELECTED_LOG"
        else
            tail -n "$LINES" "$SELECTED_LOG"
        fi
    fi
}

# Main logic
case $SERVICE in
    redis|worker|web)
        show_service_logs "$SERVICE"
        ;;
    all)
        echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
        echo -e "${BLUE}  Combined Logs (All Services)${NC}"
        echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
        echo ""
        sudo journalctl -u stratscorer-redis -u stratscorer-worker -u stratscorer-web \
            -n "$LINES" $FOLLOW --no-pager
        ;;
    jobs)
        show_job_logs
        ;;
    -h|--help)
        show_usage
        exit 0
        ;;
    *)
        echo -e "${RED}Unknown service: $SERVICE${NC}"
        echo ""
        show_usage
        exit 1
        ;;
esac
