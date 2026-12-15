#!/bin/bash
#
# StratScorer2026 Production Installation Script
# This script handles complete system setup for Proxmox VM deployment
#

set -e  # Exit on any error

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
INSTALL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
FREQTRADE_DIR="/opt/freqtrade"
USER_DATA_DIR="/opt/user_data"
SERVICE_USER="stratscorer"
SERVICE_GROUP="stratscorer"
PYTHON_BIN="${PYTHON_BIN:-}"

print_backtest_setup() {
    cat <<EOF
Set up Freqtrade and user data manually

For a fresh Freqtrade checkout, run as your usual sudo-enabled account:
  sudo install -d -o "\$(id -un)" "$FREQTRADE_DIR"
  git clone --branch stable --depth 1 https://github.com/freqtrade/freqtrade.git "$FREQTRADE_DIR"
  (cd "$FREQTRADE_DIR" && umask 022 && UV_NO_CACHE=1 UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR="$FREQTRADE_DIR/.python-runtime" bash setup.sh -i)

Restore your existing user data into $USER_DATA_DIR. For the guided example leave this directory empty after creating it:
  sudo install -d -o "\$(id -un)" "$USER_DATA_DIR"
For manual setup only, you can instead initialize the directory with:
  "$FREQTRADE_DIR/.venv/bin/freqtrade" create-userdir --userdir "$USER_DATA_DIR"

For manual setup add your strategies and spot/futures configs before running backtests.
The default config filenames are spot2026_config.json and futures2026_config.json.
After adding these paths to an existing StratScorer install, run:
  sudo bash "$INSTALL_DIR/deployment/install.sh" --prepare-user-data
  sudo systemctl restart stratscorer-web stratscorer-worker

Freqtrade setup guide: https://www.freqtrade.io/en/stable/installation/
StratScorer setup guide: $INSTALL_DIR/docs/01_INSTALLATION.md
EOF
}

check_backtest_prerequisites() {
    local missing=0 answer
    if [[ ! -d "$FREQTRADE_DIR" ]]; then
        log_warning "Freqtrade checkout is missing at $FREQTRADE_DIR."
        missing=1
    elif [[ ! -x "$FREQTRADE_DIR/.venv/bin/freqtrade" || ! -x "$FREQTRADE_DIR/.venv/bin/python" ]]; then
        log_warning "Freqtrade's virtual environment is incomplete at $FREQTRADE_DIR/.venv."
        missing=1
    fi
    if [[ ! -d "$USER_DATA_DIR" ]]; then
        log_warning "Freqtrade user data is missing at $USER_DATA_DIR."
        missing=1
    fi
    if (( ! missing )); then
        return 0
    fi

    print_backtest_setup
    if [[ ! -t 0 ]]; then
        log_info "Continuing non-interactively. Set up Freqtrade and user data before running backtests or downloading candles."
        return 0
    fi
    if read -r -p "Continue installing StratScorer without these prerequisites? [y/N] " answer &&
        [[ "$answer" == [Yy] || "$answer" == [Yy][Ee][Ss] ]]; then
        return 0
    fi
    log_info "Installation paused. Complete the missing setup above, then rerun the installer."
    return 1
}

# Logging functions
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
check_root() {
    if [[ $EUID -ne 0 ]]; then
        log_error "This script must be run as root (use sudo)"
        exit 1
    fi
    log_success "Running as root"
}

# Detect OS
detect_os() {
    log_info "Detecting operating system..."
    if [ -f /etc/os-release ]; then
        . /etc/os-release
        OS=$ID
        OS_LIKE=${ID_LIKE:-}
        OS_VERSION=$VERSION_ID
        log_success "Detected: $PRETTY_NAME"
    else
        log_error "Cannot detect OS. /etc/os-release not found"
        exit 1
    fi
}

