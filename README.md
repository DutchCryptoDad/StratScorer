# StratScorer

Run Freqtrade backtests on your own Linux server, compare strategies in the Strategy League and inspect trades, equity curves, drawdowns and robustness reports. StratScorer keeps a local SQLite database and archives the evidence behind each result. A read-only MCP endpoint lets compatible assistants query the results.

## Install StratScorer

Follow steps 1–5 for a first BTC/USDT backtest. **No exchange account, AI subscription or API key is required.** Use step 4 to verify or change LAN access. The installer sets up StratScorer and its services. You install Freqtrade and choose your data separately.

[Server setup](#1-prepare-the-server) · [Freqtrade](#2-set-up-freqtrade) · [Install and start](#3-install-and-start-stratscorer) · [LAN access](#4-optional-lan-access) · [Market data and BTC benchmark](#market-data-and-btc-benchmark) · [First backtest](#5-run-your-first-backtest) · [AI keys](#6-optional-ai-analysis) · [MCP and Discord](#7-mcp-and-discord) · [Maintenance](#8-maintenance)

### 1. Prepare the server

This walkthrough uses a fresh Debian 13 server with systemd, Bash, sudo, SSH and internet access. A VM with 4 virtual CPUs, 8 GiB of RAM and 60 GB of disk is a useful starting point for the small sequential example. Larger runs may need more resources. Reserve login access for trusted operators. Local users can change settings and execute Python strategies. Review [outbound data controls](docs/04_CONFIGURATION.md#outbound-data-controls) before enabling integrations.

Run each block on the server as your regular sudo-enabled user unless indicated otherwise. Stop if a command fails. The installer expects the following paths.

| Path | Purpose |
|---|---|
| `/opt/ss26` | StratScorer checkout, application environments and services |
| `/opt/ss26/data` | SQLite database, local settings and private runtime data |
| `/opt/freqtrade` | Separate Freqtrade installation |
| `/opt/user_data` | Freqtrade profiles, strategies, candles and results |

Check the machine and paths first. If you already have StratScorer, go to [maintenance](#8-maintenance) before cloning or changing any files. For a StratScorer-only reinstall, skip creation of existing Freqtrade or user data directories and review [using existing paths](docs/01_INSTALLATION.md#add-freqtrade-and-user-data) before continuing.

```bash
hostnamectl
df -h /opt
free -h
ss -ltn
for p in /opt/ss26 /opt/freqtrade /opt/user_data; do
    if [ -e "$p" ] || [ -L "$p" ]; then echo "STOP. Existing path $p"; fi
done
```

#### Check port 5000 and identify leftover services

The website and MCP share **one TCP port**. The default is **5000**. An SSH forward can make another server appear healthy. Check the listener and installed units even if you have already removed the old checkout.

```bash
sudo ss -ltnp 'sport = :5000'
systemctl list-unit-files 'stratscorer-*' --no-pager
systemctl list-units --all 'stratscorer-*' --no-pager
```

If there is no `LISTEN` row and there are no old StratScorer units, continue to the prerequisites. Otherwise read the process name and `pid=` number. Replace `12345` with that number. Keep process arguments private.

```bash
/usr/bin/ps -ww -p 12345 -o pid,ppid,user,tty,args
sudo systemctl status 12345 --no-pager -n 0
sudo systemctl show stratscorer-web.service -p MainPID -p FragmentPath -p ExecStart
```

- **Another application or an unknown process** — leave it running. The interactive installer can test another port in step 3. Never kill a process just because it owns a port.
- **SSH** — check the forwarding arguments and the owner. Close a known obsolete tunnel in its original terminal with Ctrl+C. For a confirmed background tunnel, recheck its PID and command immediately before sending `kill -TERM 12345` as its owner. Leave your login session open.
- **Existing StratScorer with data** — use [maintenance](#8-maintenance). Do not remove its units or clone over its checkout.
- **Old StratScorer checkout deliberately deleted** — use the cleanup below only after confirming the units point to that retired installation. A different HTTP port cannot resolve conflicting unit names, Redis or database paths.

#### Clean up only a retired StratScorer installation

First make sure no jobs, backups or restores are active. Inspect the unit files and their paths. If you still need any data, recover it before proceeding. To stop the confirmed old web service and prevent it starting at boot, use the following commands.

```bash
sudo systemctl disable --now stratscorer-web.service
sudo ss -ltnp 'sport = :5000'
```

Skip that command if the web unit is absent. Stop the retired timers, worker and dedicated Redis before reusing the path. Run only the commands for units that exist. Inspect old Redis units first, especially their `ExecStop` setting. Never stop a shared Redis server.

```bash
sudo systemctl cat stratscorer-redis.service
sudo systemctl disable --now stratscorer-backup.timer stratscorer-reconciler.timer
sudo systemctl disable --now stratscorer-worker.service
sudo systemctl disable --now stratscorer-redis.service
```

Disabling leaves the installed unit files in place. From a trusted StratScorer checkout run the following **once**, before starting the new installer. If the original checkout is gone, use another verified copy or finish the clone below first. The removal script targets the standard StratScorer units under `/etc/systemd/system` and preserves application files and user data.

```bash
sudo bash deployment/uninstall.sh
systemctl list-unit-files 'stratscorer-*' --no-pager
sudo ss -ltnp 'sport = :5000'
```

If units remain, inspect their `FragmentPath` or drop-ins before proceeding. An unrelated listener can stay on port 5000. If the installer reports an incomplete installation, check for leftover units **and** existing database files. Do not delete the database to bypass this check.

#### Install prerequisites and clone

On an empty server, install prerequisites and prepare the checkout directory.

```bash
sudo apt-get update
sudo apt-get install -y git nano curl ca-certificates python3 python3-pip python3-venv
sudo install -d -o "$(id -un)" -g "$(id -gn)" /opt/ss26
```

Clone the repository into the empty directory. If you already have the intended checkout at `/opt/ss26`, skip the clone and confirm its identity with the remaining commands.

```bash
git clone --branch main --single-branch https://github.com/DutchCryptoDad/StratScorer.git /opt/ss26
cd /opt/ss26
git status -sb
git log -1 --oneline
```

If the cleanup above required this clone, now run `sudo bash deployment/uninstall.sh` from this directory and repeat the unit check before step 2.

### 2. Set up Freqtrade

**Already have Freqtrade and user data?** Keep both directories. Verify `/opt/freqtrade/.venv/bin/freqtrade --version` and check the existing profiles and permissions. If these are ready, skip the installation block below and continue to step 3.

Run this step as your regular user. Freqtrade 2026.11 automatically uses pip when uv is absent and `uv pip` when uv is on your PATH. You do not need to install uv. The `UV_` settings below apply only to the Freqtrade setup process. They keep managed Python outside private home directories and prevent reuse of cached packages that only their owner can read.

The example uses Freqtrade 2026.11 for reproducibility. Keep both external directories separate from StratScorer. Follow the installer prompts for a backtesting setup. Do not start a trading bot.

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

#### How StratScorer sets up Freqtrade user data

**For a fresh installation, leave `/opt/user_data` empty until step 3.** The first command above creates the top-level directory under your account. Skip `freqtrade create-userdir` and `freqtrade new-config` for the guided example.

In step 3, the StratScorer installer creates the following directories and sets up access for the `stratscorer` service account, even if you decline the example.

```text
/opt/user_data/
├── backtest_results/
│   └── stratscorer/
├── data/
├── freqaimodels/
├── hyperopt_results/
├── hyperopts/
├── logs/
├── notebooks/
├── plot/
└── strategies/
    └── stratscorertested/
```

Press **Enter** at **Prepare SampleStrategy** to copy `SampleStrategy.py` into `strategies/stratscorertested/` and let the installer create and validate both dry-run profiles, `spot2026_config.json` and `futures2026_config.json`, in `/opt/user_data/`. The installer asks separately before downloading candles.

**Already have profiles, candles or strategies?** Keep your files. The installer may skip the example. With existing default profiles you may still be offered the short test range. See the [manual setup](docs/01_INSTALLATION.md#first-spot-backtest-on-a-fresh-host) for alternatives.

#### Check Freqtrade access and recover a private uv runtime

The service account needs to execute the interpreter behind the launcher. A successful version check as the checkout owner alone can miss this. The setup command above sets `UV_PYTHON_INSTALL_DIR` so managed Python installations stay outside private home directories. Run these checks before continuing.

```bash
cd /opt/freqtrade
namei -l .venv/bin/python
if id stratscorer >/dev/null 2>&1; then
    sudo -u stratscorer /opt/freqtrade/.venv/bin/freqtrade --version
    sudo -u stratscorer /opt/freqtrade/.venv/bin/python -IB -c 'from freqtrade.configuration import sanitize_config'
fi
```

If the interpreter points into a private home and the service cannot run it, keep that home private. Do not grant access to it or use recursive permission changes. A successful `--version` check alone cannot verify all packages. The second check imports the configuration module used by `show-config` and prints nothing on success. If it reports a permission error under `site-packages`, check the package file and its parent directories. The installer performs both checks after creating the service account, before writing the example files.

**Recovery for a fresh, dedicated Freqtrade 2026.11 checkout using uv and Python 3.13 only.** Run as the checkout owner. This preserves the previous environment as `.venv-before-lan-setup` and installs the base backtesting dependencies. For a shared or customized Freqtrade deployment, coordinate with its owner and preserve any extra packages. Check that the checkout and its parent directories are trusted before installing.

```bash
(
  set -eu
  cd /opt/freqtrade
  umask 022
  export UV_NO_CACHE=1 UV_LINK_MODE=copy
  export UV_PYTHON_INSTALL_DIR=/opt/freqtrade/.python-runtime
  uv python install --no-bin 3.13
  test ! -e .venv-before-lan-setup
  test ! -L .venv-before-lan-setup
  mv -T .venv .venv-before-lan-setup
  uv venv --managed-python --python 3.13 .venv
  uv pip install --python .venv/bin/python -r requirements.txt -e .
  .venv/bin/freqtrade --version
  if id stratscorer >/dev/null 2>&1; then
    sudo -u stratscorer /opt/freqtrade/.venv/bin/freqtrade --version
    sudo -u stratscorer /opt/freqtrade/.venv/bin/python -IB -c 'from freqtrade.configuration import sanitize_config'
  fi
)
```

Continue only after the checks succeed. To restore the saved environment after a failed rebuild, move the incomplete `.venv` aside under a free name and rename `.venv-before-lan-setup` back to `.venv`. If a previous installer stopped during profile validation, leave the files in place. Rerun step 3 and choose **Resume** for an unchanged example with no candle data. The installer validates both profiles again and asks before downloading.

### 3. Install and start StratScorer

Run the installer from the checkout. It prepares Python 3.12, the application and MCP virtual environments, the service account, SQLite migrations, Redis, the RQ worker, the web service and the scheduled job reconciler. Review any permission or missing-file warnings before starting a backtest.

**Python package installation.** For both StratScorer and MCP, installation and updates use `uv pip` if the installer can find `uv` on its PATH. Otherwise they use the virtual environment’s pip. The installer prints its choice for each requirements file. `sudo` can have a different PATH from your login shell, so Freqtrade and StratScorer may choose different tools. Keep the default sudo PATH. Both methods require pinned wheel hashes and stop on failure. If Python 3.12 is missing, the installer also uses uv to fetch it, temporarily bootstrapping uv when needed.

Run the installer in an interactive terminal. **The first prompt chooses what to do with this machine.** Press Enter or choose **0** to exit. If existing services or a database are detected, see [maintenance](#8-maintenance).

For a first local test choose **1** to install, **1** for local access, **1** for disabled AI, **No** for Discord, **Yes** for the example and **Yes** for candles.

For full control from your workstation, choose **3** at **Web access** and type `FULL LAN` once during installation. Open `http://<server-ip>:5000/run` and `http://<server-ip>:5000/admin` directly. No login or SSH tunnel is required. Substitute your chosen port if it differs.

> **DANGER — NEVER EXPOSE STRATSCORER TO THE INTERNET.**
> Both LAN modes listen on all IPv4 interfaces over unencrypted HTTP. Full access lets anyone who can reach the port change settings, delete data, upload Python strategies and run code as the service account. Use only on a fully trusted private network behind a firewall. Do not use router port forwarding or a public proxy. The installer leaves the firewall unchanged.

| Question | What the installer does |
|---|---|
| Installation | **1** starts a fresh installation only when no previous database or installed service units are present. |
| 1 — Local access only (default) | Full web controls on the server or via SSH forwarding. |
| 2 — Trusted LAN, read-only | Type `LAN`. Devices on the network can read results. Administration stays local. |
| 3 — Trusted LAN, full access | Type `FULL LAN`. All reachable clients get full web controls without authentication. The shared MCP endpoint stays read-only. |
| Port conflict (only when detected) | Enter **5001** or another free port from 1024 through 65535. The installer tests each choice on the selected address. Enter alone cancels. The Redis port cannot be shared. Unattended installs stop on a conflict. |
| AI | Default disabled. For ChatGPT (OpenAI API), Claude (Anthropic API) or OpenRouter enter a model ID and API key. For local Ollama enter an installed model ID and optionally a key. Other keeps AI disabled and points to step 6. |
| Discord | Default off. If enabled, paste a full webhook URL for a channel authorized to receive reports. |
| First backtest | Default yes on a fresh setup. Creates spot and futures dry-run profiles, SampleStrategy, 5m and 1h intervals, a 1,000 USDT wallet and a January–March 2024 test range. No trades or jobs are started. |
| Spot candles | Explicit yes downloads Binance BTC/USDT from November 2023 for warm-up through March 2024. Review the [data terms](THIRD_PARTY.md) first. If declined or unavailable, use step 5. |
| BTC benchmark | Answer **y** to install daily BTC/USDT data for comparisons and market regimes. This [separate download](#market-data-and-btc-benchmark) defaults to no. If it fails, setup continues and you can retry in Admin. |

Keys and webhook input are hidden. The installer saves them in `.env` with mode 0640, readable by the checkout owner and service group. It sends no test messages or model requests. Existing `.env` and Discord overrides are preserved. Choosing another port saves `WEB_PORT` in `deployment/config/runtime.env` while retaining other entries. Noninteractive input skips the prompts on a new host and refuses to replace an existing installation.

```bash
cd /opt/ss26
sudo bash deployment/install.sh
```

After the installation reports success, run the checks separately. The following commands read the saved server port. **Use your selected port wherever 5000 appears in later examples**, including firewall rules, browser URLs and the server side of an SSH tunnel. The installer leaves the firewall unchanged.

```bash
WEB_PORT=$(bash -ec '
    INSTALL_DIR=/opt/ss26
    source "$INSTALL_DIR/deployment/runtime.sh"
    load_runtime
    echo "$WEB_PORT"
') &&
echo "Shared HTTP and MCP port $WEB_PORT" &&
curl --noproxy '*' --retry 20 --retry-connrefused --retry-delay 2 -fsS "http://127.0.0.1:$WEB_PORT/healthz" &&
sudo bash deployment/health-check.sh &&
sudo bash deployment/check-permissions.sh --backtest
```

Check that the version returned by `/healthz` matches `APP_VERSION` in `app.py`. If installation stops, resolve the error before continuing. For a port conflict after service setup, see [web startup recovery](docs/01_INSTALLATION.md#web-startup-recovery). Check the web service, worker, dedicated Redis on loopback port 16379, reconciler timer and MCP. A distribution Redis service may also be present. Leave unrelated instances alone. Check available memory before running jobs.

**Only for remote administration in modes 1 and 2**, open an SSH tunnel from a trusted workstation. Skip this step if your browser runs on the server itself. Replace USER and SERVER with the actual login name and host. Keep workstation port 5500 free. If you picked 5001 on the server, use `ssh -N -L 127.0.0.1:5500:127.0.0.1:5001 USER@SERVER` instead.

```bash
ssh -N -L 127.0.0.1:5500:127.0.0.1:5000 USER@SERVER
```

Through the tunnel open http://127.0.0.1:5500/ and http://127.0.0.1:5500/admin. On the server itself use port 5000. Confirm that a new database has no results. Local access permits administration, including running Python strategies. Do not forward a public proxy to loopback.

### 4. Optional LAN access

The commands below assume port 5000. Substitute the chosen port in listener checks and URLs. Keep the default loopback binding if SSH is sufficient. For direct access from trusted LAN clients, restrict inbound TCP 5000 to trusted devices at the firewall first. The installer leaves firewall rules unchanged. This setting binds to every IPv4 interface. HTTP is unencrypted. Avoid internet exposure and router port forwarding. Any reachable client can read results including backtest JSON and the shared read-only MCP service.

**If you confirmed either LAN mode during setup**, skip editing and restarting. Run `sudo ss -ltnp 'sport = :5000'` and `ip -br -4 addr show scope global` and proceed to the listener check below.

To change access later, run `sudo bash deployment/install.sh` on the installed system and choose **Reconfigure**. Select the web mode, confirm the warning if prompted, press Enter to keep other settings and confirm with `APPLY`. Existing LAN installations stay read-only until full access is explicitly selected.

Alternatively, to enable LAN manually as the checkout owner, edit the local service override. Preserve existing WEB_PORT and Redis entries. In nano, save with Ctrl+O and Enter, then exit with Ctrl+X.

```bash
cd /opt/ss26
(umask 077 && nano deployment/config/runtime.env)
```

Add or replace these two lines with no spaces or quotes.

```dotenv
WEB_HOST=0.0.0.0
WEB_LAN_ACCESS=read-only
```

For the same full control as option 3, set `WEB_LAN_ACCESS=full` only after reviewing the warning in step 3.

```bash
sudo chown "$(id -un):stratscorer" deployment/config/runtime.env &&
sudo chmod 640 deployment/config/runtime.env &&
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

On **another device on the same LAN**, open `http://<server-ip>:5000/healthz` and check for `"status":"ok"` and the installed version. Then open `http://<server-ip>:5000/`. If local access works but the LAN check fails, check the selected interface and firewall rules. In mode 2, direct LAN requests to `/run` and `/admin` return HTTP 403.

**For your first backtest in mode 3**, open `http://<server-ip>:5000/run` directly. For your own trusted Python strategy, choose **Upload files**, then **Select uploaded**, choose **5m** and select **Add results**. For the supplied example follow step 5. In modes 1 and 2 use http://127.0.0.1:5000/run on the server or http://127.0.0.1:5500/run through the tunnel. To return to local access set `WEB_HOST=127.0.0.1` and `WEB_LAN_ACCESS=read-only` and restart the web service.

### 5. Run your first backtest

If you accepted the example, the installer has already created `/opt/user_data/spot2026_config.json`, `/opt/user_data/futures2026_config.json`, `strategies/stratscorertested/SampleStrategy.py` under the user directory and `/opt/ss26/data/CONFIG.local.py`. If skipped, follow the [manual example](docs/01_INSTALLATION.md#first-spot-backtest-on-a-fresh-host) on a fresh workspace or use your own validated profiles.

#### Market data and BTC benchmark

**Already ran SampleStrategy successfully?** Your backtest candles are in place. To enable the BTC comparison and related MCP analyses, follow the second row only.

Open **Admin → Settings → Freqtrade Maintenance**. Downloads contact external services. Review the [data terms](THIRD_PARTY.md) first.

| Goal | What to do |
|---|---|
| **Run the example backtests** — required | Choose **List Spot Data**. Check BTC/USDT on **5m and 1h** from November 2023 for warm-up through March 2024. If data is missing, choose **Download Spot Data** and check again. |
| **Enable the BTC benchmark and related analyses** — optional for backtests | Choose **Download / Update BTC Benchmark**. This separate daily Binance BTC/USDT dataset is required by the MCP tools `get_btc_benchmark`, `get_market_regime_analysis` and `analyze_robustness`. |

Check **Installed through** in Admin. Use the same button again to append missing closed UTC days. Binance may publish yesterday’s data later. If the file is current, it stays unchanged. You can use the benchmark with saved results without rerunning the backtests.

#### Run SampleStrategy

1. Open **Run Backtest** and select **SampleStrategy**.
2. Select **5m** only and choose **Add results**. Leaving the selection empty can run all configured intervals.
3. Follow **Activity** until the job finishes. Open the report and verify the executed timeframe.
4. Repeat with **1h** only. Compare the reports and the Strategy League.

The reference runs started with 1,000 USDT and produced 43 trades on 5m and 10 on 1h. Market data, fees, dates and engine versions can change the results. If a run stalls, check Host Resources and worker logs. The default reserve is 3,072 MiB and the process group limit is 2,560 MiB.

### 6. Optional AI analysis

Initial backtests and MCP do not require model keys. If the wizard already created `.env`, skip the next block. Otherwise, to use the shipped disabled template, create the private file once. Never overwrite an existing .env or copy live credentials into a test system.

```bash
cd /opt/ss26
(set -C; umask 077; cat .env.example > .env) &&
sudo chown "$(id -un):stratscorer" .env &&
sudo chmod 640 .env
```

Edit the file with `nano /opt/ss26/.env`. Select one provider and configure the corresponding variables. Replace any model examples with identifiers available to your account.

| AI_PROVIDER | Variables |
|---|---|
| disabled | No AI requests |
| openrouter | OPENROUTER_API_KEY, OPENROUTER_MODEL |
| openai | OPENAI_API_KEY, OPENAI_MODEL |
| anthropic | ANTHROPIC_API_KEY, ANTHROPIC_MODEL |
| local | OLLAMA_BASE_URL, OLLAMA_MODEL and optional OLLAMA_API_KEY |

**Other providers.** For a model available through OpenRouter, select `openrouter` and use the exact catalog ID for both `OPENROUTER_MODEL` and `OPENROUTER_MODEL_CHOICES`. For a separate trusted Ollama server set `OLLAMA_BASE_URL` to its base URL. A different protocol requires adding support in `ai_providers.py` and `ai_config.py`. Leave AI disabled until supported. For OpenAI and Anthropic update the corresponding `_SIMPLE_MODEL` alongside `_MODEL` when changing models.

For OpenRouter, edit these entries in the copied template. Replace both placeholders locally. Review the fallback list before allowing automatic retries.

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=<your-private-key>
OPENROUTER_MODEL=<provider/model-id>
AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=false
OPENROUTER_FALLBACK_MODELS=
```

For Ollama, start your local model service separately, set `AI_PROVIDER=local` and choose an installed model. The default endpoint is `http://localhost:11434`.

Keep `AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=false`. Cloud requests can still include trading metrics and derived rules. Review model costs, retention, fallback models and limits in [the OpenRouter guide](docs/16_OPENROUTER_SETUP_AND_TESTING.md) before sending anything. Keep credentials out of Git, logs and support messages.

```bash
sudo systemctl restart stratscorer-web
```

Open Admin and check the masked AI configuration. For OpenRouter use **Refresh Model Capabilities**. **Test AI Connection** can contact the provider. **Test Full Narrative** can incur charges. Use **AI Analysis** on a saved report when ready.

### 7. MCP and Discord

The web service enables MCP by default on the same port as the website. Every client that can reach `/mcp` can read results without a token. The shared endpoint excludes strategy source and write actions. Test locally from the checkout.

```bash
cd /opt/ss26
sudo bash deployment/check-mcp.sh
```

Example Codex configuration using the workstation tunnel from step 3. For direct LAN access use the server IP and selected port, for example `http://SERVER_IP:5001/mcp`.

```toml
[mcp_servers.stratscorer]
url = "http://127.0.0.1:5500/mcp"
startup_timeout_sec = 20.0
tool_timeout_sec = 120.0
```

For Discord use Admin → Settings → Discord Integration. The full HTTPS webhook URL is a secret. Enable delivery only for an authorized channel. Use **Send Test Message** only when ready to post to that channel. See [Discord integration](docs/11_ADMINISTRATION.md#discord-integration).

### 8. Maintenance

When you are ready to use your own strategies, review the Python code first. Place trusted strategies in `/opt/user_data/strategies/stratscorertested/`. Choose timeframes, test dates and the detail interval in **Admin → Settings**. Download candles for every pair and interval, including the warm-up period. Restart the web and worker services after saving settings, once the queue is idle.

| Setting | Where to change it |
|---|---|
| Freqtrade paths and Python overrides | `data/CONFIG.local.py` |
| Saved backtest settings | Admin, which takes precedence over matching Python settings |
| Web binding and Redis selection | `deployment/config/runtime.env` |
| AI provider and API keys | `.env` |
| Discord webhook | Admin → Settings → Discord Integration |

Keep local settings, credentials and generated data out of Git. Leave the default network binding in place unless you need LAN access. For start-up problems, inspect services and logs locally. Redact sensitive details before sharing logs.

```bash
cd /opt/ss26
sudo bash deployment/health-check.sh
sudo journalctl -u stratscorer-web -u stratscorer-worker -n 50 --no-pager
```

The backup timer is installed but initially disabled. Choose a separate backup volume and verify the actual destination before enabling it. Follow the [backup and restore guide](docs/12_BACKUP_AND_RESTORE.md) to test recovery on an isolated copy. Back up Freqtrade and candle data separately. Extra files can survive restoration. Use a full VM snapshot for an exact rollback. Check the web page, report, API and MCP after any recovery.

#### Reconfigure, reinstall, upgrade or start fresh

Run the following from the installed checkout as its owner. Leave the current branch and working files intact. Do not pull or clone over a live installation. The installer checks the SQLite file, local Python environment and installed systemd units under the standard paths. If these disagree, inspect the [recovery guide](docs/12_BACKUP_AND_RESTORE.md) before making changes.

```bash
cd /opt/ss26
git status -sb
sudo bash deployment/install.sh
```

| Choice | Effect |
|---|---|
| **0** or Enter | Exit without fetching or changing anything. |
| **1** Reconfigure | Change selected settings without reinstalling. Review the file names and type `APPLY`. |
| **2** Reinstall | Keep the current revision, rebuild both Python environments and reinstall the packaged service units. Type `REINSTALL` to confirm. This preserves application data and local settings. It cannot repair edited source files. |
| **3** Check for an upgrade | On a clean `main` branch fetch `origin/main`, require a fast-forward and compare the release dates and letter suffixes in `APP_VERSION`. Only a higher version offers the `UPGRADE` confirmation. Fetching updates Git metadata even if you cancel. |
| **4** Archive and start fresh | Type `ARCHIVE` to keep a private copy of the old installation and run the first-use wizard on a new checkout of the same revision. |

Before confirming, drain the queue, prevent new jobs, take a VM snapshot and verify the displayed commit against the trusted release. If the web service is running, its listener and version must match the checkout. All four actions that change an installation require a verified backup, including the spot and futures profiles. Expect downtime. Reinstall and upgrade rebuild Python environments, run migrations, verify scores and replace packaged units. Keep customizations in systemd drop-ins. If a later step fails, services may remain stopped. Follow the [update and rollback guide](docs/02_UPDATING.md). After success run `sudo bash deployment/health-check.sh` and `sudo bash deployment/check-permissions.sh --backtest`.

#### Change selected settings (option 1)

Use this option on a healthy server to revisit the wizard. Press Enter at a category prompt to leave that category alone. You can change local or LAN access, AI provider and model, Discord delivery, Freqtrade profile selection and backtest defaults. For cloud AI a blank key reuses an existing key for that provider. Changing provider does not erase old credentials. Remove retired keys from `.env` separately. For Discord, disabling saves an Admin override that takes precedence over the environment. Enabling requires the full webhook URL. Keys and URLs are hidden.

Choose existing `spot*.json` and `futures*.json` file names inside `/opt/user_data`. The wizard validates them with Freqtrade and records the selections in `data/CONFIG.local.py`. It leaves external files in place. Enter intervals separated by spaces and a date range such as `20240101-20240401`. These backtest defaults are saved in `data/backtest-settings.json` and take precedence over the Python settings. After `APPLY` the web service and worker restart. Reconnect through SSH if you turned LAN access off. No messages, model requests or backtests are started by these settings prompts.

#### Test a clean StratScorer installation on an existing host (option 4)

Use this when you want a new application database and a full set of first-run questions. For a test of the **entire machine** including Freqtrade installation and sample creation, use a fresh VM and start at step 1. Never delete an existing Freqtrade workspace to make the sample prompt appear.

1. Take a VM snapshot. Finish all jobs and downloads. Check free space for the backup, old installation and new Python environments. Use a clean, healthy checkout with standard packaged units. Mounted paths inside the installation and custom unit files or drop-ins require manual review.
2. Run `cd /opt/ss26` and `sudo bash deployment/install.sh`. Select **4** and type `ARCHIVE`. Copy the printed recovery path. The installer verifies a backup, stops services and moves the whole checkout to `/opt/ss26-archive.RANDOM/ss26` under a private parent directory. This includes the old database, Redis files, secrets, backups and Git history. Keep that archive protected. It is on the same host and does not protect against disk loss.
3. The installer checks out the same commit locally, then asks about network access, AI and Discord. The new installation starts without previous results, tokens, keys or overrides. Re-enter any required credentials. The backup timer remains disabled until you review the destination.
4. External Freqtrade and user data remain in place. Normal installation permissions and ACLs apply. With existing default spot and futures profiles you can accept a short 5m/1h test range. No strategy, profile or candle is replaced. Check your available strategies and dates in Admin. On an empty workspace the sample and optional download prompts from step 3 appear instead.
5. Your original shell may still be inside the archive. Open a new shell or explicitly change directories before checking the new install.

```bash
cd / && cd /opt/ss26
git status -sb
WEB_PORT=$(bash -ec '
    INSTALL_DIR=/opt/ss26
    source "$INSTALL_DIR/deployment/runtime.sh"
    load_runtime
    echo "$WEB_PORT"
') &&
curl --noproxy '*' -fsS "http://127.0.0.1:$WEB_PORT/healthz"
sudo bash deployment/health-check.sh
sudo bash deployment/check-permissions.sh --backtest
```

Confirm the release, empty results and network settings. Follow step 5 to run a backtest. Keep the archive until you have verified results and a new backup. If setup fails during the switch, the installer attempts to put the original checkout back and restart it. A partial replacement may remain under `incomplete` in the archive directory. Check the active version and database before retrying. Power loss, failed recovery or external changes may require the VM snapshot or the [restore guide](docs/12_BACKUP_AND_RESTORE.md).

**Independent test releases only.** An older installer may lack this menu. For a test host on `candidate-vYYYYMMDDx` or its `-readme` variant, clone the reviewed newer `candidate-vYYYYMMDDx` branch from exactly the same origin into a separate empty `/opt/ss26-next` directory as the checkout owner. Verify the commit before running `sudo bash /opt/ss26-next/deployment/install.sh`. Choose **3**. After confirmation and backup the installer creates a new local branch in `/opt/ss26` and leaves the previous branch available. Switching back alone does not roll back database changes. This route cannot replace `main`.

## More information

- [Installation and alternative setups](docs/01_INSTALLATION.md)
- [Configuration](docs/04_CONFIGURATION.md) and [administration](docs/11_ADMINISTRATION.md)
- [Using StratScorer](docs/05_USING_STRATSCORER.md) and [scoring](docs/08_SCORING_V2.md)
- [AI analysis](docs/09_AI_ANALYSIS.md) and [OpenRouter setup](docs/16_OPENROUTER_SETUP_AND_TESTING.md)
- [MCP server](docs/19_MCP_SERVER.md) and [LAN client examples](clients/lan/LEESMIJ.md)
- [Troubleshooting](docs/13_OPERATIONS_AND_TROUBLESHOOTING.md) and [documentation index](docs/START_HERE.md)
- [Contributing and running tests](CONTRIBUTING.md) and [reporting security issues](SECURITY.md)

Backtests describe historical performance. Scores and reports cannot establish future profitability.

## License

Copyright (C) 2026 DutchCryptoDad

StratScorer's original code, documentation and favicon are licensed under the
[GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`).
See [COPYRIGHT](COPYRIGHT) for attribution and the scope of this grant.
See [third-party notices](THIRD_PARTY.md) for Apache ECharts, D3 and data sources.

If you modify StratScorer and let users interact with that version over a
network, prominently offer those users free access to the corresponding
source of your version as described in section 13 of the license.
