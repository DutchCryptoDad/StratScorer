#!/bin/bash
#
# StratScorer Maintenance Script
# Cleanup and optimization utilities
#

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

INSTALL_DIR="/opt/ss26"

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

show_menu() {
    echo ""
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo -e "${BLUE}           StratScorer Maintenance Menu                    ${NC}"
    echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
    echo ""
    echo "1. Clean old job logs (>30 days)"
    echo "2. Clean old backups (>30 days)"
    echo "3. Vacuum/optimize database"
    echo "4. Show disk usage breakdown"
    echo "5. Cancel queued StratScorer backtests"
    echo "6. Disabled: partial result archives are unsafe"
    echo "7. Run all maintenance tasks"
    echo "8. Exit"
    echo ""
    read -p "Select option (1-8): " CHOICE
}

clean_old_logs() {
    log_info "Cleaning job logs older than 30 days..."

    if [ -d "$INSTALL_DIR/logs" ]; then
        COUNT=$(find "$INSTALL_DIR/logs" -name "*.log" -mtime +30 | wc -l)

        if [ $COUNT -gt 0 ]; then
            SIZE_BEFORE=$(du -sh "$INSTALL_DIR/logs" 2>/dev/null | cut -f1)
            find "$INSTALL_DIR/logs" -name "*.log" -mtime +30 -delete
            SIZE_AFTER=$(du -sh "$INSTALL_DIR/logs" 2>/dev/null | cut -f1)

            log_success "Removed $COUNT old log files"
            log_info "Disk space: $SIZE_BEFORE → $SIZE_AFTER"
        else
            log_info "No old logs to clean"
        fi
    else
        log_warning "Logs directory not found"
    fi
}

clean_old_backups() {
    log_info "Cleaning backups older than 30 days..."

    if [ -x "$INSTALL_DIR/deployment/backup.sh" ]; then
        "$INSTALL_DIR/deployment/backup.sh" prune \
            --destination "$INSTALL_DIR/backups" \
            --retention-days 30 \
            --yes
    else
        log_warning "Verified backup utility not found"
    fi
}

vacuum_database() {
    log_info "Optimizing database..."

    DB_FILE="$INSTALL_DIR/data/stratscorer.db"

    if [ -f "$DB_FILE" ]; then
        SIZE_BEFORE=$(du -h "$DB_FILE" | cut -f1)

        sqlite3 "$DB_FILE" "VACUUM;"
        sqlite3 "$DB_FILE" "ANALYZE;"

        SIZE_AFTER=$(du -h "$DB_FILE" | cut -f1)

        log_success "Database optimized"
        log_info "Database size: $SIZE_BEFORE → $SIZE_AFTER"
    else
        log_error "Database file not found"
    fi
}

show_disk_usage() {
    log_info "Disk usage breakdown:"
    echo ""

    echo "Directory                      Size"
    echo "────────────────────────────────────────────"

    if [ -d "$INSTALL_DIR/data" ]; then
        DB_SIZE=$(du -sh "$INSTALL_DIR/data" 2>/dev/null | cut -f1)
        printf "%-30s %s\n" "Database" "$DB_SIZE"
    fi

    if [ -d "$INSTALL_DIR/logs" ]; then
        LOGS_SIZE=$(du -sh "$INSTALL_DIR/logs" 2>/dev/null | cut -f1)
        LOGS_COUNT=$(find "$INSTALL_DIR/logs" -name "*.log" | wc -l)
        printf "%-30s %s (%s files)\n" "Job Logs" "$LOGS_SIZE" "$LOGS_COUNT"
    fi

    if [ -d "$INSTALL_DIR/trade_data_jsons" ]; then
        JSON_SIZE=$(du -sh "$INSTALL_DIR/trade_data_jsons" 2>/dev/null | cut -f1)
        JSON_COUNT=$(find "$INSTALL_DIR/trade_data_jsons" -name "*.json" | wc -l)
        printf "%-30s %s (%s files)\n" "Trade Data JSONs" "$JSON_SIZE" "$JSON_COUNT"
    fi

    if [ -d "$INSTALL_DIR/strategy_and_config_files" ]; then
        STRAT_SIZE=$(du -sh "$INSTALL_DIR/strategy_and_config_files" 2>/dev/null | cut -f1)
        printf "%-30s %s\n" "Strategy/Config Files" "$STRAT_SIZE"
    fi

    if [ -d "$INSTALL_DIR/backups" ]; then
        BACKUP_SIZE=$(du -sh "$INSTALL_DIR/backups" 2>/dev/null | cut -f1)
        BACKUP_COUNT=$(find "$INSTALL_DIR/backups" -type f | wc -l)
        printf "%-30s %s (%s files)\n" "Backups" "$BACKUP_SIZE" "$BACKUP_COUNT"
    fi

    echo "────────────────────────────────────────────"
    TOTAL_SIZE=$(du -sh "$INSTALL_DIR" 2>/dev/null | cut -f1)
    printf "%-30s %s\n" "Total" "$TOTAL_SIZE"
    echo ""
}

clean_redis_queue() {
    log_warning "Cancel pending StratScorer backtests only. Stop web and workers first."
    read -r -p "Are you sure? (yes/no): " CONFIRM
    if [[ "$CONFIRM" == yes ]]; then
        for service in stratscorer-worker stratscorer-web; do
            if [[ "$(systemctl show "$service" -p ActiveState --value)" != inactive ]]; then
                log_warning "Stop $service before maintenance."
                return 1
            fi
        done
        source "$INSTALL_DIR/deployment/runtime.sh" || return 1
        load_runtime || return 1
        (cd "$INSTALL_DIR" && runuser -u stratscorer -- "$INSTALL_DIR/.venv/bin/python" -m queue_maintenance) || return 1
    fi
}

archive_old_results() {
    # Keep the old selection inert, including for previously scripted input.
    log_info "Partial archiving is disabled. No results were changed."
    log_info "Use deployment/backup.sh for a complete recovery snapshot."
}

run_all_maintenance() {
    log_info "Running all maintenance tasks..."
    echo ""

    clean_old_logs
    echo ""
    clean_old_backups
    echo ""
    vacuum_database
    echo ""

    log_success "All maintenance tasks completed"
}

# Main loop
while true; do
    show_menu || exit 0

    case $CHOICE in
        1)
            clean_old_logs
            ;;
        2)
            clean_old_backups
            ;;
        3)
            vacuum_database
            ;;
        4)
            show_disk_usage
            ;;
        5)
            clean_redis_queue
            ;;
        6)
            archive_old_results
            ;;
        7)
            run_all_maintenance
            ;;
        8)
            echo ""
            log_info "Exiting..."
            exit 0
            ;;
        *)
            log_error "Invalid option"
            ;;
    esac

    echo ""
    read -p "Press Enter to continue..."
done
