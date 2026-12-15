#!/bin/bash
# Verify paths with the permissions StratScorer's service account actually has.
set -euo pipefail

install_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
service_user=stratscorer
scope="${1:-all}"

if [[ "$#" -gt 1 || ( "$scope" != all && "$scope" != --backtest ) ]]; then
    echo "Usage: sudo bash deployment/check-permissions.sh [--backtest]" >&2
    exit 2
fi

if [[ "$(id -un)" == "$service_user" ]]; then
    as_service=()
elif (( EUID == 0 )); then
    as_service=(runuser -u "$service_user" --)
else
    echo "Run with sudo to check paths as $service_user." >&2
    exit 1
fi

python="$install_dir/.venv/bin/python"
if ! "${as_service[@]}" test -x "$python"; then
    echo "[ERROR] $service_user cannot execute $python." >&2
    echo "Run namei -l $python to find the blocked path. Use a Python 3.12 runtime the service account can access." >&2
    exit 1
fi

cd "$install_dir"
exec "${as_service[@]}" "$python" - "$install_dir" "$scope" <<'PY'
import os
from pathlib import Path
import shlex
import sys

root = Path(sys.argv[1])
scope = sys.argv[2]
read = os.R_OK
search = read | os.X_OK
write = search | os.W_OK
prepare = "sudo bash /opt/ss26/deployment/install.sh --prepare-user-data"


def usable_dir(path, mode):
    return os.path.isdir(path) and os.access(path, mode)


def readable_file(path):
    return os.path.isfile(path) and os.access(path, read)


if scope == "all":
    blocked = [
        root / relative
        for relative in ("data", "logs", "redis", "data/matplotlib",
                         "trade_data_jsons", "strategy_and_config_files")
        if not usable_dir(root / relative, write)
    ]
    for relative in ("app.py", "deployment/config/environment", "deployment/config/redis.conf"):
        if not readable_file(root / relative):
            blocked.append(root / relative)
    if os.path.lexists(root / ".env") and not readable_file(root / ".env"):
        blocked.append(root / ".env")
    db = root / "data/stratscorer.db"
    if os.path.lexists(db) and not (
        readable_file(db) and os.access(db, os.W_OK)
    ):
        blocked.append(db)
    if blocked:
        for path in blocked:
            print(f"[ERROR] Missing or inaccessible to stratscorer: {path}", file=sys.stderr)
            print(f"  Inspect with namei -l {shlex.quote(str(path))}. Grant the service "
                  "account read/write access to runtime data and read access to program files.",
                  file=sys.stderr)
        sys.exit(1)
    print("[OK] StratScorer application and runtime paths are accessible.")

try:
    import CONFIG
except Exception as error:
    print(f"[ERROR] Cannot load StratScorer settings ({type(error).__name__}). "
          "Check CONFIG.py and data/CONFIG.local.py.", file=sys.stderr)
    sys.exit(1)

issues = 0


def report(message, remedy):
    global issues
    issues += 1
    print(f"[WARNING] {message}\n  {remedy}")


freqtrade = Path(CONFIG.ft_dir)
if not usable_dir(freqtrade, search):
    report(f"Freqtrade directory is missing or inaccessible: {freqtrade}.",
           "Install Freqtrade there, or set ft_dir in Admin. Check directory access with namei -l.")
else:
    for executable in (freqtrade / ".venv/bin/python", freqtrade / ".venv/bin/freqtrade"):
        if not os.path.isfile(executable) or not os.access(executable, os.X_OK):
            report(f"stratscorer cannot execute {executable}.",
                   f"Check the virtual environment and symlink permissions with namei -l "
                   f"{shlex.quote(str(executable))}.")

user_data = Path(CONFIG.user_data_dir)
if not usable_dir(user_data, search):
    report(f"Freqtrade user-data directory is missing or inaccessible: {user_data}.",
           f"Provide the directory with read/search access for stratscorer, then run {prepare}.")
else:
    required = ("backtest_results", "data", "hyperopts", "hyperopt_results", "logs",
                "notebooks", "plot", "strategies", "freqaimodels")
    unavailable = [name for name in required if not usable_dir(user_data / name, search)]
    if unavailable:
        report(f"Missing or inaccessible Freqtrade subdirectories: {', '.join(unavailable)}.",
               f"Run {prepare} and check read/search access on any paths still listed.")

    for market, path in (("Spot", CONFIG.spot_cfg), ("Futures", CONFIG.futures_cfg)):
        if not readable_file(path):
            report(f"{market} config is missing or unreadable: {path}.",
                   "Copy in the config and grant stratscorer read access, or set its path in Admin.")

    strategies = Path(CONFIG.strategies_dir)
    if not usable_dir(strategies, search):
        report(f"Strategy directory is missing or inaccessible: {strategies}.",
               f"Run {prepare} for the default directory. For a custom path, check strategies_dir in Admin.")
    elif not usable_dir(strategies, write):
        report(f"Strategy uploads need write access to {strategies}.",
               f"Run {prepare}, or grant stratscorer access to the custom strategy directory.")
    else:
        blocked_strategy = next(
            (path for path in strategies.glob("*.py") if not os.access(path, read | os.W_OK)),
            None,
        )
        if blocked_strategy:
            report(f"An existing strategy cannot be updated: {blocked_strategy}.",
                   f"Run {prepare}, or grant stratscorer read/write access to imported strategies.")

    results = Path(CONFIG.freqtrade_results_dir) / "stratscorer"
    if not usable_dir(results, write):
        report(f"Backtest output directory is missing or not writable: {results}.",
               f"Run {prepare}, then check the configured result path.")

    candle_data = Path(CONFIG.data_dir)
    blocked = []
    if not usable_dir(candle_data, write):
        blocked.append(candle_data)
    else:
        for directory, folders, files in os.walk(candle_data, onerror=lambda error: blocked.append(error.filename)):
            for name in folders:
                path = Path(directory) / name
                if not usable_dir(path, write):
                    blocked.append(path)
            for name in files:
                path = Path(directory) / name
                if not os.access(path, read | os.W_OK):
                    blocked.append(path)
            if blocked:
                break
    if blocked:
        report(f"Candle downloads require read/write access. First blocked path: {blocked[0]}.",
               f"Run {prepare}. For a custom data path, grant stratscorer access there.")

if issues:
    print(f"[WARNING] Found {issues} backtest setup issue(s). Review these before using the affected features.")
else:
    print("[OK] Freqtrade, configs, strategies, and data paths are accessible.")
PY