# Provision Python 3.12 locally on hosts whose distribution ships another version.
bootstrap_python() (
    set -e
    umask 022
    local bootstrap_dir uv
    if ! uv=$(type -P uv); then
        bootstrap_dir=$(mktemp -d)
        trap 'rm -rf -- "$bootstrap_dir"' EXIT
        python3 -m venv "$bootstrap_dir/venv"
        "$bootstrap_dir/venv/bin/python" -m pip install --quiet 'uv==0.13.10' >&2
        uv="$bootstrap_dir/venv/bin/uv"
    fi
    export UV_PYTHON_INSTALL_DIR="$INSTALL_DIR/.python-runtime"
    "$uv" python install --no-bin 3.12 >&2
    "$uv" python find --managed-python 3.12
)

select_python() {
    if [[ -z "$PYTHON_BIN" ]]; then
        if command -v python3.12 >/dev/null 2>&1; then
            PYTHON_BIN=python3.12
        elif [[ "$(python3 -c 'import sys; print(sys.version_info[:2])')" == "(3, 12)" ]]; then
            PYTHON_BIN=python3
        else
            log_info "Installing a local Python 3.12 runtime..."
            PYTHON_BIN=$(bootstrap_python)
        fi
    fi

    if ! "$PYTHON_BIN" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
        log_error "PYTHON_BIN must point to an executable Python 3.12 interpreter"
        exit 1
    fi
}

# Install system dependencies
install_dependencies() {
    log_info "Installing system dependencies..."

    if [[ "$OS" == "ubuntu" ]] || [[ "$OS" == "debian" ]]; then
        apt-get update
        apt-get install -y \
            python3 \
            python3-pip \
            python3-venv \
            iproute2 \
            redis-server \
            git \
            curl \
            acl \
            rsync \
            gnupg \
            sqlite3 \
            sudo \
            systemd

        log_success "System dependencies installed"
    elif [[ "$OS" == "arch" ]] || [[ "$OS" == "cachyos" ]] || [[ "$OS_LIKE" == *"arch"* ]]; then
        pacman -S --needed --noconfirm \
            python \
            python-pip \
            iproute2 \
            redis \
            git \
            curl \
            acl \
            rsync \
            gnupg \
            sqlite \
            sudo \
            systemd

        log_success "System dependencies installed"
    else
        log_error "Unsupported OS: $OS"
        log_info "This script supports Ubuntu, Debian, Arch, and CachyOS"
        exit 1
    fi

    if ! command -v redis-server >/dev/null 2>&1 || ! command -v redis-cli >/dev/null 2>&1; then
        log_error "Redis binaries were not found after dependency installation"
        log_info "Expected redis-server and redis-cli in PATH"
        exit 1
    fi
}

# Create service user
create_user() {
    log_info "Creating service user: $SERVICE_USER"

    if id "$SERVICE_USER" &>/dev/null; then
        log_warning "User $SERVICE_USER already exists"
    else
        useradd --system --user-group --no-create-home --shell /bin/bash "$SERVICE_USER"
        log_success "User $SERVICE_USER created"
    fi
}

# An executable launcher may still depend on a private uv interpreter.
check_freqtrade_runtime() {
    local bin="$FREQTRADE_DIR/.venv/bin"
    [[ -f "$bin/freqtrade" ]] || return 0
    log_info "Checking Freqtrade as $SERVICE_USER..."
    if ! runuser -u "$SERVICE_USER" -- test -x "$bin/python"; then
        log_error "$SERVICE_USER cannot execute $bin/python. Check the interpreter and its parent directories."
    elif ! runuser -u "$SERVICE_USER" -- test -x "$bin/freqtrade"; then
        log_error "$SERVICE_USER cannot execute $bin/freqtrade."
    elif timeout 60 runuser -u "$SERVICE_USER" -- "$bin/freqtrade" --version >/dev/null 2>&1; then
        # --version skips lazy imports used by show-config. Never read a profile here.
        if timeout 60 runuser -u "$SERVICE_USER" -- "$bin/python" -IB -c '
import sys
try:
    from freqtrade.configuration import sanitize_config
    from freqtrade.configuration.config_setup import setup_utils_configuration
except PermissionError as exc:
    sys.exit(f"Permission denied importing a Freqtrade dependency: {ascii(exc.filename)}")
except Exception as exc:
    sys.exit(f"Freqtrade configuration import failed ({type(exc).__name__})")
'; then
            return 0
        fi
        log_error "The Freqtrade configuration module could not load as $SERVICE_USER."
        log_error "Check package permissions and the Freqtrade setup in README step 2 before continuing."
        return 1
    else
        log_error "Freqtrade failed its startup check. Run sudo -u $SERVICE_USER $bin/freqtrade --version"
    fi
    log_error "Inspect with namei -l $bin/python $bin/freqtrade"
    log_error "If Python is under a private home, keep it private. See README step 2 for the uv recovery procedure."
    return 1
}

