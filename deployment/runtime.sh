# Read the same simple assignments as the packaged EnvironmentFile directives.
# Do not evaluate shell code from configuration.
load_runtime() {
    local file key value
    export WEB_PORT=5000 WEB_LAN_ACCESS=read-only
    local host=${REDIS_HOST-} port=${REDIS_PORT-} db=${REDIS_DB-}
    for file in "$INSTALL_DIR/deployment/config/"{environment,runtime.env}; do
        [[ -f "$file" ]] || continue
        while IFS='=' read -r key value || [[ -n "$key" ]]; do
            case "$key" in
                WEB_LAN_ACCESS|WEB_PORT|REDIS_HOST|REDIS_PORT|REDIS_DB|WEB_HOST) export "$key=$value" ;;
            esac
        done < "$file"
    done
    if [[ "${1-}" == manual ]]; then
        export REDIS_HOST="${host:-$REDIS_HOST}" REDIS_PORT="${port:-$REDIS_PORT}" REDIS_DB="${db:-$REDIS_DB}"
    fi
    [[ "$WEB_PORT" =~ ^[1-9][0-9]{3,4}$ && "$WEB_PORT" -ge 1024 && "$WEB_PORT" -le 65535 &&
       "$REDIS_HOST" =~ ^127\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ &&
       "$REDIS_PORT" =~ ^[1-9][0-9]{0,4}$ && "$REDIS_PORT" -lt 65536 &&
       "$REDIS_DB" =~ ^([0-9]|1[0-5])$ &&
       ( "$WEB_LAN_ACCESS" == read-only || "$WEB_LAN_ACCESS" == full ) &&
       ( "$WEB_HOST" == 127.0.0.1 || "$WEB_HOST" == 0.0.0.0 ) ]] || {
        echo "Invalid local service settings. Check deployment/config/runtime.env." >&2
        return 1
    }
}

redis_preflight() {
    python3 -I - "$REDIS_HOST" "$REDIS_PORT" <<'PY'
import ipaddress
import socket
import sys

host, port = sys.argv[1:]
if not ipaddress.ip_address(host).is_loopback:
    sys.exit("Redis must bind to loopback.")
try:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        sock.listen(1)
except OSError:
    sys.exit(f"Redis address {host}:{port} unavailable. Leave existing services running. "
             "Choose an unused REDIS_PORT in deployment/config/runtime.env and retry.")
PY
}


# Never send an HTTP or MCP request to an existing listener during installation.
web_preflight() {
    python3 -I - "$WEB_HOST" "$REDIS_PORT" "$WEB_PORT" <<'PY'
import errno
import socket
import sys

host, redis_port, port = sys.argv[1:]
if redis_port == port:
    print("Web and Redis must use different ports.", file=sys.stderr)
    sys.exit(98)
try:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, int(port)))
        sock.listen(1)
except OSError as exc:
    print(f"Cannot bind the StratScorer web service to {host}:{port} ({exc}). "
          f"Inspect the listener with sudo ss -ltnp 'sport = :{port}'. "
          "Check for an SSH tunnel or an old service. See README step 1. "
          "The installer will not stop the listener.", file=sys.stderr)
    sys.exit(98 if exc.errno == errno.EADDRINUSE else 1)
PY
}

# A conflict is recoverable interactively. Fail closed for unattended installs.
choose_alternate_port() {
    local status=$1 answer suggestion=5001
    [[ -t 0 ]] || return 1
    while [[ "$status" == 98 ]]; do
        if [[ "$WEB_PORT" == 5001 || "$REDIS_PORT" == 5001 ]]; then suggestion=5010; fi
        read -r -p "Use another shared web and MCP port? Enter a port such as $suggestion, or press Enter to cancel: " answer || return 1
        [[ -n "$answer" ]] || return 1
        if [[ ! "$answer" =~ ^[1-9][0-9]{3,4}$ ]] || (( answer < 1024 || answer > 65535 )); then
            echo "Enter a TCP port from 1024 to 65535." >&2
            continue
        fi
        WEB_PORT=$answer
        if web_preflight; then
            echo "Using $WEB_HOST:$WEB_PORT for the web interface and MCP. Review your firewall rules."
            return 0
        else
            status=$?
        fi
    done
    return 1
}
