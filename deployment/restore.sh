#!/usr/bin/env bash
# Verify and restore a StratScorer recovery backup.

set -Eeuo pipefail
umask 077

INSTALL_DIR="${STRATSCORER_INSTALL_DIR:-/opt/ss26}"
USER_DATA_DIR="${STRATSCORER_USER_DATA_DIR:-/opt/user_data}"
SERVICE_USER="${STRATSCORER_SERVICE_USER:-stratscorer}"
BACKUP_PATH=""
CONFIRMED=0
DRY_RUN=0
CONTROL_SERVICES=1
RESTORE_DATABASE=1
RESTORE_FILES=1
LOCK_DIR=""
ROLLBACK_DIR=""
DECRYPTED_ROOT=""
SERVICES_RESTARTED=0
RESTORE_MUTATED=0
RESTORE_SUCCEEDED=0
ORIGINAL_DB_PRESENT=0
SERVICES_PREVIOUSLY_ACTIVE=""
ARCHIVE_TARGETS=()

usage() {
    cat <<'EOF'
Usage: restore.sh BACKUP_DIRECTORY [--dry-run | --yes] [OPTIONS]

Options:
  --database-only           Restore only stratscorer.db
  --files-only              Restore files/configuration but not the database
  --install-dir DIR         Override /opt/ss26
  --user-data-dir DIR       Override /opt/user_data

BACKUP_DIRECTORY may also be a .tar.gz.gpg bundle. GPG then decrypts using the
current user's keyring before verification. --yes is mandatory for changes.

Examples:
  sudo restore.sh /mnt/backups/stratscorer-TIMESTAMP --dry-run
  sudo restore.sh /mnt/backups/stratscorer-TIMESTAMP --yes
  sudo restore.sh /mnt/backups/stratscorer-TIMESTAMP --database-only --yes
EOF
}

