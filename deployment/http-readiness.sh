# Check the actual IPv4 listener before querying a potentially unrelated server.
web_listener_matches_service() {
    local pid sockets
    source "$(dirname -- "$BASH_SOURCE")/runtime.sh" || return 1
    load_runtime || return 1
    systemctl is-active --quiet stratscorer-web || return 1
    pid=$(systemctl show stratscorer-web --property=MainPID --value) || return 1
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    sockets=$(ss -H -4 -ltnp "sport = :$WEB_PORT") || return 1
    awk -v port="$WEB_PORT" -v owner="pid=$pid," '
        $4 == ("127.0.0.1:" port) || $4 == ("0.0.0.0:" port) {
            count++
            if (index($0, owner)) owned++
        }
        END { exit !(count == 1 && owned == 1) }
    ' <<< "$sockets"
}

web_health_matches_installation() {
    local expected_version
    expected_version=$(sed -n 's/^APP_VERSION = "\([^"]*\)"$/\1/p' "$INSTALL_DIR/app.py")
    [[ -n "$expected_version" ]] || return 1
    web_listener_matches_service || return 1
    local response
    response=$(curl --fail --silent --show-error --max-time 2 --noproxy '*' \
        "http://127.0.0.1:$WEB_PORT/healthz") || return 1
    "$INSTALL_DIR/.venv/bin/python" -I -c '
import json
import sys

try:
    health = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
sys.exit(health != {"status": "ok", "version": sys.argv[1]})
' "$expected_version" <<< "$response"
}

wait_for_http_health() {
    local deadline=$((SECONDS + 60))
    while (( SECONDS < deadline )); do
        if web_health_matches_installation; then
            return 0
        fi
        sleep 2
    done
    echo "Check stratscorer-web, its version and port ownership with sudo ss -ltnp 'sport = :$WEB_PORT'." >&2
    return 1
}
