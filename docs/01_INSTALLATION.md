# Installation

Examples use the default server port 5000. Substitute the installed `WEB_PORT` in URLs, SSH destinations and firewall rules, including `/mcp`. The installer records an alternate port in `deployment/config/runtime.env`.

**Before installing**, reserve local accounts and SSH access for trusted
administrators. A local connection can change settings, run Python strategies
and manage results. Installation, candle and BTC downloads contact external
services. Optional AI and Discord integrations can transmit research data.
Review the [data controls](04_CONFIGURATION.md) first.

The web unit starts `app.py` using Waitress in the application environment.
The installer verifies that Waitress imports before enabling the unit. The
SDK uses its own interpreter and communicates through a private Unix socket.
Keep the single-process entry point so one supervisor owns the SDK.

The default HTTP listener is `127.0.0.1:5000`. Use a local browser or forward
the port over SSH (`ssh -L 5000:127.0.0.1:5000 user@server`) and browse to
`http://127.0.0.1:5000`. Never forward an untrusted proxy to loopback.
The installer leaves firewall rules unchanged.

## Web startup recovery

The installer checks the configured address and port before changing packages, accounts or services. On a conflict, enter an available port such as 5001 or press Enter to cancel. A separate service can keep its own port. For retired systemd units see README step 1 before installing. An SSH client using local forwarding on that host can make a different installation appear healthy. Start the workstation tunnel on a separate machine.

```bash
sudo ss -ltnp 'sport = :5000'
grep '^APP_VERSION' /opt/ss26/app.py
sudo systemctl show stratscorer-web -p MainPID -p ActiveState
sudo journalctl -u stratscorer-web -n 55 --no-pager -o cat
```

If the journal reports `Address already in use`, identify the listener. Keep any unrelated services running. Close only a confirmed obsolete tunnel, or move its local forward. Check the port again. Never stop an arbitrary process by port number. A working HTTP response alone does not establish which server answered.

If setup already installed and enabled the units and only the web service failed, leave the database, Redis and worker intact. Once the port is free, run the following on the server.

```bash
cd /opt/ss26
sudo systemctl reset-failed stratscorer-web &&
sudo systemctl start stratscorer-web &&
curl --noproxy '*' --retry 20 --retry-connrefused --retry-delay 2 -fsS http://127.0.0.1:5000/healthz &&
sudo bash deployment/health-check.sh &&
sudo bash deployment/check-permissions.sh --backtest
```

Verify the reported version, PID and expected result count. The health check requires permission to inspect the listening process. It skips the MCP probe if it cannot verify the local web service. Redact private details before sharing logs.

## Optional LAN access and Redis selection

The default `WEB_HOST=127.0.0.1` accepts connections from this server only.
To allow other devices on your private LAN, first restrict incoming TCP port
5000 in the host firewall to the trusted LAN. Do not expose this port to the
internet or configure router port forwarding. HTTP carries data without
encryption. The installer leaves your firewall unchanged.

Choose **3** and confirm `FULL LAN` for direct administration without authentication. **Never expose this service to the internet.** Anyone who can reach it can delete data and run uploaded Python code. Choose **2** and confirm `LAN` for read-only access. For manual configuration open the local override file.

```bash
cd /opt/ss26
sudoedit deployment/config/runtime.env
```

Add or replace both settings. Keep any existing Redis settings. Use plain
assignments without quotes or spaces.

```dotenv
WEB_HOST=0.0.0.0
WEB_LAN_ACCESS=read-only
```

This listens on **all IPv4 interfaces**. Only the firewall limits which networks
can connect. For a new installation, continue with the installer below. For an
existing installation with this version of the service unit, restart just the
web service after changing only WEB_HOST.

```bash
sudo systemctl restart stratscorer-web &&
echo "Waiting for StratScorer to start..." &&
sudo bash -ec '
    INSTALL_DIR=/opt/ss26
    source "$INSTALL_DIR/deployment/http-readiness.sh"
    wait_for_http_health
' &&
sudo ss -ltnp 'sport = :5000' &&
ip -br -4 addr show scope global
```

