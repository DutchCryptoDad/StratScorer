# Updating after code changes

Examples use the default server port 5000. Substitute the installed `WEB_PORT` in URLs, SSH destinations and firewall rules, including `/mcp`. The installer records an alternate port in `deployment/config/runtime.env`.

## Guided maintenance

Run `sudo bash deployment/install.sh` in the existing checkout before changing branches. **0** exits. **1** changes selected settings after `APPLY`. **4** archives the existing checkout and creates a new database after `ARCHIVE`. External profiles, strategies and candles stay in place. Review README step 8 and take a VM snapshot before starting. **2** rebuilds the installed revision after explicit confirmation. **3** checks for a newer release on the main branch, comparing the dates and suffixes in `APP_VERSION`. Check the displayed hashes before confirming. Independent acceptance branches use a separate reviewed checkout as described in README step 8. The direct `deployment/update.sh` command below remains a separate noninteractive fast-forward procedure for reviewed main commits. It does not prompt or require a version increase.

During an update, both Python environments use `uv pip` if uv is visible to the installer, otherwise pip. Check the installer output for the selected tool. Both enforce pinned wheel hashes. A package failure stops the update. Inspect the error and recovery location before taking further action.

## Review before changing service defaults

Drain pending jobs and record the effective Redis host, port and database.
The new dedicated default is 127.0.0.1 port 16379, database 0. Existing
dedicated installations can retain their port through
[local overrides](04_CONFIGURATION.md#systemd-environment). Keep the same
database and Redis directory. Confirm the selected port belongs to StratScorer
or is free. Older Redis units may run an unqualified redis-cli shutdown when
stopped. Inspect the old unit and remove that directive via a systemd override
before stopping it if port 6379 belongs to another application. Reload systemd
after editing units. Update all units together. Decide whether to re-enable LAN
reads and Discord delivery. Review timeframes formerly edited in Admin.

## Transition to Waitress

Use the dependency-aware update procedure below when the target changes
`requirements.txt`. The update must install the new web dependencies and
verify the Waitress import before restarting services. Keep the existing
`python app.py` entry point and install the matching systemd unit. After the
restart verify the UI, `/healthz`, a loopback API read and the MCP probe.
For rollback stop the service and restore the previous checkout, matching
Python environments and web unit together. Reload systemd and repeat both
health checks. If migrations or score recalculation ran, follow the full
[restore runbook](12_BACKUP_AND_RESTORE.md) with the verified backup.

### Clean Python upgrades

For the first upgrade from a checkout with the old in-place dependency
installer, use the reviewed target updater. This requires a compatible backup
and database migration path. Confirm the new target is still the expected
commit before proceeding.

```bash
cd /opt/ss26
git fetch origin main
candidate=$(mktemp -d)
git show FETCH_HEAD:deployment/update.sh > "$candidate/update.sh"
less "$candidate/update.sh"
sudo bash "$candidate/update.sh"
```

The updater checks free space after backup, allowing the installed
environment sizes plus 512 MiB of headroom. It keeps both old environments
in a private `.venv.previous.*` directory and creates new ones at the final
paths to preserve interpreter paths in executable scripts. Each environment
uses its own hashed wheel set. A dependency failure moves any failed new
environment aside and returns the original environments to their original
paths. Services remain stopped until the original code and data are restored.

For a data rollback, record active units and pause
`stratscorer-reconciler.timer` and `stratscorer-backup.timer` first.
Wait for any backup to finish. Stop the reconciler service, web, worker
and Redis before changing code or data. Older restore scripts may leave
timers running. Resume only previously active services and verify health
before resuming their timers. Review any extra strategies and results
against the backup inventory before running jobs or creating backups.
Use the exact recovery directory printed by the updater. Move the new
`.venv` and `.venv-mcp` out of the installation paths and move the old
directories back to their original paths. If the recovery directory contains
`.venv-mcp.absent`, the prior release did not have an SDK environment.
Restore the previous checkout, data and service units before restarting.
Retain the recovery directory until validation, then remove only the
obsolete environments after checking the exact paths.

## First upgrade from a release without MCP

An old updater has no SDK bootstrap. For the first code-only upgrade from a compatible pre-MCP checkout, verify a clean main branch, no running jobs, matching schema and unchanged application requirements. Fetch the reviewed target and prepare the SDK while the old service runs. Use a private staging directory. Record the old commit and the active version first.

```bash
set -euo pipefail
cd /opt/ss26
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain)"
git fetch origin main
target=$(git rev-parse FETCH_HEAD)
git merge-base --is-ancestor HEAD "$target"
git diff --exit-code HEAD "$target" -- requirements.txt migrations/
git rev-parse HEAD
curl -fsS http://127.0.0.1:5000/healthz
sudo bash deployment/backup.sh
candidate=$(mktemp -d)
git archive "$target" deployment/prepare-mcp.sh requirements-mcp.txt | tar -x -C "$candidate"
sudo bash "$candidate/deployment/prepare-mcp.sh" /opt/ss26
git merge --ff-only "$target"
sudo install -m 0644 deployment/systemd/stratscorer-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart stratscorer-web
sudo bash deployment/health-check.sh
```

If SDK preparation fails, keep the old checkout and service running. Correct the missing dependencies and repeat preparation. After cutover compare /healthz and both page version labels with app.py. Verify the [workstation connection](19_MCP_SERVER.md). For rollback stop the web service, switch a clean checkout to the recorded commit with `git switch --detach OLD_SHA`, reinstall its web unit, reload systemd, restart web and check results and version. Keep the saved database intact for this code-only rollback. Return to main only after reviewing the fix.

## Subsequent upgrades

Merge the tested changes into `main`. From the production checkout, after active backtests finish:

```bash
cd /opt/ss26
sudo bash deployment/update.sh
```

The updater checks that the checkout is clean and on `main`, fetches `origin/main` using the invoking account's Git access, and verifies that the branch can fast-forward. It creates a verified recovery backup, stops the services, fast-forwards the checkout, updates Python dependencies, applies and verifies SQLite migrations, recalculates scoring v2, refreshes the units, and restarts the services. It waits up to 60 seconds for HTTP health and checks the version served by the web service.

Local configuration and SQLite in `data/` stay outside Git. The backup gate requires the Freqtrade configs and strategy directory in `/opt/user_data`. Allow running backtests to finish before starting a release.

Check the release with:

```bash
sudo /opt/ss26/deployment/health-check.sh
sudo journalctl -u stratscorer-web -n 50 --no-pager
sudo journalctl -u stratscorer-worker -n 50 --no-pager
```

If an update fails after service shutdown, use the reported backup and the [restore runbook](12_BACKUP_AND_RESTORE.md). Run a restore dry run before making recovery changes.

## Shared web service

Stop old standalone listeners before switching to MCP_WEB=1. Preserve the control store. The updater refreshes both Python environments and restarts the SDK with the web service. Use the [workstation check](19_MCP_SERVER.md) against the web URL ending in /mcp. Ensure the saved remote switch is enabled if access was previously disabled.
