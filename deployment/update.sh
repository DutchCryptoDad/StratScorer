#!/bin/bash
#
# StratScorer Update Script
# Safely updates the application to a new version
#

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

INSTALL_DIR="/opt/ss26"
mode=automatic
launcher="$(cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
if [[ "$#" == 1 && ( "$1" == --guided || "$1" == --reinstall ) ]]; then
    mode=$1
elif [ "$#" -ne 0 ]; then
    echo "Usage: sudo $0" >&2
    exit 2
fi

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

# Check if running as root
if [[ $EUID -ne 0 ]]; then
    log_error "This script must be run as root (use sudo)"
    exit 1
fi

echo ""
echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
echo -e "${BLUE}           StratScorer Update Utility                      ${NC}"
echo -e "${BLUE}═══════════════════════════════════════════════════════════${NC}"
echo ""

# Use the invoking account's Git credentials and keep checkout ownership intact.
cd "$INSTALL_DIR" || exit 1
exec 8<"$INSTALL_DIR/deployment" || exit 1
flock -n 8 || { log_error "Another installation or update is running"; exit 1; }
git_user="${SUDO_USER:-$(id -un)}"
git_checkout() {
    runuser -u "$git_user" -- git -C "$INSTALL_DIR" "$@"
}

# Pin the exact revision before backup and service interruption.
branch=$(git_checkout branch --show-current) || exit 1
current=$(git_checkout rev-parse HEAD) || exit 1
changes=$(git_checkout status --porcelain) || exit 1
if [[ -z "$branch" || -n "$changes" ]]; then
    log_error "A clean checkout on a branch is required."
    exit 1
fi
target_commit=$current
candidate_branch=
if [[ "$mode" != automatic ]]; then
    source "$launcher/install-mode.sh" || exit 1
    [[ -t 0 && "$(installation_state "$INSTALL_DIR" /etc/systemd/system)" == installed ]] || {
        log_error "Maintenance requires an installed system and an interactive terminal."
        exit 1
    }
    installed=$(release_version < "$INSTALL_DIR/app.py") || exit 1
    if systemctl is-active --quiet stratscorer-web; then
        source "$launcher/http-readiness.sh" || exit 1
        web_health_matches_installation || {
            log_error "Running service and checkout do not match. Check port ownership and version."
            exit 1
        }
    fi
fi

if [[ "$mode" == --reinstall ]]; then
    confirm=REINSTALL
elif [[ "$mode" == --guided && "$launcher" == /opt/ss26-next/deployment ]]; then
    # Private acceptance snapshots have independent histories. Keep both branches.
    staged_git() { runuser -u "$git_user" -- git -C /opt/ss26-next "$@"; }
    candidate_branch=$(staged_git branch --show-current) || exit 1
    source_url=$(staged_git remote get-url origin) || exit 1
    local_url=$(git_checkout remote get-url origin) || exit 1
    staged_changes=$(staged_git status --porcelain) || exit 1
    if [[ "$branch" != "candidate-$installed" && "$branch" != "candidate-$installed-readme" ]] ||
       [[ "$candidate_branch" != candidate-v????????? || "$source_url" != "$local_url" || -n "$staged_changes" ]]; then
        log_error "Expected clean acceptance branches with matching origins. Never replace main."
        exit 1
    fi
    target_commit=$(staged_git rev-parse HEAD) || exit 1
    git_checkout fetch --no-tags /opt/ss26-next HEAD || exit 1
    [[ "$(git_checkout rev-parse FETCH_HEAD)" == "$target_commit" ]] || exit 1
    if git_checkout show-ref --verify --quiet "refs/heads/$candidate_branch"; then
        log_error "Candidate branch already exists. Review it before proceeding."
        exit 1
    fi
else
    if [[ "$branch" != main ]]; then
        log_error "Upgrade requires a clean main branch. For independent test candidates see README step 8."
        exit 1
    fi
    git_checkout fetch origin main || exit 1
    target_commit=$(git_checkout rev-parse FETCH_HEAD) || exit 1
    git_checkout merge-base --is-ancestor HEAD "$target_commit" || {
        log_error "Local main cannot fast-forward to origin/main"
        exit 1
    }