# Prepare writable runtime paths without changing ownership of the checkout.
setup_directories() {
    cd "$INSTALL_DIR"
    if [[ -f db/stratscorer.db && ! -f data/stratscorer.db ]]; then
        log_error "Existing database at $INSTALL_DIR/db/stratscorer.db. Back it up and restore it into $INSTALL_DIR/data before installing."
        exit 1
    fi

    local directory checkout_owner
    checkout_owner=$(stat -c '%U' "$INSTALL_DIR")
    for directory in data logs redis data/matplotlib; do
        install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$directory"
    done

    # Create writable directories for runtime archives.
    for directory in trade_data_jsons strategy_and_config_files; do
        install -d -m 2775 -o "$checkout_owner" -g "$SERVICE_GROUP" "$directory"
    done
}

setup_python_environment() (
    set -e
    umask 022
    if [[ ! -x .venv/bin/python ]]; then
        select_python
        "$PYTHON_BIN" -m venv .venv
    fi
    if ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
        log_error "$INSTALL_DIR/.venv needs Python 3.12. Move the existing environment aside and rerun setup."
        exit 1
    fi
    bash deployment/install-requirements.sh "$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/requirements.txt"
    .venv/bin/python -B -c "from waitress import serve"
    bash deployment/prepare-mcp.sh "$INSTALL_DIR"
)

# Allow updates to imported candle files and inherit access on new downloads.
prepare_candle_data() {
    local candle_data="$USER_DATA_DIR/data"
    find -P "$candle_data" -type d \
        -exec setfacl -m "u:$SERVICE_USER:rwx,d:u:$SERVICE_USER:rwx" -- {} + || return 1
    find -P "$candle_data" -type f \
        -exec setfacl -m "u:$SERVICE_USER:rw-" -- {} +
}

# Grant access where the web app saves uploaded strategy source files.
prepare_strategy_uploads() {
    local strategies="$USER_DATA_DIR/strategies/stratscorertested"
    if [[ ! -d "$strategies" ]]; then
        install -d -m 0755 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$strategies" || return 1
    fi
    setfacl -m "u:$SERVICE_USER:rwx,d:u:$SERVICE_USER:rwx" -- "$strategies" || return 1
    find -P "$strategies" -maxdepth 1 -type f -name '*.py' \
        -exec setfacl -m "u:$SERVICE_USER:rw-" -- {} +
}

# Freqtrade initializes these directories even for read-only data commands.
prepare_user_data() {
    if [[ ! -d "$USER_DATA_DIR" ]]; then
        log_warning "Backtests require $USER_DATA_DIR. Add it, then run sudo bash $INSTALL_DIR/deployment/install.sh --prepare-user-data."
        return
    fi

    local directory
    for directory in backtest_results data hyperopts hyperopt_results logs notebooks plot strategies freqaimodels; do
        if [[ ! -d "$USER_DATA_DIR/$directory" ]]; then
            install -d -m 0755 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$USER_DATA_DIR/$directory" || return 1
        fi
    done
    prepare_candle_data || return 1
    prepare_strategy_uploads || return 1

    local job_results="$USER_DATA_DIR/backtest_results/stratscorer"
    if [[ ! -d "$job_results" ]]; then
        install -d -m 0750 -o "$SERVICE_USER" -g "$SERVICE_GROUP" "$job_results"
    elif ! runuser -u "$SERVICE_USER" -- test -w "$job_results"; then
        setfacl -m "u:$SERVICE_USER:rwx" -- "$job_results"
    fi
}