log() { printf '[INFO] %s\n' "$*"; }
pass() { printf '[PASS] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
fail() { printf '[FAIL] %s\n' "$*" >&2; exit 1; }

was_previously_active() {
    local wanted="$1"
    [[ " $SERVICES_PREVIOUSLY_ACTIVE " == *" $wanted "* ]]
}

start_previous_services() {
    (( CONTROL_SERVICES == 1 )) || return 0
    local service
    for service in stratscorer-redis stratscorer-worker stratscorer-web; do
        if was_previously_active "$service"; then
            systemctl start "$service" || return 1
            systemctl is-active --quiet "$service" || return 1
        fi
    done
}

start_previous_timers() {
    (( CONTROL_SERVICES == 1 )) || return 0
    local timer failed=0
    for timer in stratscorer-reconciler.timer stratscorer-backup.timer; do
        if was_previously_active "$timer"; then
            systemctl start "$timer" || failed=1
        fi
    done
    return "$failed"
}

stop_previous_services() {
    local service
    for service in stratscorer-web stratscorer-worker stratscorer-redis; do
        if was_previously_active "$service"; then
            systemctl stop "$service" || return 1
        fi
    done
}

rollback_current_state() {
    [[ -n "$ROLLBACK_DIR" && -d "$ROLLBACK_DIR" ]] || return 0
    warn "Restore failed after production changes began; applying automatic rollback"
    if [[ -f "$ROLLBACK_DIR/current-files.tar.gz" ]]; then
        local restored_target
        if (( ${#ARCHIVE_TARGETS[@]} > 0 )); then
            for restored_target in "${ARCHIVE_TARGETS[@]}"; do
                rm -rf -- "/$restored_target"
            done
        fi
        tar -xzf "$ROLLBACK_DIR/current-files.tar.gz" -C /
    fi
    if (( RESTORE_DATABASE == 1 )); then
        rm -f -- "$INSTALL_DIR/data/stratscorer.db" \
            "$INSTALL_DIR/data/stratscorer.db-wal" \
            "$INSTALL_DIR/data/stratscorer.db-shm" \
            "$INSTALL_DIR/data/.stratscorer.db.restore"
        if (( ORIGINAL_DB_PRESENT == 1 )); then
            cp -p -- "$ROLLBACK_DIR/stratscorer.db" "$INSTALL_DIR/data/stratscorer.db"
            local suffix
            for suffix in -wal -shm; do
                if [[ -f "$ROLLBACK_DIR/stratscorer.db$suffix" ]]; then
                    cp -p -- "$ROLLBACK_DIR/stratscorer.db$suffix" \
                        "$INSTALL_DIR/data/stratscorer.db$suffix"
                fi
            done
        fi
    fi
}

mcp_policy() {
    local config="$INSTALL_DIR/deployment/config" mode value
    local files=("$config/environment")
    [[ ! -f "$config/runtime.env" ]] || files+=("$config/runtime.env")
    mode=$(awk -F= '$1=="MCP_WEB" {mode=$2} END {print mode}' "${files[@]}") || return 1
    case "$mode" in
        0|"") echo off; return 0 ;;
        1) ;;
        *) return 1 ;;
    esac
    value=$(sqlite3 -readonly "$INSTALL_DIR/data/mcp/control.sqlite" \
        "SELECT value FROM settings WHERE key='enabled';") || return 1
    [[ "$value" == true || "$value" == false ]] || return 1
    echo "$value"
}

check_web_recovery() (
    local phase="$1" first_result_id route status policy
    source "$SCRIPT_DIR/http-readiness.sh" || return 1
    # The listener check also loads WEB_PORT from the current runtime files.
    wait_for_http_health || return 1
    first_result_id=$(sqlite3 -readonly "$INSTALL_DIR/data/stratscorer.db" \
        "SELECT id FROM backtests ORDER BY id LIMIT 1;") || return 1
    local routes=("/")
    if [[ -n "$first_result_id" ]]; then
        [[ "$first_result_id" =~ ^[0-9]+$ ]] || return 1
        routes+=("/report/$first_result_id" "/api/result/$first_result_id")
    fi
    for route in "${routes[@]}"; do
        status=$(curl --noproxy '*' --silent --show-error --max-time 10 \
            -o /dev/null -w '%{http_code}' "http://127.0.0.1:$WEB_PORT$route") || return $?
        if [[ "$status" != 200 ]]; then
            warn "$phase check failed at $route (HTTP $status)"
            return 22
        fi
    done
    if [[ "$phase" == rollback ]]; then
        policy=$(mcp_policy) || return 1
        [[ "$policy" == "$ORIGINAL_MCP_POLICY" ]] || {
            warn "MCP policy differs from the pre-restore setting"
            return 1
        }
        if [[ "$policy" != off ]]; then
            # The SDK child can finish startup after the HTTP listener.
            local attempt
            for attempt in 1 2 3; do
                timeout -k 2s 20s "$PYTHON_BIN" "$INSTALL_DIR/clients/lan/check_mcp.py" \
                    --url "http://127.0.0.1:$WEB_PORT/mcp" \
                    --policy "$INSTALL_DIR/data/mcp/control.sqlite" && break
                (( attempt < 3 )) || return 1
                sleep 2
            done
        fi
    fi
    pass "Web recovery checks passed after $phase"
)

cleanup() {
    local exit_code=$?
    set +e
    local safe=1 rolled_back=0
    if (( exit_code != 0 && RESTORE_MUTATED == 1 && RESTORE_SUCCEEDED == 0 )); then
        if (( SERVICES_RESTARTED == 1 )); then
            stop_previous_services || safe=0
        fi
        if (( safe )); then
            (trap - EXIT; set -e; rollback_current_state)
            safe=$(( $? == 0 ))
            rolled_back=$safe
        fi
    fi
    if (( RESTORE_SUCCEEDED == 0 )); then
        if (( safe )); then
            start_previous_services || safe=0
        fi
        if (( safe && rolled_back )) && was_previously_active stratscorer-web; then
            check_web_recovery rollback || safe=0
        fi
        if (( safe )); then
            exec 9<&-
            start_previous_timers || warn "Check scheduled tasks manually"
        else
            warn "Run journalctl -u stratscorer-web and deployment/health-check.sh. Keep timers stopped until verified."
            warn "Recovery incomplete. Check services and emergency snapshot before restarting timers: $ROLLBACK_DIR"
        fi
    fi
    [[ -n "$LOCK_DIR" && -d "$LOCK_DIR" ]] && rmdir -- "$LOCK_DIR" 2>/dev/null
    [[ -n "$DECRYPTED_ROOT" && -d "$DECRYPTED_ROOT" ]] && rm -rf -- "$DECRYPTED_ROOT"
    if (( exit_code != 0 )); then
        printf '\nRESTORE RESULT: FAIL\n' >&2
    fi
    exit "$exit_code"
}
trap cleanup EXIT

while (( $# > 0 )); do
    case "$1" in
        --yes) CONFIRMED=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --database-only) RESTORE_FILES=0; shift ;;
        --files-only) RESTORE_DATABASE=0; shift ;;
        --install-dir)
            (( $# >= 2 )) || fail "--install-dir requires a directory"
            INSTALL_DIR="$2"; shift 2 ;;
        --user-data-dir)
            (( $# >= 2 )) || fail "--user-data-dir requires a directory"
            USER_DATA_DIR="$2"; shift 2 ;;
        --no-service-control) CONTROL_SERVICES=0; shift ;;
        -h|--help) usage; exit 0 ;;
        --*) fail "Unknown argument: $1" ;;
        *)
            [[ -z "$BACKUP_PATH" ]] || fail "Only one backup may be specified"
            BACKUP_PATH="$1"; shift ;;
    esac