fi

if [[ "$mode" != automatic ]]; then
    export LC_ALL=C
    target=$(git_checkout show "$target_commit:app.py" | release_version) || exit 1
    echo "Installed $installed ($current)"
    echo "Selected  $target ($target_commit)"
    if [[ "$mode" == --guided ]]; then
        if [[ -n "$candidate_branch" && "$candidate_branch" != "candidate-$target" ]]; then
            log_error "Candidate branch and release version differ."
            exit 1
        fi
        if [[ "$target" == "$installed" ]]; then
            echo "Already at this release version. No upgrade performed."
            exit 0
        fi
        if [[ "$target" < "$installed" ]]; then
            log_error "Downgrade refused. Use the recovery guide."
            exit 1
        fi
        confirm=UPGRADE
    fi
    echo "Drain jobs and take a VM snapshot before continuing. Verify the commit above."
    echo "After a verified backup, services stop, environments and units are rebuilt,"
    echo "migrations and score checks run. Data and local settings are retained."
    read -r -p "Type $confirm to proceed, or press Enter to cancel: " answer || exit 1
    if [[ "$answer" != "$confirm" ]]; then echo "Cancelled."; exit 0; fi
fi

# Step 1: Back up the currently running version.
log_info "Step 1/8: Creating backup..."
BACKUP_SCRIPT="$INSTALL_DIR/deployment/backup.sh"
if ! bash "$BACKUP_SCRIPT"; then
    log_error "Refusing to update without a verified recovery point"
    exit 1
fi

# Retain the old environments for rollback. Allow additional room for
# wheel extraction, caches and an increase in installed dependencies.
available_kib=$(df --output=avail -k "$INSTALL_DIR" | tail -1)
runtime_kib=$(du -sk .venv .venv-mcp 2>/dev/null | awk '{sum += $1} END {print sum+0}')
if [[ ! "$available_kib" =~ ^[[:space:]]*[0-9]+$ ]] || (( available_kib < runtime_kib + 524288 )); then
    log_error "Insufficient space to rebuild environments alongside the previous versions"
    exit 1
fi

changes=$(git_checkout status --porcelain) || exit 1
if [[ -n "$changes" || "$(git_checkout rev-parse HEAD)" != "$current" ||
      "$(git_checkout branch --show-current)" != "$branch" ]]; then
    log_error "Checkout changed during preparation. Services have not been stopped."
    exit 1
fi

# Step 2: Stop services
log_info "Step 2/8: Stopping services..."
systemctl stop stratscorer-reconciler.timer stratscorer-reconciler.service \
    stratscorer-web stratscorer-worker stratscorer-redis || exit 1

sleep 2

if systemctl is-active stratscorer-web >/dev/null 2>&1 || \
   systemctl is-active stratscorer-worker >/dev/null 2>&1 || \
   systemctl is-active stratscorer-redis >/dev/null 2>&1; then
    log_error "Failed to stop services"
    exit 1
fi

log_success "Services stopped"

# Step 3: Update code
log_info "Step 3/8: Updating application code..."

if [[ -n "$candidate_branch" ]]; then
    git_checkout checkout --no-overwrite-ignore -b "$candidate_branch" "$target_commit" || exit 1
elif [[ "$mode" != --reinstall ]] && ! git_checkout merge --ff-only --no-overwrite-ignore "$target_commit"; then
    log_error "Git update failed; services remain stopped"
    exit 1
fi

# Step 4: Update Python dependencies
log_info "Step 4/8: Verifying Python dependencies..."

