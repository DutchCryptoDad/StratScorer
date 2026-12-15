# Inspect the standard installation before prompting for any configuration.
installation_state() {
    local root=$1 units=$2 file present=0
    for file in "$root"/{data,db}/stratscorer.db* "$units"/stratscorer-*.{service,timer}; do
        if [[ -e "$file" || -L "$file" ]]; then present=1; break; fi
    done
    if [[ -s "$root/data/stratscorer.db" && ! -L "$root/data/stratscorer.db" &&
          ! -e "$root/db/stratscorer.db" && -x "$root/.venv/bin/python" &&
          -f "$root/app.py" && -f "$units/stratscorer-web.service" &&
          -f "$units/stratscorer-worker.service" && -f "$units/stratscorer-redis.service" ]]; then
        echo installed
    elif (( present )); then
        echo incomplete
    else
        echo fresh
    fi
}

# Read a literal release identifier without running application code.
release_version() {
    python3 -IB -c '
import datetime, re, sys
matches = re.findall(r"^APP_VERSION = \"(v[0-9]{8}[a-z])\"$", sys.stdin.read(), re.M)
if len(matches) != 1:
    sys.exit("Missing or ambiguous StratScorer version.")
try:
    datetime.datetime.strptime(matches[0][1:9], "%Y%m%d")
except ValueError:
    sys.exit("Invalid StratScorer release date.")
print(matches[0])
'
}

select_installation() {
    local root=$1 units=$2 state choice version
    state=$(installation_state "$root" "$units") || return 1
    if [[ "$state" == incomplete ]]; then
        echo "Incomplete installation detected. Inspect existing data and systemd units. If the old checkout was deleted, see README step 1 for leftover services. Otherwise see docs/12_BACKUP_AND_RESTORE.md." >&2
        return 1
    fi
    if [[ "$state" == fresh && "$root" != "$INSTALL_DIR" ]]; then
        echo "Start a fresh installation from $root." >&2
        return 1
    fi
    if [[ ! -t 0 ]]; then
        if [[ "$state" != fresh ]]; then
            echo "Existing installation. Use a terminal to choose maintenance or run deployment/update.sh." >&2
            return 1
        fi
        return 0
    fi
    version=$(release_version < "$root/app.py") || return 1
    if [[ "$state" == fresh ]]; then
        echo "New StratScorer checkout $version at $root"
        read -r -p "[1] New installation  [0] Exit (default): " choice || return 1
        if [[ "$choice" == 1 ]]; then return 0; fi
    else
        echo "Existing StratScorer installation at $root (checkout $version)"
        if [[ "$root" == "$INSTALL_DIR" ]]; then
            echo "1  Reconfigure network, AI, Discord and backtests"
            echo "4  Archive this installation and start fresh"
        fi
        echo "2  Reinstall this version (rebuild Python environments and service units)"
        echo "3  Check for a newer release and offer an upgrade"
        echo "0  Exit without changes (default)"
        read -r -p "Choose [0]: " choice || return 1
        case "$choice" in
            1|4)
                if [[ "$root" == "$INSTALL_DIR" ]]; then
                    exec bash "$INSTALL_DIR/deployment/maintenance-wizard.sh" "$choice"
                fi ;;
            2) exec bash "$INSTALL_DIR/deployment/update.sh" --reinstall ;;
            3) exec bash "$INSTALL_DIR/deployment/update.sh" --guided ;;
        esac
    fi
    echo "Installation cancelled. No changes made."
    exit 0
}
