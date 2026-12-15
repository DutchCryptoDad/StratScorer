#!/usr/bin/env bash
# Create, list, verify, monitor, replicate, and retain StratScorer backups.

set -Eeuo pipefail
umask 077

ACTION="create"
INSTALL_DIR="${STRATSCORER_INSTALL_DIR:-/opt/ss26}"
USER_DATA_DIR="${STRATSCORER_USER_DATA_DIR:-/opt/user_data}"
BACKUP_DIR="${STRATSCORER_BACKUP_DIR:-$INSTALL_DIR/backups}"
REPLICATE_TO="${STRATSCORER_BACKUP_REPLICATE_TO:-}"
ALERT_COMMAND="${STRATSCORER_BACKUP_ALERT_COMMAND:-}"
ENCRYPT_RECIPIENT="${STRATSCORER_BACKUP_GPG_RECIPIENT:-}"
RETENTION_DAYS="${STRATSCORER_BACKUP_RETENTION_DAYS:-}"
CONFIRMED=0
TARGET_BACKUP=""
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_NAME="stratscorer-$TIMESTAMP"
STAGING_DIR=""
LOCK_DIR=""
BACKUP_STARTED=0
BACKUP_PUBLISHED=0

usage() {
    cat <<'EOF'
Usage:
  backup.sh [create] [OPTIONS]
  backup.sh list|status [--destination DIR]
  backup.sh verify BACKUP_DIRECTORY
  backup.sh prune --destination DIR --retention-days DAYS --yes

Create options:
  --destination DIR          Primary backup directory
  --replicate-to DIR         Copy and re-verify on another mounted filesystem
  --retention-days DAYS      Delete completed backups older than DAYS after success
  --encrypt-recipient ID     Create a GPG-encrypted bundle for off-host storage
  --install-dir DIR          Override /opt/ss26
  --user-data-dir DIR        Override /opt/user_data

Examples:
  sudo backup.sh --destination /mnt/backup-disk/stratscorer
  sudo backup.sh list --destination /mnt/backup-disk/stratscorer
  sudo backup.sh verify /mnt/backup-disk/stratscorer/stratscorer-TIMESTAMP
  sudo backup.sh status --destination /mnt/backup-disk/stratscorer
EOF
}