done

[[ -n "$BACKUP_PATH" ]] || fail "Specify the backup directory or encrypted bundle"
(( RESTORE_DATABASE == 1 || RESTORE_FILES == 1 )) || fail "Nothing selected for restore"
[[ "$INSTALL_DIR" = /* && "$USER_DATA_DIR" = /* ]] || fail "Restore directories must be absolute"
[[ -d "$INSTALL_DIR" ]] || fail "Install directory not found: $INSTALL_DIR"
[[ -d "$USER_DATA_DIR" ]] || fail "User-data directory not found: $USER_DATA_DIR"
INSTALL_DIR="$(cd -- "$INSTALL_DIR" && pwd -P)"
USER_DATA_DIR="$(cd -- "$USER_DATA_DIR" && pwd -P)"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
BACKUP_SCRIPT="$SCRIPT_DIR/backup.sh"
MANIFEST_TOOL="$SCRIPT_DIR/backup_manifest.py"
PYTHON_BIN="$INSTALL_DIR/.venv/bin/python"
[[ -x "$PYTHON_BIN" ]] || PYTHON_BIN="$(command -v python3 || true)"
[[ -n "$PYTHON_BIN" ]] || fail "Python 3 is required"

if [[ -f "$BACKUP_PATH" && "$BACKUP_PATH" == *.gpg ]]; then
    command -v gpg >/dev/null 2>&1 || fail "gpg is required to decrypt this backup"
    command -v mktemp >/dev/null 2>&1 || fail "mktemp is required"
    if [[ -f "$BACKUP_PATH.sha256" ]]; then
        (cd -- "$(dirname -- "$BACKUP_PATH")" && sha256sum -c "$(basename -- "$BACKUP_PATH.sha256")")
    fi
    DECRYPTED_ROOT="$(mktemp -d)"
    log "Decrypting recovery bundle into protected temporary storage"
    decrypted_archive="$DECRYPTED_ROOT/recovery.tar.gz"
    gpg --batch --output "$decrypted_archive" --decrypt "$BACKUP_PATH"
    encrypted_member_count=0
    while IFS= read -r encrypted_member; do
        ((encrypted_member_count += 1))
        [[ -n "$encrypted_member" && "$encrypted_member" != /* ]] || \
            fail "Encrypted bundle contains an unsafe path"
        [[ "$encrypted_member" != ".." && "$encrypted_member" != ../* && \
            "$encrypted_member" != *"/../"* && "$encrypted_member" != *"/.." ]] || \
            fail "Encrypted bundle contains path traversal: $encrypted_member"
        top_level="${encrypted_member%%/*}"
        [[ "$top_level" == stratscorer-* ]] || \
            fail "Encrypted bundle contains an unexpected top-level path: $encrypted_member"
    done < <(tar -tzf "$decrypted_archive")
    (( encrypted_member_count > 0 )) || fail "Encrypted bundle is empty"
    if tar -tvzf "$decrypted_archive" | \
        awk 'substr($1,1,1) == "l" || substr($1,1,1) == "h" {found=1} END {exit !found}'; then
        fail "Encrypted bundle contains symbolic or hard links"
    fi
    tar -xzf "$decrypted_archive" -C "$DECRYPTED_ROOT"
    decrypted_count=0
    decrypted_backup=""
    while IFS= read -r candidate; do
        decrypted_backup="$candidate"
        ((decrypted_count += 1))
    done < <(find "$DECRYPTED_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'stratscorer-*')
    (( decrypted_count == 1 )) || fail "Encrypted bundle must contain exactly one StratScorer backup"
    BACKUP_PATH="$decrypted_backup"
fi

[[ -d "$BACKUP_PATH" ]] || fail "Backup directory not found: $BACKUP_PATH"
BACKUP_PATH="$(cd -- "$BACKUP_PATH" && pwd -P)"
for command_name in sqlite3 tar sha256sum grep awk cp mv rm cmp; do
    command -v "$command_name" >/dev/null 2>&1 || fail "Required command not found: $command_name"
done
if (( CONTROL_SERVICES == 1 && DRY_RUN == 0 )); then
    command -v systemctl >/dev/null 2>&1 || fail "systemctl is required for production restore"
fi

log "Running the complete backup verification gate"
bash "$BACKUP_SCRIPT" verify "$BACKUP_PATH" --install-dir "$INSTALL_DIR" --user-data-dir "$USER_DATA_DIR"

log "Validating archive paths and link types"
install_prefix="${INSTALL_DIR#/}"
user_data_prefix="${USER_DATA_DIR#/}"
archive_count=0
while IFS= read -r archive_entry; do
    ((archive_count += 1))
    [[ -n "$archive_entry" && "$archive_entry" != /* ]] || fail "Unsafe archive path: $archive_entry"
    [[ "$archive_entry" != ".." && "$archive_entry" != ../* && \
        "$archive_entry" != *"/../"* && "$archive_entry" != *"/.." ]] || \
        fail "Archive contains path traversal: $archive_entry"
    if [[ "$archive_entry" != "$install_prefix"/* && "$archive_entry" != "$user_data_prefix"/* ]]; then
        fail "Archive path is outside configured restore roots: $archive_entry"
    fi
    archive_candidate="${archive_entry%/}"
    archive_covered=0
    if (( ${#ARCHIVE_TARGETS[@]} > 0 )); then
        for archive_target in "${ARCHIVE_TARGETS[@]}"; do
            if [[ "$archive_candidate" == "$archive_target" || "$archive_candidate" == "$archive_target"/* ]]; then
                archive_covered=1
                break
            fi
        done
    fi
    if (( archive_covered == 0 )); then
        ARCHIVE_TARGETS+=("$archive_candidate")
    fi
done < "$BACKUP_PATH/FILE-LIST.txt"
(( archive_count > 0 )) || fail "Archive contains no entries"
if tar -tvzf "$BACKUP_PATH/files.tar.gz" | \
    awk 'substr($1,1,1) == "l" || substr($1,1,1) == "h" {found=1} END {exit !found}'; then
    fail "Archive contains symbolic or hard links"
fi
pass "Archive contains $archive_count safe entries"

backtest_count=$(sqlite3 "$BACKUP_PATH/stratscorer.db" "SELECT COUNT(*) FROM backtests;")
trade_count=$(sqlite3 "$BACKUP_PATH/stratscorer.db" \
    "SELECT CASE WHEN EXISTS (SELECT 1 FROM sqlite_master WHERE type='table' AND name='trades') THEN (SELECT COUNT(*) FROM trades) ELSE 0 END;")
selection="database and files"
(( RESTORE_FILES == 0 )) && selection="database only"
(( RESTORE_DATABASE == 0 )) && selection="files only"

if (( RESTORE_FILES == 1 )); then
    "$PYTHON_BIN" - "$BACKUP_PATH/FILE-LIST.txt" "$INSTALL_DIR/trade_data_jsons" \
        "$INSTALL_DIR/strategy_and_config_files" "$USER_DATA_DIR/strategies" \
        "$USER_DATA_DIR/backtest_results" <<'PY'
import os
import sys

with open(sys.argv[1], "rb") as inventory:
    entries = {line.rstrip(b"\n") for line in inventory}


def unreadable(error):
    if isinstance(error, FileNotFoundError):
        return
    raise SystemExit("Cannot inventory restore target. Check permissions.")


for root in sys.argv[2:]:
    if os.path.islink(root):
        raise SystemExit("Refusing symbolic link as restore directory")
    extra = sum(
        os.fsencode(os.path.join(directory, name).lstrip("/")) not in entries
        for directory, _, files in os.walk(root, onerror=unreadable)
        for name in files
    )
    print(f"Files outside backup ({os.path.basename(root)}): {extra}")
PY
    warn "Additional strategies and results can remain on disk. Review files outside the backup before running strategies or creating another backup."
fi

if (( DRY_RUN == 1 )); then
    printf '\nRESTORE DRY RUN: PASS\n'
    printf 'Backup: %s\n' "$BACKUP_PATH"
    printf 'Selection: %s\n' "$selection"
    printf 'Would restore: %s backtests, %s trades, %s archive entries\n' \
        "$backtest_count" "$trade_count" "$archive_count"
    printf 'No production files or services were changed.\n'
    exit 0
fi

(( CONFIRMED == 1 )) || fail "Restore overwrites production; rerun with --yes after --dry-run passes"
if (( CONTROL_SERVICES == 1 )); then
    (( EUID == 0 )) || fail "Production restore must run as root"
else
    warn "Service control is disabled; this is intended only for isolated testing"
fi

mkdir -p -- "$INSTALL_DIR/backups" "$INSTALL_DIR/data"
command -v flock >/dev/null || fail "flock (util-linux) is required"
exec 9<"$INSTALL_DIR"
flock -n 9 || fail "Another backup or restore is running"
lock_path="$INSTALL_DIR/backups/.stratscorer-restore.lock"
mkdir -m 700 -- "$lock_path" 2>/dev/null || fail "Another restore is running or a stale lock exists"
LOCK_DIR="$lock_path"

if (( CONTROL_SERVICES == 1 )); then
    local_service=""
    for local_service in stratscorer-reconciler.timer stratscorer-backup.timer \
                         stratscorer-web stratscorer-worker stratscorer-redis; do
        state=$(systemctl show -p ActiveState --value "$local_service")
        case "$state" in
            active) SERVICES_PREVIOUSLY_ACTIVE+=" $local_service" ;;
            inactive|failed) ;;
            *) fail "Cannot restore while $local_service is in state $state" ;;
        esac
    done
    log "Stopping active StratScorer services"
    for local_service in stratscorer-reconciler.timer stratscorer-backup.timer; do
        was_previously_active "$local_service" && systemctl stop "$local_service"
    done
    # Drain a running reconciliation and never interrupt a backup in progress.
    backup_state=$(systemctl show -p ActiveState --value stratscorer-backup.service)
    if [[ "$backup_state" != inactive && "$backup_state" != failed ]]; then
        fail "Wait for the running backup to finish before restoring"
    fi
    reconciler_state=$(systemctl show -p ActiveState --value stratscorer-reconciler.service)
    if [[ "$reconciler_state" != inactive && "$reconciler_state" != failed ]]; then
        systemctl stop stratscorer-reconciler.service
    fi
    stop_previous_services
    pass "Production services are stopped"
    if was_previously_active stratscorer-web; then
        ORIGINAL_MCP_POLICY=$(mcp_policy) || fail "Cannot determine pre-restore MCP policy"
    fi
fi

ROLLBACK_DIR="$INSTALL_DIR/backups/pre-restore-$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 -- "$ROLLBACK_DIR"
log "Creating emergency pre-restore rollback snapshot"
if [[ -f "$INSTALL_DIR/data/stratscorer.db" ]]; then
    ORIGINAL_DB_PRESENT=1
    for current_db_file in "$INSTALL_DIR/data/stratscorer.db" \
        "$INSTALL_DIR/data/stratscorer.db-wal" "$INSTALL_DIR/data/stratscorer.db-shm"; do
        [[ -f "$current_db_file" ]] && cp -p -- "$current_db_file" "$ROLLBACK_DIR/"
    done
fi

if (( RESTORE_FILES == 1 )); then
    store="$INSTALL_DIR/data/mcp"
    if ! grep -qx "MCP recovery: snapshot" "$BACKUP_PATH/REPORT.txt"; then
        ARCHIVE_TARGETS+=("${store#/}")
    fi
    rollback_sources=()
    for current_path in "${ARCHIVE_TARGETS[@]}"; do
        [[ -e "/$current_path" ]] && rollback_sources+=("$current_path")
    done
    if (( ${#rollback_sources[@]} > 0 )); then
        tar -czf "$ROLLBACK_DIR/current-files.tar.gz" -C / -- "${rollback_sources[@]}"
    fi
fi
pass "Emergency rollback snapshot saved at $ROLLBACK_DIR"

RESTORE_MUTATED=1
if (( RESTORE_FILES == 1 )); then
    log "Restoring results, strategies, configuration, deployment, and report code"
    [[ ! -L "$store" ]] || fail "Unsafe MCP store"
    rm -rf -- "$store"
    tar -xzf "$BACKUP_PATH/files.tar.gz" -C /
    if grep -Fxq "$install_prefix/data/discord.json" "$BACKUP_PATH/FILE-LIST.txt"; then
        chmod 600 "$INSTALL_DIR/data/discord.json"
        if (( EUID == 0 )) && id "$SERVICE_USER" >/dev/null 2>&1; then
            chown "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR/data/discord.json"
        fi
    fi
    if [[ -f "$INSTALL_DIR/mcp_web.py" || -f "$store/control.sqlite" ]]; then
        mkdir -p "$store"
        chmod 700 "$store"
        if [[ -f "$store/control.sqlite" ]]; then
            sqlite3 "$store/control.sqlite" "UPDATE proposals SET state='rejected', payload=NULL WHERE state IN ('pending','executing');"
        fi
        sqlite3 "$store/control.sqlite" "CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT OR REPLACE INTO settings VALUES ('enabled','false'),('writes','false'),('source','false');
            DELETE FROM settings WHERE key='heartbeat';"
        if (( EUID == 0 )) && id "$SERVICE_USER" >/dev/null 2>&1; then
            chown -R "$SERVICE_USER:$SERVICE_USER" "$store"
        fi
        warn "MCP disabled after recovery. Review grants before re-enabling."
    fi
fi

if (( RESTORE_DATABASE == 1 )); then
    log "Replacing the production database atomically"
    DB_FILE="$INSTALL_DIR/data/stratscorer.db"
    DB_TEMP="$INSTALL_DIR/data/.stratscorer.db.restore"
    cp -- "$BACKUP_PATH/stratscorer.db" "$DB_TEMP"
    chmod 660 "$DB_TEMP"
    if (( EUID == 0 )) && id "$SERVICE_USER" >/dev/null 2>&1; then
        chown "$SERVICE_USER:$SERVICE_USER" "$DB_TEMP"
    fi
    rm -f -- "$DB_FILE-wal" "$DB_FILE-shm"
    mv -- "$DB_TEMP" "$DB_FILE"
    integrity=$(sqlite3 "$DB_FILE" "PRAGMA integrity_check;")
    [[ "$integrity" == "ok" ]] || fail "Restored database failed integrity_check"
    foreign_violations=$(sqlite3 "$DB_FILE" "PRAGMA foreign_key_check;")
    [[ -z "$foreign_violations" ]] || fail "Restored database failed foreign_key_check"
    pass "Restored database integrity and foreign-key checks passed"
fi

incomplete=0
if (( RESTORE_FILES == 1 )); then
    if [[ -f "$INSTALL_DIR/analysis_service.py" ]]; then
        [[ -s "$INSTALL_DIR/prompts/strategy_review.md" ]] || fail "Missing restored AI review prompt"
        if ! grep -Fxq "$install_prefix/data/BTC_USDT-1d.feather" "$BACKUP_PATH/FILE-LIST.txt" &&
           ! grep -Fxq "$install_prefix/btc-data/BTC_USDT-1d.feather" "$BACKUP_PATH/FILE-LIST.txt"; then
            warn "BTC data absent from backup. Download the benchmark from Administration."
            incomplete=1
        fi
    fi
    for asset in prompts/strategy_review.md data/BTC_USDT-1d.feather btc-data/BTC_USDT-1d.feather; do
        if grep -Fxq "$install_prefix/$asset" "$BACKUP_PATH/FILE-LIST.txt"; then
            [[ -s "$INSTALL_DIR/$asset" ]] || fail "Missing restored $asset"
            tar -xOzf "$BACKUP_PATH/files.tar.gz" "$install_prefix/$asset" |
                cmp - "$INSTALL_DIR/$asset" || fail "Restored $asset differs from backup"
        fi
    done
    if [[ -f "$INSTALL_DIR/mcp_web.py" ]]; then
        if [[ ! -x "$INSTALL_DIR/.venv-mcp/bin/python" ]] ||
           ! runuser -u "$SERVICE_USER" -- "$INSTALL_DIR/.venv-mcp/bin/python" -I -B -c 'import mcp.server.fastmcp, uvicorn'; then
            warn "MCP SDK unavailable. Rebuild with deployment/prepare-mcp.sh before activation."
            incomplete=1
        fi
    fi
fi

log "Reconciling restored artifacts against backup row hashes"
"$PYTHON_BIN" "$MANIFEST_TOOL" verify-restored-files --manifest "$BACKUP_PATH/MANIFEST.json"

if (( CONTROL_SERVICES == 1 )); then
    log "Restarting services that were active before restore"
    SERVICES_RESTARTED=1
    start_previous_services
    pass "Production services restarted successfully"

    if was_previously_active stratscorer-web; then
        check_web_recovery restore
    fi
fi

RESTORE_SUCCEEDED=1
exec 9<&-
start_previous_timers || fail "Data restored but timer restart failed. Check scheduled tasks."
[[ -n "$LOCK_DIR" && -d "$LOCK_DIR" ]] && rmdir -- "$LOCK_DIR"
LOCK_DIR=""
if (( incomplete )); then
    printf '\nRESTORE RESULT: INCOMPLETE (files restored, runtime setup required)\n'
else
    printf '\nRESTORE RESULT: PASS\n'
fi
printf 'Backup restored: %s\n' "$BACKUP_PATH"
printf 'Selection: %s\n' "$selection"
printf 'Database snapshot: %s backtests, %s trades\n' "$backtest_count" "$trade_count"
printf 'Artifact reconciliation: PASS\n'
printf 'Emergency rollback snapshot retained: %s\n' "$ROLLBACK_DIR"