initialize_database() {
    runuser -u "$SERVICE_USER" -- .venv/bin/python -m migrations.run_migrations \
        --database "$INSTALL_DIR/data/stratscorer.db" \
        --backup-dir "$INSTALL_DIR/data/migration-backups"
    runuser -u "$SERVICE_USER" -- .venv/bin/python -m migrations.run_migrations \
        --database "$INSTALL_DIR/data/stratscorer.db" --check
}

# Install systemd services
install_services() {
    log_info "Installing systemd services..."

    install -m 0644 "$INSTALL_DIR/deployment/systemd/"stratscorer-{redis,worker,web,backup,reconciler}.service \
        "$INSTALL_DIR/deployment/systemd/"stratscorer-{backup,reconciler}.timer /etc/systemd/system/

    # Reload systemd
    systemctl daemon-reload

    log_success "Systemd services installed"
    log_info "Backup timer installed but not enabled; verify its destination before activation"
}

# Enable and start services
start_services() {
    log_info "Enabling and starting services..."

    # Enable services
    systemctl enable stratscorer-redis.service
    systemctl enable stratscorer-worker.service
    systemctl enable stratscorer-web.service
    systemctl enable stratscorer-reconciler.timer

    systemctl start stratscorer-redis.service
    sleep 2
    systemctl start stratscorer-worker.service
    systemctl start stratscorer-web.service
    systemctl start stratscorer-reconciler.timer

    log_info "Service start requested"
}