log() { printf '[INFO] %s\n' "$*"; }
pass() { printf '[PASS] %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
fail() { printf '[FAIL] %s\n' "$*" >&2; exit 1; }

write_status() {
    local result="$1"
    local message="$2"
    [[ -d "$BACKUP_DIR" ]] || return 0
    local temporary="$BACKUP_DIR/.LAST-STATUS.partial"
    {
        printf 'result=%s\n' "$result"
        printf 'timestamp_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf 'backup_name=%s\n' "$BACKUP_NAME"
        printf 'message=%s\n' "$message"
    } > "$temporary"
    mv -- "$temporary" "$BACKUP_DIR/LAST-STATUS"
}

cleanup() {
    local exit_code=$?
    set +e
    if (( exit_code != 0 )) && [[ -n "$STAGING_DIR" && -d "$STAGING_DIR" ]]; then
        rm -rf -- "$STAGING_DIR"
    fi
    if [[ -n "$LOCK_DIR" && -d "$LOCK_DIR" ]]; then
        rmdir -- "$LOCK_DIR" 2>/dev/null || true
    fi
    if (( exit_code != 0 && BACKUP_STARTED == 1 )); then
        write_status "FAIL" "backup command exited with status $exit_code"
        if [[ -n "$ALERT_COMMAND" ]]; then
            STRATSCORER_BACKUP_RESULT=FAIL \
            STRATSCORER_BACKUP_NAME="$BACKUP_NAME" \
            STRATSCORER_BACKUP_DESTINATION="$BACKUP_DIR" \
                bash -c "$ALERT_COMMAND" || true
        fi
        if (( BACKUP_PUBLISHED == 1 )); then
            printf '\nBACKUP RESULT: FAIL (primary backup exists, but a post-backup step failed)\n' >&2
        else
            printf '\nBACKUP RESULT: FAIL (no completed backup was published)\n' >&2
        fi
    fi
    exit "$exit_code"
}
trap cleanup EXIT

if (( $# > 0 )); then
    case "$1" in
        create|list|verify|status|prune)
            ACTION="$1"
            shift
            ;;
    esac
fi

while (( $# > 0 )); do
    case "$1" in
        --destination)
            (( $# >= 2 )) || fail "--destination requires a directory"
            BACKUP_DIR="$2"
            shift 2
            ;;
        --install-dir)
            (( $# >= 2 )) || fail "--install-dir requires a directory"
            INSTALL_DIR="$2"
            shift 2
            ;;
        --user-data-dir)
            (( $# >= 2 )) || fail "--user-data-dir requires a directory"
            USER_DATA_DIR="$2"
            shift 2
            ;;
        --replicate-to)
            (( $# >= 2 )) || fail "--replicate-to requires a directory"
            REPLICATE_TO="$2"
            shift 2
            ;;
        --retention-days)
            (( $# >= 2 )) || fail "--retention-days requires a number"
            RETENTION_DAYS="$2"
            shift 2
            ;;
        --encrypt-recipient)
            (( $# >= 2 )) || fail "--encrypt-recipient requires a GPG recipient"
            ENCRYPT_RECIPIENT="$2"
            shift 2
            ;;
        --yes)
            CONFIRMED=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --*)
            fail "Unknown argument: $1"
            ;;
        *)
            [[ -z "$TARGET_BACKUP" ]] || fail "Unexpected argument: $1"
            TARGET_BACKUP="$1"
            shift
            ;;
    esac
done

[[ "$BACKUP_DIR" = /* ]] || fail "Backup destination must be an absolute path"
[[ "$BACKUP_DIR" != "/" ]] || fail "Refusing to use the filesystem root as backup destination"
if [[ -n "$RETENTION_DAYS" ]]; then
    [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]] || fail "Retention days must be a non-negative integer"
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
MANIFEST_TOOL="$SCRIPT_DIR/backup_manifest.py"

select_python() {
    if [[ -x "$INSTALL_DIR/.venv/bin/python" ]]; then
        PYTHON_BIN="$INSTALL_DIR/.venv/bin/python"
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3)"
    else
        fail "Python 3 is required"
    fi
}

verify_backup() {
    local backup_path="$1"
    [[ -d "$backup_path" ]] || fail "Backup directory not found: $backup_path"
    backup_path="$(cd -- "$backup_path" && pwd -P)"
    local required=(stratscorer.db files.tar.gz FILE-LIST.txt MANIFEST.json REPORT.txt COMPLETE SHA256SUMS)
    local required_file
    for required_file in "${required[@]}"; do
        [[ -s "$backup_path/$required_file" ]] || fail "Backup component missing or empty: $required_file"
    done

    local checksum_lines
    checksum_lines=$(wc -l < "$backup_path/SHA256SUMS" | tr -d ' ')
    [[ "$checksum_lines" == "6" ]] || fail "SHA256SUMS must contain exactly six entries"
    for required_file in stratscorer.db files.tar.gz FILE-LIST.txt MANIFEST.json REPORT.txt COMPLETE; do
        grep -Eq "^[[:xdigit:]]{64}  ${required_file}$" "$backup_path/SHA256SUMS" || \
            fail "Unexpected or missing checksum entry: $required_file"
    done

    log "Verifying checksums in $backup_path"
    (cd "$backup_path" && sha256sum -c SHA256SUMS)
    local verify_file_list
    verify_file_list=$(mktemp)
    tar -tzf "$backup_path/files.tar.gz" > "$verify_file_list"
    cmp -s "$verify_file_list" "$backup_path/FILE-LIST.txt" || {
        rm -f -- "$verify_file_list"
        fail "Archive member list differs from FILE-LIST.txt"
    }
    rm -f -- "$verify_file_list"
    if grep -Fxq "${INSTALL_DIR#/}/analysis_service.py" "$backup_path/FILE-LIST.txt"; then
        tar -xOzf "$backup_path/files.tar.gz" "${INSTALL_DIR#/}/prompts/strategy_review.md" |
            grep '[^[:space:]]' >/dev/null || fail "Missing AI review prompt in backup"
    fi
    if grep -Eq '^MCP recovery: (uninitialized|snapshot)$' "$backup_path/REPORT.txt"; then
        grep -Fxq "${INSTALL_DIR#/}/requirements-mcp.txt" "$backup_path/FILE-LIST.txt" || fail "Missing MCP requirements"
        tar -xOzf "$backup_path/files.tar.gz" "${INSTALL_DIR#/}/requirements-mcp.txt" | grep . >/dev/null || fail "Empty MCP requirements"
    fi
    if grep -qx 'MCP recovery: snapshot' "$backup_path/REPORT.txt"; then
        local copy
        copy=$(mktemp)
        if ! tar -xOzf "$backup_path/files.tar.gz" "${INSTALL_DIR#/}/data/mcp/control.sqlite" >"$copy" ||
           [[ $(sqlite3 -readonly "$copy" "PRAGMA integrity_check; SELECT COUNT(*) FROM settings WHERE key='enabled' AND value IN ('true','false'); SELECT COUNT(*) FROM proposals WHERE 0;") != $'ok\n1\n0' ]]; then
            rm -f -- "$copy"
            fail "Invalid MCP control snapshot"
        fi
        rm -f -- "$copy"
    fi

    select_python
    "$PYTHON_BIN" "$MANIFEST_TOOL" verify \
        --database "$backup_path/stratscorer.db" \
        --manifest "$backup_path/MANIFEST.json" \
        --archive-list "$backup_path/FILE-LIST.txt"
    pass "Backup verification completed"
}

latest_completed_backup() {
    local path
    local latest=""
    while IFS= read -r path; do
        [[ -s "$path/COMPLETE" && -s "$path/SHA256SUMS" ]] && latest="$path"
    done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'stratscorer-*' | sort)
    [[ -n "$latest" ]] || fail "No completed backup found in $BACKUP_DIR"
    printf '%s\n' "$latest"
}

list_backups() {
    mkdir -p -- "$BACKUP_DIR"
    printf 'BACKUP\tSTATE\tSIZE\n'
    local found=0
    local path
    while IFS= read -r path; do
        found=1
        local state="INCOMPLETE"
        [[ -s "$path/COMPLETE" && -s "$path/SHA256SUMS" ]] && state="COMPLETE"
        printf '%s\t%s\t%s\n' "$(basename -- "$path")" "$state" "$(du -sh "$path" | awk '{print $1}')"
    done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'stratscorer-*' | sort)
    (( found == 1 )) || printf '(none)\n'
}

show_status() {
    mkdir -p -- "$BACKUP_DIR"
    if [[ -s "$BACKUP_DIR/LAST-STATUS" ]]; then
        printf '%s\n' 'Last attempt:'
        sed 's/^/  /' "$BACKUP_DIR/LAST-STATUS"
    else
        printf 'Last attempt: unknown (no LAST-STATUS file)\n'
    fi
    local latest
    latest=$(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name 'stratscorer-*' | sort | tail -n 1)
    if [[ -n "$latest" ]]; then
        select_python
        "$PYTHON_BIN" - "$latest" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

path = Path(sys.argv[1])
manifest = json.loads((path / "MANIFEST.json").read_text())
created = datetime.fromisoformat(manifest["created_utc"])
age = datetime.now(timezone.utc) - created
print(f"Latest completed backup: {path}")
print(f"Age hours: {age.total_seconds() / 3600:.2f}")
print(f"Verification status: {manifest['status']}")
print(f"Backtest rows: {manifest['database']['table_counts'].get('backtests', 0)}")
print(f"Artifact references: {manifest['artifact_reconciliation']['references']}")
PY
    else
        printf 'Latest completed backup: none\n'
    fi
    df -h "$BACKUP_DIR" | awk 'NR == 1 || NR == 2 {print}'
}

prune_backups() {
    [[ -n "$RETENTION_DAYS" ]] || fail "prune requires --retention-days DAYS"
    if [[ "$ACTION" == "prune" && "$CONFIRMED" != "1" ]]; then
        fail "prune deletes old completed backups; re-run with --yes"
    fi
    local removed=0
    local path
    while IFS= read -r -d '' path; do
        [[ -s "$path/COMPLETE" ]] || continue
        log "Removing completed backup older than $RETENTION_DAYS days: $path"
        rm -rf -- "$path"
        ((removed += 1))
    done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d \
        -name 'stratscorer-*' -mtime "+$RETENTION_DAYS" -print0)
    while IFS= read -r -d '' path; do
        log "Removing encrypted bundle older than $RETENTION_DAYS days: $path"
        rm -f -- "$path" "$path.sha256"
        ((removed += 1))
    done < <(find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type f \
        -name 'stratscorer-*.tar.gz.gpg' -mtime "+$RETENTION_DAYS" -print0)
    printf 'Retention cleanup removed %s completed backup(s).\n' "$removed"
}

case "$ACTION" in
    list)
        list_backups
        exit 0
        ;;
    status)
        show_status
        exit 0
        ;;
    verify)
        [[ -n "$TARGET_BACKUP" ]] || fail "verify requires a backup directory"
        if [[ "$TARGET_BACKUP" == "latest" ]]; then
            TARGET_BACKUP="$(latest_completed_backup)"
        fi
        verify_backup "$TARGET_BACKUP"
        exit 0
        ;;
    prune)
        mkdir -p -- "$BACKUP_DIR"
        BACKUP_DIR="$(cd -- "$BACKUP_DIR" && pwd -P)"
        prune_backups
        exit 0
        ;;
esac

[[ "$INSTALL_DIR" = /* ]] || fail "Install directory must be an absolute path"
[[ "$USER_DATA_DIR" = /* ]] || fail "User-data directory must be an absolute path"
[[ -d "$INSTALL_DIR" ]] || fail "Install directory not found: $INSTALL_DIR"
[[ -d "$USER_DATA_DIR" ]] || fail "User-data directory not found: $USER_DATA_DIR"
INSTALL_DIR="$(cd -- "$INSTALL_DIR" && pwd -P)"
USER_DATA_DIR="$(cd -- "$USER_DATA_DIR" && pwd -P)"

command -v flock >/dev/null || fail "flock (util-linux) is required"
exec 9<"$INSTALL_DIR"
flock -n 9 || fail "Another backup or restore is running"
mkdir -p -- "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
BACKUP_DIR="$(cd -- "$BACKUP_DIR" && pwd -P)"
lock_path="$BACKUP_DIR/.stratscorer-backup.lock"
mkdir -m 700 -- "$lock_path" 2>/dev/null || \
    fail "Another backup is running, or a stale lock exists: $lock_path"
LOCK_DIR="$lock_path"
BACKUP_STARTED=1

for command_name in sqlite3 tar sha256sum find du df grep cmp mktemp; do
    command -v "$command_name" >/dev/null 2>&1 || fail "Required command not found: $command_name"
done
[[ -x "$MANIFEST_TOOL" || -f "$MANIFEST_TOOL" ]] || fail "Manifest helper not found: $MANIFEST_TOOL"
select_python

DB_FILE="$INSTALL_DIR/data/stratscorer.db"
RESULTS_DIR="$INSTALL_DIR/trade_data_jsons"
ARCHIVE_DIR="$INSTALL_DIR/strategy_and_config_files"
STRATEGIES_DIR="$USER_DATA_DIR/strategies"

required_paths=(
    "$DB_FILE" "$RESULTS_DIR" "$ARCHIVE_DIR" "$STRATEGIES_DIR"
    "$INSTALL_DIR/app.py" "$INSTALL_DIR/tasks.py" "$INSTALL_DIR/main.py"
    "$INSTALL_DIR/database.py" "$INSTALL_DIR/scoring.py" "$INSTALL_DIR/validation.py"
    "$INSTALL_DIR/report_export.py" "$INSTALL_DIR/requirements.txt" "$INSTALL_DIR/CONFIG.py"
    "$INSTALL_DIR/scoring_config_v1.json"
    "$INSTALL_DIR/migrations" "$INSTALL_DIR/deployment" "$INSTALL_DIR/templates" "$INSTALL_DIR/static"
)
for required_path in "${required_paths[@]}"; do
    [[ -e "$required_path" ]] || fail "Required backup source not found: $required_path"
done
[[ -s "$DB_FILE" ]] || fail "Database is empty: $DB_FILE"
if [[ -f "$INSTALL_DIR/analysis_service.py" ]]; then
    [[ -s "$INSTALL_DIR/prompts/strategy_review.md" ]] || fail "Missing AI review prompt"
fi


FINAL_DIR="$BACKUP_DIR/$BACKUP_NAME"
STAGING_DIR="$BACKUP_DIR/.$BACKUP_NAME.partial"
[[ ! -e "$FINAL_DIR" && ! -e "$STAGING_DIR" ]] || fail "Backup name collision: $BACKUP_NAME"
mkdir -m 700 -- "$STAGING_DIR"

archive_sources=(
    "$RESULTS_DIR" "$ARCHIVE_DIR" "$STRATEGIES_DIR"
    "$INSTALL_DIR/requirements.txt"
    "$INSTALL_DIR/migrations" "$INSTALL_DIR/deployment" "$INSTALL_DIR/templates" "$INSTALL_DIR/static"
)
shopt -s nullglob
for source_file in "$INSTALL_DIR"/*.py "$INSTALL_DIR"/*.json; do
    archive_sources+=("$source_file")
done
shopt -u nullglob
for optional_path in \
    "$INSTALL_DIR/.env" "$INSTALL_DIR/data/CONFIG.local.py" "$INSTALL_DIR/data/backtest-settings.json" "$INSTALL_DIR/data/discord.json" \
    "$INSTALL_DIR/data/BTC_USDT-1d.feather" \
    "$INSTALL_DIR/prompts" "$INSTALL_DIR/btc-data" "$INSTALL_DIR/clients" "$INSTALL_DIR/requirements-mcp.txt" \
    "$INSTALL_DIR/calibration" "$INSTALL_DIR/docs" \
    "$USER_DATA_DIR/backtest_results"; do
    [[ -e "$optional_path" ]] && archive_sources+=("$optional_path")
done
shopt -s nullglob
spot_configs=("$USER_DATA_DIR"/spot*.json)
futures_configs=("$USER_DATA_DIR"/futures*.json)
shopt -u nullglob
(( ${#spot_configs[@]} > 0 )) || fail "No spot Freqtrade configuration found under $USER_DATA_DIR"
(( ${#futures_configs[@]} > 0 )) || fail "No futures Freqtrade configuration found under $USER_DATA_DIR"
for config_file in "${spot_configs[@]}" "${futures_configs[@]}"; do
    archive_sources+=("$config_file")
done

mcp_state=legacy
extra_args=()
if [[ -f "$INSTALL_DIR/mcp_web.py" ]]; then
    [[ -s "$INSTALL_DIR/requirements-mcp.txt" ]] || fail "Missing MCP requirements"
    mcp_state=uninitialized
fi
store="$INSTALL_DIR/data/mcp"
if [[ -e "$store" || -L "$store" ]]; then
    [[ -s "$store/control.sqlite" && -s "$INSTALL_DIR/requirements-mcp.txt" ]] || fail "Incomplete MCP store"
    [[ -z $(find "$store" ! -type d ! -type f -print -quit) ]] || fail "Unsafe MCP store"
    snapshot="$STAGING_DIR/snapshot"
    target="$snapshot/${store#/}"
    mkdir -p -m 700 "$target"
    sqlite3 -readonly "$store/control.sqlite" ".timeout 10000" ".backup '$target/control.sqlite'"
    if [[ -d "$store/uploads" ]]; then
        cp -a -- "$store/uploads" "$target/"
    fi
    extra_args=(-C "$snapshot" "${store#/}")
    mcp_state=snapshot
fi

unsafe_link=$(find "${archive_sources[@]}" \( -type l -o \( -type f -links +1 \) \) -print -quit)
[[ -z "$unsafe_link" ]] || fail "Backup source contains an unsafe link: $unsafe_link"

source_kib=$(du -sk -- "$DB_FILE" "${archive_sources[@]}" | awk '{total += $1} END {print total + 0}')
available_kib=$(df -Pk "$BACKUP_DIR" | awk 'NR == 2 {print $4}')
required_kib=$((source_kib + source_kib / 10 + 102400))
(( available_kib >= required_kib )) || \
    fail "Insufficient free space: need about $required_kib KiB, have $available_kib KiB"

log "Creating SQLite online snapshot from $DB_FILE"
sqlite3 "$DB_FILE" ".timeout 60000" ".backup '$STAGING_DIR/stratscorer.db'"
[[ -s "$STAGING_DIR/stratscorer.db" ]] || fail "SQLite created an empty backup"

log "Building row-to-artifact reconciliation manifest"
"$PYTHON_BIN" "$MANIFEST_TOOL" create \
    --database "$STAGING_DIR/stratscorer.db" \
    --install-dir "$INSTALL_DIR" \
    --user-data-dir "$USER_DATA_DIR" \
    --output "$STAGING_DIR/MANIFEST.json"

relative_sources=()
for source_path in "${archive_sources[@]}"; do
    relative_sources+=("${source_path#/}")
done
log "Archiving results, strategies, configuration, deployment, migrations, and report code"
tar -czf "$STAGING_DIR/files.tar.gz" -C / "${relative_sources[@]}" "${extra_args[@]}"
rm -rf -- "$STAGING_DIR/snapshot"
tar -tzf "$STAGING_DIR/files.tar.gz" > "$STAGING_DIR/FILE-LIST.txt"
[[ -s "$STAGING_DIR/FILE-LIST.txt" ]] || fail "Archive contains no files"

backtest_count=$(sqlite3 "$STAGING_DIR/stratscorer.db" "SELECT COUNT(*) FROM backtests;")
trade_count=$(sqlite3 "$STAGING_DIR/stratscorer.db" \
    "SELECT CASE WHEN EXISTS (SELECT 1 FROM sqlite_master WHERE type='table' AND name='trades') THEN (SELECT COUNT(*) FROM trades) ELSE 0 END;")
archive_count=$(wc -l < "$STAGING_DIR/FILE-LIST.txt" | tr -d ' ')
cat > "$STAGING_DIR/REPORT.txt" <<EOF
StratScorer verified recovery backup
Created (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)
Source database: $DB_FILE
MCP recovery: $mcp_state
Database integrity: PASS
Foreign-key check: PASS
Artifact reconciliation: PASS
Backtest rows: $backtest_count
Trade rows: $trade_count
Archive entries: $archive_count
Primary destination: $BACKUP_DIR
Replication destination: ${REPLICATE_TO:-not configured}
Encryption recipient: ${ENCRYPT_RECIPIENT:-not configured}
EOF
printf 'complete_utc=%s\nformat_version=1\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$STAGING_DIR/COMPLETE"
(
    cd "$STAGING_DIR"
    sha256sum stratscorer.db files.tar.gz FILE-LIST.txt MANIFEST.json REPORT.txt COMPLETE > SHA256SUMS
)

verify_backup "$STAGING_DIR"
mv -- "$STAGING_DIR" "$FINAL_DIR"
STAGING_DIR=""
BACKUP_PUBLISHED=1
pass "Published completed backup atomically at $FINAL_DIR"

ENCRYPTED_BUNDLE=""
if [[ -n "$ENCRYPT_RECIPIENT" ]]; then
    command -v gpg >/dev/null 2>&1 || fail "GPG encryption requested but gpg is not installed"
    ENCRYPTED_BUNDLE="$BACKUP_DIR/$BACKUP_NAME.tar.gz.gpg"
    log "Creating encrypted recovery bundle for recipient $ENCRYPT_RECIPIENT"
    tar -czf - -C "$BACKUP_DIR" "$BACKUP_NAME" | \
        gpg --batch --yes --trust-model always --encrypt \
            --recipient "$ENCRYPT_RECIPIENT" --output "$ENCRYPTED_BUNDLE"
    [[ -s "$ENCRYPTED_BUNDLE" ]] || fail "Encrypted bundle is empty"
    (cd "$BACKUP_DIR" && sha256sum "$(basename -- "$ENCRYPTED_BUNDLE")" > "$(basename -- "$ENCRYPTED_BUNDLE.sha256")")
    gpg --batch --list-packets "$ENCRYPTED_BUNDLE" >/dev/null
    pass "Encrypted bundle created: $ENCRYPTED_BUNDLE"
fi

if [[ -n "$REPLICATE_TO" ]]; then
    [[ "$REPLICATE_TO" = /* && "$REPLICATE_TO" != "/" ]] || fail "Replication destination must be an absolute non-root path"
    command -v rsync >/dev/null 2>&1 || fail "Replication requested but rsync is not installed"
    mkdir -p -- "$REPLICATE_TO"
    REPLICATE_TO="$(cd -- "$REPLICATE_TO" && pwd -P)"
    [[ "$(df -P "$INSTALL_DIR" | awk 'NR == 2 {print $1}')" != "$(df -P "$REPLICATE_TO" | awk 'NR == 2 {print $1}')" ]] || \
        fail "Replication destination is on the same filesystem as StratScorer"
    if [[ -n "$ENCRYPTED_BUNDLE" ]]; then
        rsync -a --info=progress2 "$ENCRYPTED_BUNDLE" "$ENCRYPTED_BUNDLE.sha256" "$REPLICATE_TO/"
        (cd "$REPLICATE_TO" && sha256sum -c "$(basename -- "$ENCRYPTED_BUNDLE.sha256")")
        pass "Encrypted off-host replica verified at $REPLICATE_TO"
    else
        rsync -a --info=progress2 "$FINAL_DIR/" "$REPLICATE_TO/$BACKUP_NAME/"
        verify_backup "$REPLICATE_TO/$BACKUP_NAME"
        pass "Off-host replica re-verified at $REPLICATE_TO/$BACKUP_NAME"
    fi
fi

if [[ -n "$RETENTION_DAYS" ]]; then
    prune_backups
fi

write_status "PASS" "$FINAL_DIR"
if [[ -n "$LOCK_DIR" && -d "$LOCK_DIR" ]]; then
    rmdir -- "$LOCK_DIR"
    LOCK_DIR=""
fi
printf '\nBACKUP RESULT: PASS\n'
printf 'Location: %s\n' "$FINAL_DIR"
printf 'Database: PASS (%s backtests, %s trades)\n' "$backtest_count" "$trade_count"
printf 'Artifact reconciliation: PASS\n'
printf 'Archive: PASS (%s entries)\n' "$archive_count"
printf 'Checksums: PASS\n'
[[ -n "$ENCRYPTED_BUNDLE" ]] && printf 'Encrypted bundle: %s\n' "$ENCRYPTED_BUNDLE"
[[ -n "$REPLICATE_TO" ]] || warn "No separate-filesystem replica was requested; use --replicate-to for disk-loss protection"
