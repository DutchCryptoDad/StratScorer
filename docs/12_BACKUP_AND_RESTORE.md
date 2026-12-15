# Backup and Restore

Before [Browse & Manage cleanup](05_USING_STRATSCORER.md#remove-stored-results) or an [update](02_UPDATING.md), verify a recovery point and note its location. Use the supplied recovery scripts. A plain directory copy is useful as a secondary safeguard, but copying a live SQLite database can capture an inconsistent state.

## Old backtest results

Maintenance option 6 is disabled. The former age-based export could separate
results from scores, trades and archived files. Use the complete backup below
and rehearse recovery on an isolated installation. Pause writes during the
backup so database references and evidence files stay consistent. The backup
leaves all results in place and does not reclaim database space.

If you used option 6 previously, preserve the current database, any older
backups, the archive directory and all evidence files. Check a copy with
`PRAGMA foreign_key_check;`. An empty result cannot establish that all
evidence survived. Compare with a verified backup from before the operation
and investigate discrepancies in isolation before restoring anything.
An old archive database alone is insufficient for full recovery.

## What a verified backup contains

The backup utility creates an online SQLite snapshot and archives result JSON, strategy/config snapshots, active strategies, source/configuration files, migrations, deployment scripts, templates, static assets, documentation, `.env`, calibration data, Freqtrade backtest results, and spot/futures Freqtrade configs.

Before publication it checks database integrity, foreign keys, checksums, safe archive entries, valid result JSON, and reconciliation between database rows and referenced artifacts. A failed attempt is not published as a completed backup.

Candlestick data under `/opt/user_data/data` and the entire Freqtrade installation are **not** included. Back these up separately if rebuilding them would be difficult.

## Create a backup on another disk

```bash
sudo /opt/ss26/deployment/backup.sh \
  --destination /mnt/backup-disk/stratscorer
```

For a second verified copy on another mounted filesystem:

```bash
sudo /opt/ss26/deployment/backup.sh \
  --destination /mnt/backup-disk/stratscorer \
  --replicate-to /mnt/second-disk/stratscorer
```

Do not rely only on `/opt/ss26/backups`; it is normally on the same disk as production.

### Where a scheduled backup actually lands

The packaged timer runs `stratscorer-backup.service` with `backup.sh create`.
An explicit `--destination` wins for that invocation. Otherwise the script
uses a nonempty `STRATSCORER_BACKUP_DIR` and falls back to the installation's
`backups` directory. For the service, `EnvironmentFile=` overrides the same
name in `Environment=`, even in a drop-in. The shipped
`deployment/config/backup-environment` sets `/opt/ss26/backups`. Later
environment files override earlier files. A shell invocation does not
automatically read the service file.

Before enabling the timer, set the directory in the environment file or
use a later root-managed environment file. After changing unit directives
run `sudo systemctl daemon-reload`. Check the setting again after updates.
With `PrivateTmp=yes` the unit has private `/tmp` and `/var/tmp` directories.
Files there may disappear on exit. Use a persistent mounted destination.

On a disposable installation, run the following with an empty test disk
mounted at `/mnt/backup-disk`. Check the device against the intended disk
before writing. The first run assumes the shipped default. Scheduled
retention rules also apply to a manual service start.

```bash
sudo systemctl show stratscorer-backup.service -p EnvironmentFiles -p PrivateTmp
findmnt -T /opt/ss26
findmnt -M /mnt/backup-disk
sudo systemctl start stratscorer-backup.service
sudo journalctl -u stratscorer-backup.service -n 25 --no-pager
sudo /opt/ss26/deployment/backup.sh create --destination /mnt/backup-disk/stratscorer
```

For **each** newly printed backup directory, set `copy` to its full path
and compare the device, row count and archived files with the test fixture.

```bash
sudo findmnt -T "$copy" -o TARGET,SOURCE,MAJ:MIN,FSTYPE
sudo /opt/ss26/deployment/backup.sh verify "$copy"
sudo sqlite3 -readonly "$copy/stratscorer.db" 'SELECT count(*) FROM backtests;'
sudo tar -tzf "$copy/files.tar.gz" | grep '/strategies/'
```

## List, monitor, and verify

```bash
sudo /opt/ss26/deployment/backup.sh list \
  --destination /mnt/backup-disk/stratscorer

sudo /opt/ss26/deployment/backup.sh status \
  --destination /mnt/backup-disk/stratscorer

sudo /opt/ss26/deployment/backup.sh verify \
  /mnt/backup-disk/stratscorer/stratscorer-YYYYMMDD-HHMMSS
```

Keep the final `BACKUP RESULT: PASS`, backup path, counts, and verification result. Test restore procedures periodically, not only after a failure.

## Restore safely

A files restore can leave additional strategies and result files in place.
A strategy added after the backup may still appear in Run Backtest.
Later backups may include those files even when their results are absent
from the restored database. Verification checks the referenced files.

Before a rollback, preserve the current state separately. Compare the
target directories with the verified backup inventory. Keep unexpected
files separate for review before using the installation or copying it
elsewhere. For an exact snapshot, restore into a clean, matching layout
or use a verified full machine image. The private MCP directory has its
own replacement and access rules described below.

Both preview and restore count files outside the backup inventory in the
strategy, backtest result, JSON and archived configuration directories.
These counts compare names only, skip linked directories and may change
while writers are active. Inspect the inventory again after recovery.
Backup creation and restore use an exclusive installation directory lock
with `flock` (util-linux). Avoid manual pruning and external writers during
maintenance. Use a local filesystem supporting advisory locks.

Managed restore pauses the reconciler and backup timers. It refuses to
interrupt a running backup and stops the reconciler before taking the
snapshot. Only previously active timers resume after service checks or
successful recovery. A persistent timer may fire immediately. If a late
check fails, restarted services must stop again before rollback. If a stop
or rollback fails, check the emergency snapshot and service state manually
before resuming. If only timer startup fails, the restored data stays in
place. Check both timers with `systemctl list-timers --all`.

First run a non-mutating dry run:

```bash
sudo /opt/ss26/deployment/restore.sh \
  /mnt/backup-disk/stratscorer/stratscorer-YYYYMMDD-HHMMSS \
  --dry-run
```

After verifying the path, date, counts, and selection:

```bash
sudo /opt/ss26/deployment/restore.sh \
  /mnt/backup-disk/stratscorer/stratscorer-YYYYMMDD-HHMMSS \
  --yes
```

The restore verifies the complete bundle, validates paths, stops only previously active services, creates an emergency pre-restore snapshot, restores files/database, checks integrity and row-to-artifact hashes, restarts those services, and smoke-tests web/report APIs. If mutation starts and a later step fails, it attempts automatic rollback. The emergency snapshot is retained and its path is printed.

Use `--database-only` or `--files-only` only when you understand the consistency consequences; a database and its archived artifacts normally belong together. Encrypted `.tar.gz.gpg` recovery bundles are also accepted when the decryption key is available.

### When automatic rollback runs

A failed managed restore returns the original failure status even if rollback
succeeds. It attempts rollback once. If web was active, allow about a minute
for the original listener, version and `/healthz` check, then up to ten
seconds per page for `/` and, when rows exist, `/report/ID` and
`/api/result/ID` for the first saved result. Redirects fail the check.
Rollback compares the current MCP setting with the pre-restore setting.
For a configured route it probes the SDK up to three times (20 seconds
per attempt plus shutdown and retry delays). Enabled access must support
discovery and reads. Administratively disabled access must return HTTP 403.
An unconfigured route stays unconfigured. These checks do not enable access.

If recovery is incomplete, keep both timers stopped. Preserve the printed
emergency snapshot and the original backup. Inspect the web journal and
run the checks below. Verify the listener, open the report and its API
locally, and confirm the original access policy before resuming work.

```bash
cd /opt/ss26
sudo journalctl -u stratscorer-web -n 80 --no-pager
sudo bash deployment/health-check.sh
sudo bash deployment/check-mcp.sh /opt/ss26
systemctl list-timers --all 'stratscorer-*'
```

Resolve the first failure or return to a verified machine snapshot.
Use `sudo systemctl start UNIT` only for timers recorded as active before
the restore. Never enable a previously inactive backup timer by default.

## Full-copy supplement

If you also mirror directories, show progress with `rsync --info=progress2`. Stop services before directly copying the live database, or omit it and rely on the verified SQLite snapshot. Include `/opt/user_data` separately if you need candle/config recovery. A raw mirror does not replace manifest and foreign-key verification.

## Moving backups from the previous server

Bundles made by the old `/opt/stratscorer` deployment contain absolute-path references and archive entries rooted at that layout. The in-place restore tool enforces the configured archive roots, so rehearse this migration in staging. Verify the old bundle, extract it in a staging directory, and transfer its SQLite snapshot and result/strategy files together. Update stored artifact paths to the new root and verify existing reports before cutover. Keep the original backup for rollback.

## Discord settings

Private backups can contain the webhook URL in `.env` and in
`data/discord.json`. Protect backups as credentials and review the active
destination after restoring. Restoring an older copy can restore an earlier
delivery setting. Revoke obsolete webhooks in Discord.

## Recovery assets

Recreate the same installation and user-data paths on an isolated host.
Back up local service overrides separately. Verify the archive and restore
files before rebuilding the application environment and the isolated MCP SDK
with `deployment/prepare-mcp.sh`. Missing prompt data in a reporting release
blocks recovery. Restore checks archived prompt and BTC bytes. An
`INCOMPLETE` summary means the files were recovered but the SDK or optional
BTC dataset still needs preparation. Use the Admin benchmark download if no
snapshot exists. Verify dates and coverage before comparing historical runs.
Import `analysis_service`, generate a report and run a benchmark and the
health check before admitting users.

## MCP recovery

The standard backup includes requirements-mcp.txt, client examples, prompts, benchmark data and an online SQLite snapshot of data/mcp/control.sqlite when initialized. Quarantined uploads are included. Pause approvals and uploads while backing up. Treat these archives as sensitive. Store external credentials, service overrides and optional TLS keys separately.

Check the MCP recovery line in REPORT.txt. Legacy archives can lack the SDK and policy. Restore the matching code and rebuild both environments before restarting. A files restore replaces the private control directory, rejects unfinished proposals, retains recorded IDs and disables remote access, writes and source access. A legacy restore into an MCP installation also disables access. A database-only restore leaves MCP state alone. Review grants, credentials and quarantined files locally before enabling read access in Admin. Never replay a previous action. Run the health check and workstation probe after enabling.