# Verify services without changing firewall rules
verify_installation() {
    log_info "Verifying installation..."

    sleep 3  # Give services time to start

    # Check Redis
    if systemctl is-active stratscorer-redis >/dev/null 2>&1; then
        log_success "Redis service is running"
        
        if [[ "$(timeout 5s redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" -n "$REDIS_DB" PING)" == PONG ]]; then
            log_success "Redis responds to PING"
        else
            log_error "Redis did not respond to PING on $REDIS_HOST:$REDIS_PORT/$REDIS_DB"
            exit 1
        fi
    else
        log_error "Redis service failed to start"
        systemctl status stratscorer-redis --no-pager
        journalctl -u stratscorer-redis -n 20 --no-pager
        exit 1
    fi

    # Check Worker
    if systemctl is-active stratscorer-worker >/dev/null 2>&1; then
        log_success "Worker service is running"
    else
        log_error "Worker service failed to start"
        systemctl status stratscorer-worker --no-pager
        journalctl -u stratscorer-worker -n 20 --no-pager
        exit 1
    fi

    # Check Web
    if systemctl is-active stratscorer-web >/dev/null 2>&1; then
        log_success "Web service is running"
    else
        log_error "Web service failed to start"
        systemctl status stratscorer-web --no-pager --full || true
        echo "Inspect sudo journalctl -u stratscorer-web -n 55 --no-pager and sudo ss -ltnp 'sport = :$WEB_PORT'." >&2
        exit 1
    fi

    source "$INSTALL_DIR/deployment/http-readiness.sh" || exit 1
    log_info "Waiting up to 60 seconds for the LAN HTTP health endpoint..."
    wait_for_http_health || {
        log_error "HTTP endpoint did not report the installed version within 60 seconds"
        exit 1
    }
    bash deployment/check-mcp.sh "$INSTALL_DIR" || exit 1
    "$INSTALL_DIR/.venv/bin/python" -IB "$INSTALL_DIR/reconciler_health.py" || exit 1
    log_success "Local HTTP interface responds on port $WEB_PORT"
}

# Print summary
print_summary() {
    echo ""
    echo -e "${GREEN}╔════════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${GREEN}║                                                                ║${NC}"
    echo -e "${GREEN}║            StratScorer2026 Installation Complete!             ║${NC}"
    echo -e "${GREEN}║                                                                ║${NC}"
    echo -e "${GREEN}╚════════════════════════════════════════════════════════════════╝${NC}"
    echo ""
    log_info "Installation Directory: $INSTALL_DIR"
    log_info "Service User: $SERVICE_USER"
    echo ""
    log_info "Services installed:"
    echo "  • stratscorer-redis.service   - Redis server"
    echo "  • stratscorer-worker.service  - RQ background worker"
    echo "  • stratscorer-web.service     - Waitress WSGI application"
    echo ""
    log_info "Web Interface: http://127.0.0.1:$WEB_PORT (bind $WEB_HOST)"
    echo ""
    if [[ "$WEB_HOST" == 0.0.0.0 ]]; then
        if [[ "$WEB_LAN_ACCESS" == full ]]; then
            log_warning "FULL LAN ACCESS WITHOUT LOGIN. Never expose this service to the internet."
            echo "  Upload and run strategies at http://SERVER-IP:$WEB_PORT/run (check ip -br -4 addr)"
            echo "  Administration at http://SERVER-IP:$WEB_PORT/admin"
        else
            echo "  Read-only LAN view at http://SERVER-IP:$WEB_PORT/ (check ip -br -4 addr)"
        fi
    fi
    echo "  Optional SSH tunnel from a trusted workstation: ssh -N -L 127.0.0.1:5500:127.0.0.1:$WEB_PORT USER@SERVER"
    echo "  Then open http://127.0.0.1:5500/run for your first backtest (README step 5)."
    log_info "Management Commands:"
    echo "  • Health Check:  $INSTALL_DIR/deployment/health-check.sh"
    echo "  • View Logs:     $INSTALL_DIR/deployment/logs-viewer.sh"
    echo "  • Backup DB:     $INSTALL_DIR/deployment/backup.sh"
    echo "  • Maintenance:   $INSTALL_DIR/deployment/maintenance.sh"
    echo "  • Update System: $INSTALL_DIR/deployment/update.sh"
    echo ""
    log_info "Important Paths & Permissions:"
    echo "  • Checkout:      $INSTALL_DIR"
    echo "  • SQLite:        $INSTALL_DIR/data/stratscorer.db"
    echo "  • User Data:     $USER_DATA_DIR"
    echo "  • Freqtrade:     $FREQTRADE_DIR (install separately)"
    echo ""
    log_info "Service Management:"
    echo "  • Status:   sudo systemctl status stratscorer-{redis,worker,web}"
    echo "  • Restart:  sudo systemctl restart stratscorer-{redis,worker,web}"
    echo "  • Stop:     sudo systemctl stop stratscorer-{redis,worker,web}"
    echo "  • Logs:     sudo journalctl -u stratscorer-web -f"
    echo ""
    log_success "Installation completed successfully!"
    echo ""
}

# Main installation flow
choose_access() {
    local choice
    if [[ -e "$INSTALL_DIR/deployment/config/runtime.env" ]]; then
        log_info "Keeping runtime.env (web bind $WEB_HOST). See README step 4 to change access."
        return
    fi
    export WEB_LAN_ACCESS=read-only
    echo "Web access"
    echo "  [1] Local access only (default)"
    echo "  [2] Trusted LAN - Read-only"
    echo "  [3] Trusted LAN - Full access (no authentication)"
    while true; do
        read -r -p "Choose [1]: " choice || return 1
        case "$choice" in
            ""|1) export WEB_HOST=127.0.0.1; return ;;
            2)
                log_warning "WARNING! Unencrypted HTTP on ALL IPv4 interfaces. Anyone who can reach port $WEB_PORT can read results, JSON and read-only MCP without a password."
                log_warning "Restrict the firewall FIRST. Never expose this to the internet or forward the port. Admin and backtests still require local access or SSH."
                read -r -p "Type LAN to confirm. Anything else keeps access local: " choice || return 1
                export WEB_HOST=127.0.0.1
                if [[ "$choice" == LAN ]]; then export WEB_HOST=0.0.0.0; fi
                return 0 ;;
            3)
                log_warning "============================================================"
                log_warning "DANGER! NEVER EXPOSE STRATSCORER TO THE INTERNET."
                log_warning "FULL ACCESS WITHOUT LOGIN on ALL IPv4 interfaces over plain HTTP."
                log_warning "Anyone who can reach the server can change settings, delete data,"
                log_warning "upload Python strategies and run code as the service account."
                log_warning "Only use behind a firewall on a fully trusted private network."
                log_warning "No public proxy or router port forwarding. Firewall unchanged."
                log_warning "============================================================"
                read -r -p "Type FULL LAN to confirm. Anything else keeps access local: " choice || return 1
                export WEB_HOST=127.0.0.1
                if [[ "$choice" == "FULL LAN" ]]; then
                    export WEB_HOST=0.0.0.0 WEB_LAN_ACCESS=full
                else
                    log_warning "Full access not confirmed. Keeping access local."
                fi
                return 0 ;;
        esac
    done
}