A restart can return before the web server accepts connections. The check waits up to 60 seconds for the installed version. If it fails, run `sudo journalctl -u stratscorer-web -n 55 --no-pager` and resolve the error before continuing.

Look for `0.0.0.0:5000` in the listener output. Choose the IPv4 address of the interface connected to your trusted LAN. Omit the prefix length (such as `/24`) and ignore container bridge addresses. A successful check on `127.0.0.1` alone only confirms local access.

From another trusted device, use the server's actual LAN IPv4 address in
`http://<server-lan-ip>:5000/healthz` and `http://<server-lan-ip>:5000/`.
Look for status `ok` and the results list. Use
`http://<server-lan-ip>:5000/mcp` in the MCP client. Reachable clients can
read results including backtest JSON and use the anonymous read-only MCP
endpoint. Read-only mode denies remote access to `/run` and `/admin` (HTTP 403).
With `WEB_LAN_ACCESS=full`, use those pages directly from your workstation
to upload strategies, start backtests and manage settings, including
[Discord setup](11_ADMINISTRATION.md#discord-integration). Local and read-only
modes support remote administration through an SSH tunnel.

To return to local-only access, set `WEB_HOST=127.0.0.1` and `WEB_LAN_ACCESS=read-only`, restart the web
service and check that another device can no longer reach port 5000.

The installer probes the dedicated Redis address before package or account
changes. On conflict, leave existing Redis services running and choose a free
loopback address and port. See [runtime settings](04_CONFIGURATION.md#systemd-environment).
Only the service account and trusted operators should have local Redis access.

### Redis memory and snapshot checks

CI can start disposable Redis instances on private Unix sockets with
persistence disabled. A warning there does not establish a failure of the
application service. Check the dedicated unit and its configured port
(default 16379, overridden by `deployment/config/runtime.env`).

```bash
sudo journalctl -u stratscorer-redis -b --no-pager | tail -60
cat /proc/sys/vm/overcommit_memory
grep -E 'MemAvailable|SwapFree' /proc/meminfo
systemctl show stratscorer-redis -p MemoryCurrent -p EffectiveMemoryMax
port=16379
redis-cli -h 127.0.0.1 -p "$port" INFO memory | grep -E '^used_memory(_rss)?:'
redis-cli -h 127.0.0.1 -p "$port" INFO persistence | grep '^rdb_'
df -h /opt/ss26/redis
```

With overcommit set to 0 the kernel may refuse a background save under
memory pressure. Record available memory, any tighter service or container
limit, Redis usage and free disk space. Leave room for concurrent backtests
and pages copied while Redis saves. The installer leaves host settings
unchanged.

On an isolated test guest with a dedicated empty instance, record `rdb_saves`
and the memory readings above. Run the following once and repeat the INFO
query until the save finishes. Use the same port and host throughout.

```bash
redis-cli -h 127.0.0.1 -p "$port" SET ss26-check isolated
redis-cli -h 127.0.0.1 -p "$port" BGSAVE
redis-cli -h 127.0.0.1 -p "$port" INFO persistence | grep '^rdb_'
sudo redis-check-rdb /opt/ss26/redis/stratscorer.rdb
```

Require an accepted save, an increased save count, `rdb_bgsave_in_progress:0`,
`rdb_last_bgsave_status:ok` and a valid dump containing the test key.
If a save fails, review the journal, memory limits, disk and permissions
before submitting more jobs. A small successful dump only proves that
the tested workload fitted at that moment.

## Set up the production checkout

For the guided example, [install Freqtrade and create the empty user directory](#add-freqtrade-and-user-data) **before** running the command below. The interactive installer creates the subdirectories and offers to create both dry-run profiles, SampleStrategy and the test settings. Answer yes to the separate candle question to download 5m and 1h data. The [BTC benchmark](#install-the-optional-btc-benchmark) has a separate yes/no prompt, even if you skip the example. Answer **y** to install it. Skipping it or a failed download leaves setup free to continue. You can retry in Admin.

The installer checks the Freqtrade launcher and configuration imports as `stratscorer`. A readable launcher can still refer to a private interpreter or an unreadable package. For the application and MCP environments it uses uv when present on the installer's PATH, otherwise pip. A failed hash check stops installation.

Use a systemd host with sudo access. The installer reuses Python 3.12 if available and otherwise downloads a local runtime into `/opt/ss26/.python-runtime`. Keep the checkout at `/opt/ss26` under the account that will update it. From a reviewed checkout:

```bash
cd /opt/ss26
sudo bash deployment/install.sh
curl --fail http://127.0.0.1:5000/healthz
```

The installer supports Ubuntu, Debian, Arch, and CachyOS. It installs system prerequisites, prepares the Python environment, applies and verifies SQLite migrations in `/opt/ss26/data/stratscorer.db`, installs systemd units, and starts the web app, RQ worker, dedicated Redis service, and backtest reconciler. The app runs directly from the checkout and uses port `5000` on loopback by default. The backup timer is installed for optional activation.

The first interactive prompt offers **1** for a new installation or **0** to exit. On an existing installation it offers **1** to reconfigure, **2** to reinstall the same version, **3** to check for upgrades, **4** to archive and start fresh and **0** to exit. See README step 8 for the preservation boundaries and recovery instructions. Pressing Enter exits. Review the [maintenance procedure](02_UPDATING.md) first. Incomplete installations and unattended replacements are blocked.

Before installing packages, the installer checks for the default Freqtrade executable and user-data directory. If either is missing, it prints manual setup commands. At a terminal, enter `y` to install StratScorer now or press Enter to pause. Non-interactive runs warn and continue. View the commands at any time with `bash deployment/install.sh --help`.

Before starting services, the installer checks the runtime paths as the `stratscorer` service account. Missing or inaccessible core paths stop installation. The same check reports unreadable backtest configs and insufficient access to strategies or candles. Rerun it with `sudo bash deployment/check-permissions.sh`.

Application config stays in the checkout. Put integration secrets in `/opt/ss26/.env` and grant the service account read access. Admin settings are saved under `/opt/ss26/data`. Systemd unit files are installed under `/etc/systemd/system`.

## Install the optional BTC benchmark

Public exports omit historical market data. Before using BTC and regime analysis,
review the [Binance terms](https://www.binance.com/en/terms) and the
[public data documentation](https://github.com/binance/binance-public-data).
From **Admin → Settings → Freqtrade Maintenance**, click **Download / Update BTC Benchmark**
beside the Freqtrade Spot and Futures buttons. Follow progress in Command Output.
This action requires Redis and outbound HTTPS. It does not run Freqtrade.

The first download verifies 112 monthly archives and adds subsequent daily archives.
Later updates fetch only missing days after the last stored candle. Each daily ZIP
must match its Binance SHA-256 checksum. The current UTC day is excluded. If
yesterday's checksum is still unpublished, check the installed date and retry later.
A gap earlier in the series or failed validation stops publication and leaves the
active file unchanged. Updating does not revise previously downloaded prices.

Alternatively, from the installation directory run the following as the service user.

```bash
sudo -u stratscorer .venv/bin/python deployment/download_btc_benchmark.py --update
```

This installs the file if missing or extends it. For first installation only,
`--latest` refuses to replace an existing file. Omitting all flags installs only
the pinned historical series through 2026-11-30 and also refuses replacement.

The standard installation stores the verified file under
`data/BTC_USDT-1d.feather`. The console uses the configured database directory.
For a different directory supply the CLI option `--output /path/to/BTC_USDT-1d.feather`.
Use a directory readable and writable by the service account.
A local download takes precedence over a checkout copy. A custom benchmark path
takes precedence over both and disables the console download.
Admin shows the installed end date and lag even offline. Use the same button or
`--update` command whenever you need newer data.
This replaces the active file atomically after validation and keeps one previous version
with a SHA-256 sidecar. Repeating an identical update preserves that backup.
To restore it once, use the same command with `--rollback` instead of `--update`.
Use the same output path for both operations. Rollback works offline.
These commands apply to the managed file, so keep custom data at a separate path.
On failure check connectivity, free space,
permissions and upstream checksums. Retry only after resolving the cause.
Reload the report to use the new data. See [benchmark coverage](18_REGIME_STRESS_AND_BTC_COMPARISON.md).

## Add Freqtrade and user data

For a fresh Freqtrade checkout, run these commands from your usual sudo-enabled account. If an install already exists, use the [Freqtrade installation guide](https://www.freqtrade.io/en/stable/installation/) for your platform and setup.

```bash
sudo install -d -o "$(id -un)" -g "$(id -gn)" /opt/freqtrade /opt/user_data
git clone --branch 2026.11 --depth 1 https://github.com/freqtrade/freqtrade.git /opt/freqtrade
(
  set -e
  cd /opt/freqtrade
  umask 022
  export UV_NO_CACHE=1 UV_LINK_MODE=copy
  export UV_PYTHON_INSTALL_DIR=/opt/freqtrade/.python-runtime
  bash setup.sh -i
)
/opt/freqtrade/.venv/bin/freqtrade --version
```

Leave `/opt/user_data` empty for the guided example. Skip `freqtrade create-userdir` and `new-config`. Continue with [the production checkout](#set-up-the-production-checkout). If you are restoring an existing workspace, keep its profiles, strategies and market data.

Before submitting backtests, check that the `stratscorer` service account can execute Freqtrade's virtual environment and read your backtest configs and market data. It also needs write access where StratScorer uploads strategies, saves Freqtrade results, and updates market data. Set the spot and futures config paths in the host-managed data/CONFIG.local.py if they differ from the defaults in `CONFIG.py`. Verified backups also expect `spot*.json` and `futures*.json` in `/opt/user_data`.

### If you add `/opt/user_data` after installation

The full installer runs this preparation automatically when `/opt/user_data` already exists. After adding that directory to an existing install, run just the preparation step:

```bash
cd /opt/ss26
sudo bash deployment/install.sh --prepare-user-data
```

The option creates Freqtrade's missing subdirectories and grants the `stratscorer` service account write access to its backtest output directory, the candle data tree at `/opt/user_data/data`, and the default strategy upload directory at `/opt/user_data/strategies/stratscorertested`. New candle and strategy files inherit that access. Rerun this step after copying in files that lack these permissions.

Restart the web and worker services after adding either external directory so systemd recognizes the new paths. Then run the full health check and a small backtest.

```bash
sudo systemctl restart stratscorer-web stratscorer-worker
sudo /opt/ss26/deployment/health-check.sh
```

## First spot backtest on a fresh host

For interactive installation, follow the wizard in step 3 of the checkout’s `README.md` with an empty user directory. Skip the manual profile, strategy and settings steps below if you accepted that example. The following alternative is for manual provisioning.

**Manual provisioning only.** Start with the Freqtrade 2026.11 checkout and empty user directory above. For this alternative, let Freqtrade populate its sample files before the commands that move the sample strategy. Do not run this step when using the guided example.

```bash
/opt/freqtrade/.venv/bin/freqtrade create-userdir --userdir /opt/user_data
```

These local dry-run settings need no exchange credentials. Leave live trading disabled.

On Debian, installing the Redis package can also start the distribution
service on 6379. Check `ss -ltn` and `systemctl status stratscorer-redis`.
StratScorer defaults to its own loopback instance on 16379. Leave any
unrelated services intact. A healthy service check does not guarantee
capacity for a backtest. Check Host Resources and available RAM first.
The default reserve is 3072 MiB and the process group limit is 2560 MiB.
Use a host with sufficient headroom, for example 8 GiB for this small
sequential test. Keep the memory safeguards enabled.

From the account that created the new user directory, create both profiles.
The sample uses spot. The futures file is for the separate short-capable
strategy path and backup checks. Stop if a target already exists.

```bash
cd /opt/user_data
python3 - <<'PY'
import json
from pathlib import Path

for market, pair in [("spot", "BTC/USDT"), ("futures", "BTC/USDT:USDT")]:
    pricing = {"price_side": "same", "use_order_book": True, "order_book_top": 1}
    config = {
        "dry_run": True, "dry_run_wallet": 1000, "max_open_trades": 1,
        "stake_currency": "USDT", "stake_amount": 100, "tradable_balance_ratio": 0.99,
        "trading_mode": market, "timeframe": "1h",
        "exchange": {"name": "binance", "pair_whitelist": [pair], "pair_blacklist": []},
        "pairlists": [{"method": "StaticPairList"}],
        "entry_pricing": pricing, "exit_pricing": pricing,
    }
    if market == "futures":
        config["margin_mode"] = "isolated"
    with Path(market + "2026_config.json").open("x") as output:
        json.dump(config, output, indent=2)
PY
mkdir -p strategies/stratscorertested
mv -n strategies/sample_strategy.py strategies/stratscorertested/SampleStrategy.py
for profile in spot2026_config.json futures2026_config.json; do
    /opt/freqtrade/.venv/bin/freqtrade show-config --userdir /opt/user_data --config "$PWD/$profile" || break
done
```

Check that both profiles validate and that there is only one SampleStrategy.
Complete the StratScorer installation or the late user-data preparation
above. On a clean installation create a small local test range. The following
command runs as the service account and refuses existing files or symlinks.
If you have overrides or saved Admin settings already, review them first.
Admin JSON settings take precedence over the same Python settings.

```bash
cd /opt/ss26
sudo -u stratscorer .venv/bin/python - <<'PY'
from pathlib import Path

with Path("data/CONFIG.local.py").open("x") as output:
    output.write('bt_tf = ["1h", "5m"]\nbt_tr = "20240101-20240401"\n'
                 'data_download_timerange = "20231101-20240401"\nuse_timeframe_detail = False\n')
PY
sudo systemctl restart stratscorer-web stratscorer-worker
sudo bash deployment/check-permissions.sh --backtest
sudo -u stratscorer .venv/bin/python -c 'import CONFIG as c; print(c.bt_tf, c.bt_tr, c.data_download_timerange)'
```

Check the output before downloading. Expect 1h and 5m, January through
March 2024 and candle history starting November 2023 for warm-up. In Admin
run **Download Spot Data** and **List Spot Data**. Check BTC/USDT coverage
for both intervals. A local file may extend beyond the requested window.
Keep shared candles and verify the actual start and end in the result.
If you skipped the BTC benchmark during setup, download it separately in Admin for comparison.

In **Run Backtest**, choose SampleStrategy, **5m** only and **Add results**.
Follow Activity to completion and verify 5m in the archived result and
report. Repeat with **1h**. Compare the trade count and start balance plus
net trade profits to the recorded ending balance. Public data and engine
versions can change the exact result. See [running backtests](05_USING_STRATSCORER.md).

## Develop and release

Develop and test feature branches in a separate checkout. Install test dependencies with `.venv/bin/python -m pip install -r requirements-test.txt`. Run `STRATSCORER_DB_DIR=$(mktemp -d) REDIS_PORT=16382 .venv/bin/python -m pytest tests/` with Python 3.12 and a dedicated development Redis port. For a live development instance, use a separate SQLite directory, Redis queue, writable data paths, and HTTP port. See [Updating](02_UPDATING.md) for releases to the production checkout.

## Remove production services

`deployment/uninstall.sh` stops and removes the production units. The checkout, virtual environment, settings, and data remain under `/opt/ss26`.

## Built-in MCP server

The installer provisions both Python environments automatically. No separate MCP installation or listener is needed. With the shipped MCP_WEB=1 setting the web service exposes anonymous read-only [MCP](19_MCP_SERVER.md) on the trusted web port at /mcp. Every reachable client can read results. Set MCP_WEB=0 and restart the web service to disable the endpoint.
