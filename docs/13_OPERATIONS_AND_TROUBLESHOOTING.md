# Operations and Troubleshooting

## Resource cutoffs and orphan recovery

`stratscorer-reconciler.timer` checks for jobs whose RQ worker disappeared.
The first check is due one minute after the timer starts, including after an
upgrade or reinstall. Each later check is due one minute after the previous
service invocation finishes. It fails closed when Redis is unavailable and never retries the backtest. Inspect it with:

```bash
sudo systemctl status stratscorer-reconciler.timer
sudo systemctl list-timers --all stratscorer-reconciler.timer
sudo journalctl -u stratscorer-reconciler.service -n 50 --no-pager
```

The Safety Monitor checks scheduling. Look for `active (waiting)` with a
next trigger, or `active (running)` during a check. Inspect the service
journal separately for the outcome of each check. A timer that stays
`active (elapsed)` with no next trigger cannot recover orphaned jobs.
Installation and update checks fail in this state. If an older installation
shows this symptom, upgrade to the corrected timer and verify two successive
service completions in the journal. Keep the timer stopped during restoration.

A subprocess exit of `-9` is shown as a probable memory exhaustion cutoff. A cutoff initiated by StratScorer includes measured peak RSS and the configured threshold in stored telemetry. The worker uses `OOMPolicy=continue` so a killed child does not force an otherwise healthy queue worker to stop; systemd still restarts the worker after an actual service failure.

## Batch queue confirmation

When starting a batch, the web interface reserves one batch ID before sending
the job. If the reply is lost, the server checks that ID in RQ. An active job
keeps its place. A confirmed missing entry after a failed submission marks the
batch and its pending items as failed. Check **Activity** for the outcome.

If Redis cannot be checked, **Queue unconfirmed** (`enqueue_unknown`) means
the batch may already be running. Do not start another batch. The reconciler
checks again once Redis is reachable. It accepts a live queue entry immediately.
For an unconfirmed submission with no RQ entry it waits until the minimum age
(default 600 seconds) before marking it failed. It never submits a replacement.
Check the reconciler timer if the status persists.

API clients can provide `batch_id` on `POST /api/backtest/start-batch`.
Use `batch-` followed by 12 to 32 lowercase hexadecimal characters. Generate a
fresh random ID for each intentional submission. Reuse that same ID and payload
after a network interruption. A repeated ID cannot enqueue another orchestrator.
Use `GET /api/backtest/batch/<batch_id>` to check a prior request. The browser
retains its submission ID for unchanged retries on the same page. After a reload
check Activity before submitting again.

## Start with the health report

```bash
sudo /opt/ss26/deployment/health-check.sh
```

It checks Redis, worker, web HTTP/runtime, SQLite integrity and foreign keys, migrations, latest backup status, Freqtrade, disk use, and log storage. `Overall Status: All systems operational` is the normal baseline.

## Service logs

```bash
sudo journalctl -u stratscorer-web -n 100 --no-pager
sudo journalctl -u stratscorer-worker -n 100 --no-pager
sudo journalctl -u stratscorer-redis -n 100 --no-pager
sudo /opt/ss26/deployment/logs-viewer.sh all -n 100
```

Use the worker journal and permanent job log for backtest failures. Use the web journal for page/API errors. Stream with `-f` while reproducing a problem.

## Common conditions

### Orange Host Resources

Check `/api/service-health` and compare the reported available memory with `BACKTEST_HOST_MEMORY_RESERVE_MIB`. With the shipped service reserve of 3,072 MiB, available memory below 6 GiB triggers orange and below 3 GiB triggers red. Disk usage at 80% triggers orange and at 90% triggers red. An unreadable measurement can also trigger orange. A green web service can coexist with an orange resource warning. Check other workloads before starting large batches.

### A spot profile fails validation

Read the first error from the service account. `freqtrade --version` alone does not import the configuration modules. For the guided profile, run these checks without printing its contents.

```bash
cd /opt/freqtrade
sudo -u stratscorer .venv/bin/python -IB -c 'from freqtrade.configuration import sanitize_config'
sudo -u stratscorer .venv/bin/freqtrade show-config -c /opt/user_data/spot2026_config.json --userdir /opt/user_data >/dev/null
```