main() {
    if [[ "$#" -eq 1 && "$1" == --help ]]; then
        echo "Usage: sudo bash deployment/install.sh [--help | --prepare-user-data]"
        echo
        echo "First prompt offers setup or maintenance (reconfigure, reinstall, upgrade check, archive and start fresh)."
        print_backtest_setup
        return 0
    fi

    echo ""
    echo -e "${BLUE}╔════════════════════════════════════════════════════════════════╗${NC}"
    echo -e "${BLUE}║                                                                ║${NC}"
    echo -e "${BLUE}║         StratScorer2026 Production Installer v1.0              ║${NC}"
    echo -e "${BLUE}║                                                                ║${NC}"
    echo -e "${BLUE}╚════════════════════════════════════════════════════════════════╝${NC}"
    echo ""

    check_root
    if [[ "$INSTALL_DIR" != /opt/ss26 && ! ( "$INSTALL_DIR" == /opt/ss26-next && "$#" == 0 ) ]]; then
        log_error "Run this installer from the checkout at /opt/ss26 (found $INSTALL_DIR)"
        exit 1
    fi
    if [[ "$#" -eq 1 && "$1" == --prepare-user-data ]]; then
        create_user
        local preparation_status=0
        prepare_user_data || preparation_status=$?
        if (( preparation_status != 0 )); then
            log_warning "Could not prepare $USER_DATA_DIR. Check the reported path and confirm the filesystem supports ACLs."
        fi
        bash "$INSTALL_DIR/deployment/check-permissions.sh" --backtest
        return "$preparation_status"
    fi
    if [[ "$#" -ne 0 ]]; then
        log_error "Usage: sudo bash deployment/install.sh [--help | --prepare-user-data]"
        exit 2
    fi
    if systemctl is-active --quiet stratscorer-test.service ||
       systemctl is-active --quiet stratscorer-test-worker.service; then
        log_error "Stop and disable the old test services using /opt/ss26 before installing production."
        exit 1
    fi
    source "$INSTALL_DIR/deployment/install-mode.sh"
    select_installation /opt/ss26 /etc/systemd/system || return 1
    exec 8<"$INSTALL_DIR/deployment" || return 1
    flock -n 8 || { log_error "Another installation or update is running"; return 1; }
    [[ "$(installation_state "$INSTALL_DIR" /etc/systemd/system)" == fresh ]] || return 1
    install_fresh
}

install_fresh() {
    source "$INSTALL_DIR/deployment/runtime.sh"
    load_runtime || return 1
    local guided=false
    if [[ -t 0 ]]; then
        guided=true
        choose_access || return 1
    fi
    web_preflight || choose_alternate_port "$?" || return 1
    redis_preflight || return 1
    log_warning "Trusted administrators only. HTTP bind $WEB_HOST:$WEB_PORT. Firewall unchanged. AI, Discord and downloads can contact external services."
    detect_os
    check_backtest_prerequisites || return 1

    log_info "Starting installation..."
    echo ""

    install_dependencies
    create_user
    check_freqtrade_runtime || return 1
    setup_directories
    setup_python_environment
    if ! prepare_user_data; then
        log_warning "Could not prepare $USER_DATA_DIR. Check the reported path and confirm the filesystem supports ACLs."
    fi
    if [[ "$guided" == true ]]; then
        local selected_port=$WEB_PORT selected_access=$WEB_LAN_ACCESS
        python3 -IB "$INSTALL_DIR/deployment/setup_wizard.py" "$selected_port" || return 1
        load_runtime || return 1
        [[ "$WEB_PORT" == "$selected_port" && "$WEB_LAN_ACCESS" == "$selected_access" ]] || return 1
    fi
    bash "$INSTALL_DIR/deployment/check-permissions.sh"
    initialize_database
    install_services
    start_services
    verify_installation

    print_summary
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
