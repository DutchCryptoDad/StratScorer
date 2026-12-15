# Architecture

## Request and job flow

Follow a submission from [Run Backtest](05_USING_STRATSCORER.md) to [All Results](06_RESULTS_AND_INDICATORS.md). Activity reports job progress. Reports read archived evidence, so a saved report can remain usable when a current strategy file is missing.

```text
Local or trusted LAN browser
    |
    v
Flask web service :5000  --->  SQLite metadata and score history
    |                                |
    v                                v
Redis/RQ queue  --->  worker  ---> Freqtrade backtesting
                         |             |
                         +------> result JSON/ZIP, strategies, configs, logs
```

Single backtest admission invokes `freqtrade.StrategyResolver` with Freqtrade's own Python environment before a job is inserted or queued. The resolver must identify exactly one valid strategy inside the approved strategy directory. Batch admission performs lightweight input validation and cached inventory canonicalization so large batches become durable quickly; each batch item is then resolved by the worker immediately before its Freqtrade backtest command. The resolved class, source SHA-256, Freqtrade version, effective config, market mode, timeframe, informative timeframes, and protections are captured as provenance. Unknown, ambiguous, invalid, or out-of-directory batch items fail on their own item without preventing the rest of the batch from running.

`app.py` serves the UI and API. It queues work in local Redis. `tasks.py` and the RQ worker execute Freqtrade commands independently of the browser, so queued or active jobs continue after navigation or browser closure.

## Services

- `stratscorer-web`: Waitress serving the Flask application over HTTP on `127.0.0.1:5000` by default, with debugger and reloader disabled.
- `stratscorer-worker`: consumes the `backtests` queue and records progress and logs.
- `stratscorer-redis`: local queue, control signals, and temporary streamed command output.
- `stratscorer-backup.timer`: optional scheduled backup unit; it is installed but not enabled until its destination is reviewed.
- `stratscorer-reconciler.timer`: minute-level, fail-closed recovery for orphaned backtest jobs and batch items.

Batch submissions use a short orchestrator job that enqueues one durable RQ job per strategy. Each strategy therefore has its own process, resource limit, log, terminal status, and failure boundary. With one worker these jobs execute sequentially; a cutoff does not strand later batch items.

Redis is coordination infrastructure, not the authoritative result store. SQLite and archived Freqtrade artifacts are the durable evidence.

## Bounded web workspaces

**Run Backtest** uses one selector for single and batch work. **Activity** and **Coverage** have their own routes. The legacy selector at `/run/batch` still works. A specific batch has its own status page at `/run/batch/<batch_id>`. The strategy inventory and coverage use server-side filters and pagination.

All Results is similarly split into **Browse** and **Browse & Manage**. Both request bounded result pages from the server. Browse is non-destructive. Browse & Manage persists an exact cleanup preview before accepting the displayed confirmation phrase, so execution uses fixed result IDs instead of re-running a mutable filter.

## Storage ownership

| Location | Purpose |
|---|---|
| `/opt/ss26/data/stratscorer.db` | Results, jobs, campaigns, score history, AI data, cleanup previews/manifests, and source-retirement audit records |
| `/opt/ss26/trade_data_jsons/` | Archived Freqtrade result data |
| `/opt/ss26/strategy_and_config_files/` | Strategy and configuration snapshots tied to results |
| `/opt/ss26/logs/` | Permanent backtest logs |
| `/opt/user_data/data/` | Freqtrade candlestick data |
| `/opt/user_data/strategies/stratscorertested/` | Strategies available to StratScorer |
| `/opt/user_data/strategies/stratscorertested/retired/` | Recoverably retired, hash-verified strategy sources |
| `/opt/user_data/backtest_results/` | Freqtrade-generated backtest bundles |

Do not edit result JSON or database rows independently. Paths stored in SQLite must continue to reconcile with their artifacts for backups to pass.

Cleanup locks prevent a strategy from being queued while its results are being removed and block cleanup while that strategy has active work. Database rows are deleted atomically; filesystem cleanup is manifest-driven and may finish as `partial` when a safe file operation cannot be completed.

## Calculation boundaries

Freqtrade is the source of the backtest trades and summary indicators. StratScorer stores that evidence and adds:

- calibrated scoring v2 and immutable score provenance;
- realized portfolio equity, drawdown, and monthly-return chart series;
- time-slice, moving-block bootstrap, and rolling-window robustness diagnostics;
- comparative and optional AI interpretation.

Strategy League selects the highest Overall per strategy name. The active immutable score record includes the ranking snapshot so League reads need no simulations. The separate median view uses stored scores. All Results keeps individual runs.

Portfolio charts aggregate absolute closed-trade P&L by day and divide by preceding realized equity. They do not compound each trade's position return. The archived drawdown alone cannot establish open-position risk.

## Trust boundary

The web service trusts direct loopback administration. A separate local
operator credential is required for MCP policy actions. LAN mode defaults to
result reads and the shared read-only MCP route. Explicit full LAN access grants
unauthenticated web administration to all reachable clients, including Python
strategy execution. The MCP policy stays separate. Forwarded client addresses
do not grant access. Limit network and local account access accordingly.

## Built-in MCP server and alternative transports

By default the installed web service enables MCP_WEB=1. Flask routes /mcp through a private Unix socket to an isolated SDK child. URL-only mode exposes 20 reads to any reachable client, or 18 with the legacy API override. Optional local STDIO reads selected evidence through loopback. Authenticated LAN mode checks the subnet and client token. The optional OAuth process uses introspection behind an HTTPS gateway. Each adapter shares a separate control store with the Flask operator console under `STRATSCORER_DB_DIR/mcp/`. Approved operations run through the local application. The operator API requires loopback and an independent credential. Only the MCP resource and its discovery metadata belong behind the external HTTPS boundary. See [MCP Server](19_MCP_SERVER.md).


## Web concurrency and shutdown

One Waitress process serves the Flask application. A single process keeps
the SDK supervisor, maintenance registry and local administrative state under
one owner. Waitress limits concurrency to 12 WSGI threads and 100 connections.
At most six simultaneous requests may wait on the MCP socket. This leaves
capacity for the SDK's own loopback REST requests. Excess bridge requests
receive HTTP 503 with a one-second retry hint. The SDK's per-client call
budget applies separately. Only MCP requests wait for initial SDK startup,
for at most 15 seconds. Web liveness remains independent.

The channel idle timeout is 90 seconds, checked every five seconds. It applies
to idle connections, not active request execution. The MCP socket timeout is
65 seconds. HTTP request headers are limited to 32 KiB and request bodies to
16 MiB. Split larger strategy uploads into smaller batches. MCP retains its
512 KiB request limit. No proxy forwarding headers are trusted.

SIGTERM drains Waitress workers for up to five seconds, then the supervisor
stops its SDK and the service cancels outstanding Freqtrade maintenance.
The SDK also monitors its parent in case the web process exits abruptly.
Systemd applies the final 30-second stop deadline to the entire service group.
An SDK failure leaves the UI available during bounded exponential retry.
Check both `/healthz` and the separate MCP probe after a restart.