An import failure under `site-packages` points to the environment. Check the reported file and its parent directories. The [clean setup procedure](01_INSTALLATION.md#add-freqtrade-and-user-data) avoids inheriting restricted uv cache files. Keep private home directories private. If the import works, check the profile error, read permissions and required directories.

### Missing BTC comparison or regime data

A successful spot backtest only verifies the trading candles. Check **Admin → Settings → Freqtrade Maintenance → Download / Update BTC Benchmark** and the installed date. Inspect [shared coverage](18_REGIME_STRESS_AND_BTC_COMPARISON.md#btc-comparison) before comparing figures.

### Web service active but page unavailable

Check `curl --fail http://127.0.0.1:5000/healthz`, the web journal, and the configured port. The supported production runtime is Waitress serving Flask over HTTP on the configured port (default 5000). Do not add nginx, certificates, or TLS packages to fix a normal LAN startup delay.

### Jobs stay queued

Confirm Redis and worker are active, then inspect worker logs. Verify that web and worker use the same Redis host/port/database in the effective configuration, including systemd environment overrides. Review Admin → Active service settings and deployment/config/runtime.env. Allow an idle worker time to release its Redis subscription on shutdown.

### Backtest or analysis reports missing candles

Use Admin **List Spot/Futures Data** and compare its pair/timeframe/range with `bt_tr` or the analysis timerange. Download the missing mode and retry. Updating candles does not alter already stored results.

### Backup rejects a foreign-key violation

Do not bypass the check. Record `PRAGMA foreign_key_check;`, identify the orphaned row, and decide whether it represents a recoverable parent or stale job metadata. Make a separate filesystem copy before any database correction. A passing health check must report zero violations afterward.

### Backup reports missing or invalid artifacts

The database references a file that is absent or unreadable. Restore the exact artifact from an earlier copy, or use an application-supported cleanup only after confirming that the result may be discarded. Never fabricate an empty JSON file.

### Charts are blank or values differ

Open the browser developer console and web journal, confirm `static/lib/echarts.min.js` loads locally, and check the report methodology/warnings. Differences between reconstructed realized drawdown and Freqtrade engine drawdown can be legitimate; impossible equity jumps, missing dates, or schema errors require investigation.

### AI fails on an offline server

Set `AI_PROVIDER=local`, verify the configured Ollama URL from the StratScorer host, and restart the web service. Cloud providers cannot work without network access. AI failure does not invalidate the underlying backtest or score.

## Database checks

Routine checks are read-only:

```bash
sudo sqlite3 /opt/ss26/data/stratscorer.db 'PRAGMA quick_check;'
sudo sqlite3 /opt/ss26/data/stratscorer.db 'PRAGMA foreign_key_check;'
cd /opt/ss26
sudo /opt/ss26/.venv/bin/python -m migrations.run_migrations \
  --database /opt/ss26/data/stratscorer.db --check
```

Expected output is `ok`, no foreign-key rows, and a migration `PASS`. Never edit production data before creating and verifying a recovery point.

## Bulk result cleanup runbook

Use **All Results → Browse & Manage** for result cleanup. The ordinary Browse view is non-destructive and both views use bounded server-side pages.

1. Apply strategy, grade, timeframe, market, date, score, or profitability filters. **D or worse** means exactly D, F, and F*; N/A is deliberately excluded.
2. Select individual rows, the current page, all matching rows, or expand an explicit selection to every result for those strategies.
3. Leave source retirement disabled unless the active strategy really should disappear from the selectable inventory in Run Backtest.
4. Click **Preview cleanup**. Review the exact result IDs, dependent rows, shared/unsafe files retained, terminal and partial jobs, active blockers, eligible bytes, and source-retirement decisions.
5. Under **Final confirmation required**, type the displayed phrase into **Confirmation phrase** exactly, including capitals and spaces. **Delete previewed results** remains disabled until it matches and there are no active blockers. Execution uses the persisted preview IDs; it never re-runs the filter.
6. Record the operation ID and inspect **Admin → Result Cleanup Maintenance**. A partial operation may be retried. A stale running operation may be recovered after confirming no web process is still executing it.

Cleanup is blocked if an affected strategy has a queued/started job or active batch item. Queue admission is also blocked while a cleanup holds that strategy lock. Database-owned rows are deleted atomically. Shared content-addressed files, unknown legacy ZIPs, paths outside configured roots, symlinks, modified strategy sources, and partial multi-timeframe jobs are retained and reported.

If Activity shows zero queued/running jobs but a newly generated cleanup preview still reports batch blockers, open **Admin → Result Cleanup Maintenance** and choose **Scan for stale batches**. Do not edit SQLite or repeatedly call the ordinary Abort Batch action. The Admin scan cross-checks Redis/RQ, displays the reason and impact, and offers atomic reconciliation that preserves completed results. A Redis connectivity failure prevents reconciliation rather than guessing that a batch is stale.

Source retirement moves an unchanged, hash-matched file into the configured dated retirement directory. Restore it from Admin. Do not manually move files between the active and retired directories because that bypasses the audit record.

Newly imported results record the originating Freqtrade ZIP path and SHA-256. Legacy ZIPs without proven provenance are not guessed from filenames and are not deleted.

### Before production cleanup

Create and verify a backup first:

```bash
sudo /opt/ss26/deployment/backup.sh
sudo /opt/ss26/deployment/restore.sh --latest --dry-run
```

Start with a one-result canary. Confirm the manifest, open retained reports, verify the strategy inventory, and run the health check before a larger selection.

Cleanup runs `PRAGMA optimize` after mutation. Do not run `VACUUM` from a normal web request. VACUUM requires a verified backup, stopped web/worker services, adequate free disk space, and an exclusive maintenance window:

```bash
sudo systemctl stop stratscorer-web stratscorer-worker
sudo sqlite3 /opt/ss26/data/stratscorer.db 'PRAGMA quick_check; VACUUM; PRAGMA quick_check;'
sudo systemctl start stratscorer-worker stratscorer-web
sudo /opt/ss26/deployment/health-check.sh
```

Permanent purge of retired strategy sources and deletion of reported orphans are intentionally not automatic. Verify the cleanup manifest and backup retention before handling either through a separately reviewed maintenance change.

## MCP checks

With MCP_WEB=1 run `sudo bash deployment/health-check.sh`. This checks the saved policy, handshake, 20 read-only tools, saved runs and League on /mcp at the shared web port (default 5000). A 403 is expected only if the saved policy disables remote access. A 503 calls for inspecting the web journal and .venv-mcp. The SDK restarts automatically. See [MCP Server](19_MCP_SERVER.md) for the workstation probe and optional separate modes.

Keep internal audit reports and test evidence in private storage outside both checkouts. The documentation API publishes START_HERE.md and numbered uppercase manuals only.

## Cancel pending work

Stop web, worker and any manual workers, leaving the dedicated Redis active.
Use maintenance option 5 to cancel only recognized, queued StratScorer work
with a matching SQLite identity. Verify Activity after restarting services.
Redis and SQLite cannot commit atomically. If maintenance is interrupted,
compare the RQ canceled registry with Activity before submitting further jobs.

## Redis memory and worker logs

The dedicated Redis service uses a 256 MiB limit and `noeviction`. Existing
queue entries stay in memory under pressure. At capacity, writes including new
jobs and worker status changes can fail. Check the effective settings after
an update or when supplying your own Redis instance.

```bash
redis-cli -h 127.0.0.1 -p 16379 -n 0 CONFIG GET maxmemory
redis-cli -h 127.0.0.1 -p 16379 -n 0 CONFIG GET maxmemory-policy
redis-cli -h 127.0.0.1 -p 16379 -n 0 INFO memory
redis-cli -h 127.0.0.1 -p 16379 -n 0 INFO stats
sudo journalctl -u stratscorer-worker -n 100 --no-pager
```

The job log file is the primary record. The optional Redis copy keeps the
latest 1,000 entries per job or batch, up to 2,048 UTF-8 bytes each.
Each append renews the one-hour expiry. Log API clients should use the
returned `next_start` even if earlier entries have rolled off.

At 75% of a configured memory limit, or on a Redis write error, the worker
warns once and stops mirroring that run. File logging continues. The remaining
space is shared with other Redis clients. If submissions fail, pause new work,
check Activity and the worker journal, and allow temporary keys to expire or
increase capacity within the host's memory budget. Verify the queue before
retrying. Never flush the queue to free log space.

Older inactive `job_logs:*` keys may lack expiry. During maintenance, check
individual keys with `TTL`. For a confirmed finished job with TTL -1 and a
verified log file, use `EXPIRE job_logs:<job-id> 3600` on that key only.