# Build at the final paths. Moving a *new* virtual environment after installation
# would leave script shebangs referring to a staging directory.
rebuild_python_runtime() (
    set -eu
    cd "$INSTALL_DIR"
    umask 022
    local python previous env
    python=$(.venv/bin/python -I -B -c '
import os, sys
if sys.version_info[:2] != (3, 12):
    raise SystemExit("The installed interpreter must be Python 3.12")
print(os.path.realpath(sys._base_executable))')
    [[ "$python" == /* && -x "$python" && "$python" != "$INSTALL_DIR"/.venv/* ]] || return 1
    for env in .venv .venv-mcp; do
        if [[ -L "$env" || ( -e "$env" && ! -f "$env/pyvenv.cfg" ) ]]; then
            log_error "Expected a local virtual environment at $INSTALL_DIR/$env"
            return 1
        fi
    done
    previous=$(mktemp -d "$INSTALL_DIR/.venv.previous.XXXXXXXX")
    log_info "Keep this Python recovery directory until validation succeeds: $previous"

    restore_python_runtime() {
        local status=$?
        trap - EXIT
        set +e
        for env in .venv-mcp .venv; do
            if [[ -d "$previous/$env" || -f "$previous/$env.absent" ]]; then
                if [[ -e "$env" ]]; then
                    mv -T -- "$env" "$previous/$env.failed" || status=1
                fi
                if [[ -d "$previous/$env" ]]; then
                    mv -T -- "$previous/$env" "$env" || status=1
                fi
            fi
        done
        log_error "Python rebuild failed. Check the restored environment paths and $previous."
        exit "$status"
    }

    trap restore_python_runtime EXIT
    for env in .venv .venv-mcp; do
        if [[ -d "$env" ]]; then
            mv -T -- "$env" "$previous/$env"
        else
            touch "$previous/$env.absent"
        fi
    done
    "$python" -I -B -m venv .venv
    bash deployment/install-requirements.sh "$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/requirements.txt"
    .venv/bin/python -I -B -c "from waitress import serve"
    bash deployment/prepare-mcp.sh "$INSTALL_DIR"
    trap - EXIT
)

# Handle dependency failures outside the function to retain Bash errexit inside it.
rebuild_python_runtime
if [ $? -ne 0 ]; then
    log_error "Services remain stopped. Restore the checkout and recovery point from Step 1."
    exit 1
fi

log_success "Dependencies updated"

# Step 5: Run database migrations (if any)
log_info "Step 5/8: Checking for database migrations..."

MIGRATION_SCRIPT="$INSTALL_DIR/migrations/run_migrations.py"

if [ -f "$MIGRATION_SCRIPT" ]; then
    log_info "Running database migrations..."
    runuser -u stratscorer -- "$INSTALL_DIR/.venv/bin/python" -m migrations.run_migrations \
        --database "$INSTALL_DIR/data/stratscorer.db" \
        --backup-dir "$INSTALL_DIR/data/migration-backups"

    if [ $? -ne 0 ]; then
        log_error "Database migration failed"
        log_error "Services remain stopped; use the reported pre-migration backup and runbook"
        exit 1
    fi

    runuser -u stratscorer -- "$INSTALL_DIR/.venv/bin/python" -m migrations.run_migrations \
        --database "$INSTALL_DIR/data/stratscorer.db" --check
    if [ $? -ne 0 ]; then
        log_error "Database schema verification failed"
        log_error "Services remain stopped"
        exit 1
    fi

    log_success "Database migrations completed"
else
    log_error "Authoritative migration runner is missing: $MIGRATION_SCRIPT"
    log_error "Services remain stopped"
    exit 1
fi

# Step 6: Calculate and verify the default score version while services are stopped
log_info "Step 6/8: Calculating and verifying scoring v2..."

SCORING_RECALCULATOR="$INSTALL_DIR/recalculate_scores.py"
if [ ! -f "$SCORING_RECALCULATOR" ]; then
    log_error "Scoring recalculation utility is missing: $SCORING_RECALCULATOR"
    log_error "Services remain stopped; restore the backup printed in Step 1"
    exit 1
fi

if ! runuser -u stratscorer -- \
    "$INSTALL_DIR/.venv/bin/python" "$SCORING_RECALCULATOR"; then
    log_error "Scoring v2 recalculation or verification failed"
    log_error "Services remain stopped; restore the backup printed in Step 1"
    exit 1
fi

log_success "Scoring v2 is current and verified"

# Step 7: Update systemd services (if changed)
log_info "Step 7/8: Updating systemd services..."

install -m 0644 "$INSTALL_DIR/deployment/systemd/"stratscorer-{redis,worker,web,backup,reconciler}.service \
    "$INSTALL_DIR/deployment/systemd/"stratscorer-{backup,reconciler}.timer /etc/systemd/system/ || exit 1

systemctl daemon-reload || exit 1

log_success "Systemd services updated"

# Step 8: Restart services
log_info "Step 8/8: Starting services..."

systemctl start stratscorer-redis stratscorer-worker stratscorer-web || exit 1
systemctl enable --now stratscorer-reconciler.timer || exit 1

# Verify services started
source "$INSTALL_DIR/deployment/http-readiness.sh" || exit 1
log_info "Waiting up to 60 seconds for the LAN HTTP health endpoint..."
HTTP_OK=$(wait_for_http_health && echo "1" || echo "0")
if [[ "$HTTP_OK" == 1 ]]; then
    bash deployment/check-mcp.sh "$INSTALL_DIR" || HTTP_OK=0
fi
REDIS_OK=$(systemctl is-active stratscorer-redis >/dev/null 2>&1 && echo "1" || echo "0")
WORKER_OK=$(systemctl is-active stratscorer-worker >/dev/null 2>&1 && echo "1" || echo "0")
WEB_OK=$(systemctl is-active stratscorer-web >/dev/null 2>&1 && echo "1" || echo "0")
RECONCILER_OK=0
"$INSTALL_DIR/.venv/bin/python" -IB "$INSTALL_DIR/reconciler_health.py" && RECONCILER_OK=1
EXEC_START=$(systemctl show stratscorer-web --property=ExecStart --value)
RUNTIME_OK=$([[ "$EXEC_START" == *"$INSTALL_DIR/.venv/bin/python $INSTALL_DIR/app.py"* ]] && echo "1" || echo "0")

echo ""
if [ "$REDIS_OK" == "1" ] && [ "$WORKER_OK" == "1" ] && \
   [ "$WEB_OK" == "1" ] && [ "$RECONCILER_OK" == "1" ] && [ "$HTTP_OK" == "1" ] && \
   [ "$RUNTIME_OK" == "1" ]; then
    log_success "All services started successfully"
    echo ""
    echo -e "${GREEN}═══════════════════════════════════════════════════════════${NC}"
    echo -e "${GREEN}           Update completed successfully!                  ${NC}"
    echo -e "${GREEN}═══════════════════════════════════════════════════════════${NC}"
    echo ""
    log_info "Run health check: $INSTALL_DIR/deployment/health-check.sh"
    echo ""
else
    log_error "Some services failed to start"
    echo ""
    echo "Service status:"
    [ "$REDIS_OK" == "1" ] && echo -e "  ${GREEN}✓${NC} Redis" || echo -e "  ${RED}✗${NC} Redis"
    [ "$WORKER_OK" == "1" ] && echo -e "  ${GREEN}✓${NC} Worker" || echo -e "  ${RED}✗${NC} Worker"
    [ "$WEB_OK" == "1" ] && echo -e "  ${GREEN}✓${NC} Web" || echo -e "  ${RED}✗${NC} Web"
    [ "$HTTP_OK" == "1" ] && echo -e "  ${GREEN}✓${NC} LAN HTTP" || echo -e "  ${RED}✗${NC} LAN HTTP"
    [ "$RUNTIME_OK" == "1" ] && echo -e "  ${GREEN}✓${NC} Waitress WSGI runtime" || echo -e "  ${RED}✗${NC} Unexpected web runtime"
    echo ""
    log_info "Check logs: sudo journalctl -u stratscorer-{redis,worker,web} -n 50"
    exit 1
fi
