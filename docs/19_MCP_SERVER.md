# MCP Server

Examples use the default server port 5000. Substitute the installed `WEB_PORT` in URLs, SSH destinations and firewall rules, including `/mcp`. The installer records an alternate port in `deployment/config/runtime.env`.

For the web controls see [Admin → MCP Server](11_ADMINISTRATION.md#mcp-server). For a specific saved result, check the [indicator definitions](06_RESULTS_AND_INDICATORS.md#performance-dashboard) and [coverage rules](18_REGIME_STRESS_AND_BTC_COMPARISON.md#reading-the-numbers). A working connection can return `data_unavailable` for BTC comparison, regime analysis and combined robustness until you install the separate daily benchmark.

Follow [Installation](01_INSTALLATION.md) to enable LAN reads. Loopback is the default. The standard production setup uses **MCP_WEB=1** and **/mcp** on the existing web port. Go to [Private LAN connection](#private-lan-connection) for workstation settings. The local STDIO and authenticated standalone modes are alternatives for separate installations.

Use StratScorer through a local assistant, LAN workstation or OAuth-enabled remote client. The adapter reads the existing Flask API on loopback. It never gives a model a database connection, shell, arbitrary URL or general HTTP proxy. Data returned to a model may leave your network. Review the client and provider policies before granting access.

| Mode | Access | Use |
|---|---|---|
| STDIO | Trusted local OS account | 20 read and analysis tools. No source or actions. |
| Read-only HTTP | URL only, any reachable client | 20 tools on the shared web server, no source or actions |
| Private LAN HTTP | Per-client bearer token and subnet | Workstations on the same trusted network |
| Streamable HTTPS | OAuth token, client grant and global policy | Same core tools plus two source tools and six operator-reviewed actions. |

Discovery lists 22 tools locally, including two source tools that reject calls. Authenticated HTTP discovery lists 28 tools. A tool appearing in discovery does not grant permission.

## Install and test

In a separate checkout with the normal Python 3.12 Flask environment, create a second environment for the SDK. Mixing the dependency sets can break the Flask application.

```bash
cd /opt/stratscorer-dev
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m venv .venv-mcp
.venv-mcp/bin/python -m pip install -r requirements-mcp.txt
.venv-mcp/bin/python -m pip check
export STRATSCORER_DB_DIR="$PWD/data" REDIS_PORT=16382
.venv/bin/python -m pytest -q -rs tests/test_mcp.py tests/test_mcp_actions.py
```

These tests use generated data, a temporary HTTPS certificate and simulated OAuth issuer. Install the OpenSSL command-line tools and Redis server. The worker test starts its own Redis Unix socket and executes a harmless substitute for Freqtrade. Check for skipped tests when the SDK interpreter or Redis executable is missing. Override `MCP_PYTHON` to point to a different SDK interpreter.

## Prepare Flask

The development example uses port 5001 and a dedicated Redis on 16382. Set separate writable paths in `data/CONFIG.local.py` for strategies, candles, logs, configs, archives and Freqtrade output. The database directory alone does not isolate those paths. Review [Configuration](04_CONFIGURATION.md). Reading saved results works without a worker. For execution, use a separate worker on the same development Redis database as Flask.

```bash
cd /opt/stratscorer-dev
export STRATSCORER_DB_DIR="$PWD/data" REDIS_PORT=16382
.venv/bin/python -m migrations.run_migrations
WEB_HOST=127.0.0.1 WEB_PORT=5001 .venv/bin/python app.py
```

To use the console provision `STRATSCORER_OPERATOR_TOKEN` in the Flask process environment before startup. Use a unique random secret of at least 32 characters from a password manager. It must remain separate from client access tokens and OAuth introspection credentials. The token grants administrative control. Keep the whole Flask application inside the trusted network. The Admin form saves validated JSON. Only trusted operators should edit `data/CONFIG.local.py`, which runs as Python when the configuration loads.

## Local connection on the server

Configure a local client to launch the adapter on the Flask host. Adapt the absolute paths for your checkout. Clients that accept an mcpServers object can use this entry.

```json
{
  "mcpServers": {
    "stratscorer": {
      "command": "/opt/stratscorer-dev/.venv-mcp/bin/python",
      "args": ["/opt/stratscorer-dev/stratscorer_mcp.py"],
      "env": {"MCP_TRANSPORT": "stdio", "STRATSCORER_API_PORT": "5001"}
    }
  }
}
```

For a local Codex client using TOML, configure the same executable and arguments.

```toml
[mcp_servers.stratscorer]
command = "/opt/stratscorer-dev/.venv-mcp/bin/python"
args = ["/opt/stratscorer-dev/stratscorer_mcp.py"]

[mcp_servers.stratscorer.env]
MCP_TRANSPORT = "stdio"
STRATSCORER_API_PORT = "5001"
```

Reload the client, discover tools and ask for system health followed by the five most recent results. Check the returned IDs against Browse. Stop the process and remove the entry to disconnect. The remote access switch does not control local processes.

## Private LAN connection

### URL-only reads

Append `/mcp` to the StratScorer web address. The default production URL is **http://SERVER_IP:5000/mcp**. If the installer selected 5001, use **http://SERVER_IP:5001/mcp** and choose another free port for any separate development server. Replace `SERVER_IP` in all examples with the numeric LAN address of the server. No client credentials, subnet membership or SSH tunnel are required. Anyone with a route to the listener can read results and system information. HTTP is unencrypted. Avoid public port forwarding.

The web service starts the read-only SDK in its separate Python environment when `MCP_WEB=1`. Waitress serves Flask on the shared port and forwards stateless POSTs over a private Unix socket. Stop any previous standalone listener first. Do not start a second adapter against the same control store. A new control store starts enabled in this mode. An existing remote switch is respected. Disable access in **Admin → MCP Server**, or set `MCP_WEB=0` and restart the web service to remove the route. Set `MCP_LAN_IP` to the actual numeric LAN address for workstation examples in the local console.

For isolated development, prepare both environments, migrations, Redis and paths as described above, then run the following under the service account.

```bash
cd /opt/stratscorer-dev
export STRATSCORER_DB_DIR="$PWD/data" REDIS_PORT=16382
export WEB_HOST=0.0.0.0 WEB_PORT=5001 MCP_LAN_IP=SERVER_IP
export MCP_WEB=1 MCP_ONLY_LAN=1
unset MCP_READ_API_PORT
.venv/bin/python app.py
```

With `MCP_ONLY_LAN=1` the development server exposes only /mcp and /healthz to workstations. All other development routes stay on loopback. Leave this option unset for the standard LAN web UI.

The supervised adapter always reads its own web instance on loopback with 20 tools. It ignores `MCP_READ_API_PORT` on every web port. The legacy override is only for a separately started development adapter. The source and action tools remain unavailable. Rate limits and audit events use the socket peer IP.

### Workstation

Replace the previous StratScorer entry including any credential settings. Use this Codex configuration in `~/.codex/config.toml`.

```toml
[mcp_servers.stratscorer]
url = "http://SERVER_IP:5000/mcp"
startup_timeout_sec = 20.0
tool_timeout_sec = 120.0
```

Merge the following into the trusted project’s `.mcp.json` for Claude Code.

```json
{
  "mcpServers": {
    "stratscorer": {
      "type": "http",
      "url": "http://SERVER_IP:5000/mcp"
    }
  }
}
```

See `clients/lan/` for Hermes, OpenClaw and the Dutch quick start. Run `python check_mcp.py --url http://SERVER_IP:5000/mcp` there after replacing `SERVER_IP` with the numeric LAN address. Check the number of saved runs, the League count and a result ID against the intended website. Specify a known ID with `--result-id 123`, replacing 123 with a Browse ID. Use `python check_mcp.py --url http://SERVER_IP:5001/mcp` only for isolated development. Discovery must return exactly 20 read-only tools. The legacy 18-tool bridge fails this check by design. A browser GET is insufficient to test MCP. For a timeout check routing, firewall and proxy settings. For 403 check the remote switch, path and Origin. For 421 use the exact configured IP and port. A 401 suggests an authenticated endpoint.

### Paging and monitoring

For every stored strategy, timeframe and repeated run, call `search_results` without filters and follow pages 1 through total_pages. Use limit 1–50. Sort by id, run_date (default descending), strategy, timeframe, score, trades, profit, sharpe or drawdown. Equal keys use descending ID. For inventory use `get_strategy_coverage` with name (default ascending), filename, status, total_backtests, failed_jobs, pending_jobs or last_tested. Both accept direction asc or desc. League follows the web ranking and selects one best timeframe per strategy. Pages are stable while data remains unchanged.

Queue activity counts use SQLite. Raw rq_* registry counts include expired entries until normal RQ maintenance. Worker health ignores missing and inactive worker records. Reads leave registrations unchanged.

The web service retries SDK startup after 1, 2, 4 and up to 60 seconds between attempts. During failure the UI stays available and MCP returns 503. Check the system journal as an administrator with `sudo journalctl -u stratscorer-web`. Retention follows the host journald size and time limits. Query strings are omitted. The service user's private directory `data/mcp` contains control.sqlite with up to 2000 audit entries (time, client IP or ID, tool, result ID and outcome). Protocol rejections may accompany tool errors. Restrict backups to administrators. Never put operator secrets in URLs.

### Optional authenticated LAN mode

As an alternative to the console, run `.venv/bin/python mcp_client_token.py workstation` as the service account in a private terminal on the server. Use the same `STRATSCORER_DB_DIR` as the server. The command displays a new credential once. Protect terminal output and never save it to a log. Pass `--rotate` or `--revoke` with that client name to replace or disable it. The shared read-only endpoint needs no credential.

For existing installations using per-client grants, disable MCP_WEB first, then set `MCP_TRANSPORT=lan` and `MCP_LAN_CIDR=YOUR_LAN_CIDR` with the matching private MCP_LAN_IP. This mode checks the peer subnet and requires a bearer token. HTTP exposes credentials in transit. Use the operator console to issue, rotate or revoke each lan: client and copy the matching example. Set STRATSCORER_MCP_TOKEN in the client environment. The URL-only probe targets the read-only mode.

## Optional OAuth connection

Use one adapter process with a dedicated HTTPS hostname and a separate OAuth authorization server. The development port choices below are examples. The operator console and the adapter must use the same explicit absolute `STRATSCORER_DB_DIR` and have access to its private `mcp` subdirectory. Use one trusted service account. If using the production layout after deployment, set the directory to `/opt/ss26/data` and the API port to `5000`. Keep the main web port private.

1. Configure the authorization server for the exact resource URL ending in `/mcp`, your client registration and redirect URLs. Use authorization code with PKCE and access tokens intended for this resource. The issuer must support discovery and an HTTPS introspection endpoint using HTTP Basic client authentication. The adapter never issues tokens.
2. Configure introspection to return `active` as true, `iss` matching the exact issuer string, `aud` containing the exact resource URL, integer Unix expiry `exp`, a stable `client_id` and space-separated `scope`. Include `sub` for proposals. A future `nbf` blocks access. Register the client application ID in the console, distinct from the confidential introspection ID.
3. In a private adapter environment set the following variables. Replace all example domains. Supply the two credentials through your service secret manager. The standalone adapter does not automatically load the Flask .env file.

```dotenv
MCP_TRANSPORT=streamable-http
STRATSCORER_DB_DIR=/opt/stratscorer-dev/data
STRATSCORER_API_PORT=5001
MCP_RESOURCE=https://mcp.example.org/mcp
MCP_ISSUER=https://identity.example.org
MCP_INTROSPECTION=https://identity.example.org/oauth/introspect
MCP_CLIENT_ID=
MCP_CLIENT_SECRET=
```

4. Start `/opt/stratscorer-dev/.venv-mcp/bin/python /opt/stratscorer-dev/stratscorer_mcp.py` under supervision. It uses a standalone loopback listener on the port selected in the console. Disable MCP_WEB before using this mode. Set `MCP_CA_FILE` only when a custom trust bundle is needed for introspection. Reserve stdout for protocol traffic in STDIO mode.
5. Terminate trusted HTTPS on port 443 in a separate gateway. Forward only `/mcp` and `/.well-known/oauth-protected-resource/mcp` to the adapter. Preserve the exact public Host, Authorization, Accept and MCP headers. Disable caching and buffering for protocol traffic. Set a request size limit of 512 KiB and rate limits at the gateway. Keep Flask, operator routes, Redis and worker services private. Only the configured HTTPS origin is accepted when an Origin header is supplied.
6. Open **Admin → MCP Server** over loopback or a trusted SSH tunnel. Unlock, add the exact OAuth client ID with Read, enable remote access and save. Leave source and proposals off for the first check. The console controls permissions immediately. A port change requires a process restart and corresponding gateway update.
7. Verify metadata, denial without a token and a successful authenticated tool call. Use an approved hosted account to test consent and revocation before relying on a connector. Check that the exact issuer, scopes and resource audience match the identity service.

```bash
curl -fsS https://mcp.example.org/.well-known/oauth-protected-resource/mcp
curl -i https://mcp.example.org/mcp
```

The first command should show the resource and authorization server. Expect HTTP 401 and a bearer challenge from the second command. Do not paste credentials into chat.

### Client setup

- **ChatGPT** — use a workspace-approved plugin or connector for the remote MCP URL and complete OAuth consent. See [OpenAI MCP guidance](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
- **Claude** — a local Desktop process can use STDIO. For a remote custom connector, Claude's cloud needs to reach the HTTPS endpoint on port 443. See [Claude connector guidance](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).
- **Codex, Hermes and OpenClaw** — choose local STDIO where supported. For a remote configuration verify Streamable HTTP, OAuth, discovery and the expected audience in the installed client.
- The [MCP authorization specification](https://modelcontextprotocol.io/specification/latest/basic/authorization) describes protected resource discovery. The OAuth path was tested using the SDK client. The private LAN path was also checked with Codex CLI. Real hosted clients, account plans, issuer registration and gateway behavior need deployment-specific validation.

## Tool reference

- `get_rankings(limit=5)` returns up to five distinct Strategy League entries in website order, with rank and result ID. `view="median"` retains the earlier grouped ranking. Follow page through total_pages for both views.
- `search_results(page=1, limit=50)` lists individual backtests across all strategies and timeframes, including repeat runs. Continue through total_pages. Filter with q and timeframe. Inventory coverage counts available strategy files separately.
- `get_result(result_id=1)` reads a saved backtest by its ID. Replace 1 with an ID from either list.


| Permission | Tools | Output or proposed effect |
|---|---|---|
| read | `get_system_health`, `get_queue_status` | Components and job counts |
| read | `list_strategies`, `get_strategy_coverage` | Names and test coverage |
| read | `get_rankings`, `get_scoring_weights` | Strategy League by default, optional median ranking and percentage weights |
| read | `search_results`, `get_result`, `compare_results` | Selected fields and differences for two to five IDs |
| read | `get_trade_stats`, `get_trade_history`, `get_equity_curve` | Pair averages, individual trades and realized balances |
| read | `get_period_performance`, `get_btc_benchmark`, `get_market_regime_analysis` | Period, BTC and regime metrics |
| read | `get_validation`, `analyze_robustness`, `analyze_correlation` | Diagnostics and shared-day return correlation |
| read | `simulate_scoring_weights`, `list_campaigns` | Temporary v2 weight simulations and campaign summaries |
| source | `get_strategy_source`, `compare_strategy_versions` | Archived Python text and unified diffs |
| run | `start_backtest`, `start_batch` | Additive execution using server dates and active strategies |
| abort | `abort_backtest` | Stop a queued or running single job |
| campaign | `create_campaign` | Create an empty group |
| note | `add_result_note` | Append Markdown to one result |
| upload | `upload_strategy` | Store an isolated Python file for review |

With OAuth, the token and client grant both need `read`. Additional permissions require matching token scopes and grants, plus the global source or proposal switch. Source can include confidential code or embedded secrets. Inspect archives before enabling it. Treat returned text as untrusted. Keep configuration changes and arbitrary SQL outside MCP.

## Trade units

For a gain of 2.5%, `get_trade_history` provides `profit_ratio = 0.025` and `profit_percent = 2.5`. The pair means in `get_trade_stats` use `avg_profit_ratio` and `avg_profit_percent`. Its older `avg_profit_pct` field remains in percentage points. The older REST aliases `profit_pct` (trades) and `avg_profit_pct` (trade-stats) remain fractions. Prefer the explicit names for new clients. Stored trade data needs no conversion.

Pair outcomes use realized profit in the stake currency. The sum of `wins`, `draws`, `losses` and `unknown_outcomes` equals `trade_count`. A missing amount is unknown, even if a trade ratio is available.

## Review and execution

A proposal needs a stable `request_id` of 8–80 letters, digits, underscores or hyphens. For example, request `start_backtest` with `{"request_id":"study_001","strategy":"Example","timeframes":["1h"]}`. The client receives a pending ID. A pending action expires after 15 minutes. A client can have 30 pending requests.

Refresh the operator console. Check client, subject, target and every argument before choosing **Approve once** or **Reject**. Confirm that the current strategy and server date range are still appropriate. Approval rechecks the local grant, claims one immutable proposal and dispatches immediately. Repeat the same tool with identical arguments and request ID under the same client and subject to retrieve the receipt. Changed parameters require a new ID and a new decision. An accepted run returns a job ID. A batch also returns a batch ID. Monitor progress in Activity. An abort may be pending.

A quarantined file lives under `mcp/uploads/<proposal_id>/` in the database directory. Inspect it offline. Installation via Run Backtest is a separate trusted operation that may load Python code. A proposal never installs or executes uploaded source automatically.

## Monitoring and storage

Refresh the dashboard to see the last heartbeat, effective listener port, client counts and latest events. The adapter reports every ten seconds. LAN tokens are stored as SHA-256 digests in the control database. An age of 30 seconds or more is stale. Stateless HTTP has no persistent connection list. Last activity and counts refer to retained tool events. The console shows 100 of the last 2,000 events. Operator changes and dispatch outcomes are recorded alongside remote calls. Authentication failures before tool dispatch belong in protected gateway or issuer logs.

`mcp/control.sqlite` stores policy, grants, audit metadata and proposal receipts. Protect this file. Pending arguments can contain private text. The adapter clears the payload on decision or expiry processing. Receipts and IDs remain for replay protection. Quarantined uploads persist until reviewed and removed by an operator. See [Backup and Restore](12_BACKUP_AND_RESTORE.md).

The adapter allows 60 validated calls per client per process per minute. Pages are limited to 50 entries. The upstream body limit is 16 MiB and serialized result data is limited to 64 KiB. Some tools page after reading the complete upstream response. Use smaller archives when that limit is reached. STDIO writes operational events to stderr. The Waitress entry point does not enable HTTP access logs.

## Troubleshooting

- **No heartbeat** — check process startup, the chosen HTTP port and the shared database directory. A local STDIO client does not send a heartbeat.
- **401 or 403** — verify OAuth issuer, expiry, audience, scopes, remote switch, grant, Host and Origin. Check the separate operator token and loopback address for console errors.
- **Missing result** — check the saved ID, archive availability and the configured local API port. Some analyses require archived trades, daily equity or the shipped BTC history.
- **Failed or executing request** — inspect Activity, worker logs and existing records before creating another request. A crash during dispatch can leave an uncertain outcome. Avoid issuing a fresh ID until reconciled.
- **Emergency stop** — disable remote access, revoke the grant and stop the adapter or gateway. Reject pending proposals. Already queued jobs require separate cancellation.

### Reading results and errors

`get_system_health.app_version` identifies the running web build. Older cores return
`unknown`. Compare it with the page header, footer and `/healthz` on the same host.

Read responses include `availability` independently of execution status.
An empty collection or page returns `empty` with its ordinary totals. Check
`total_pages` before assuming there are no results. A successful analysis can
report `partial` coverage or `unavailable` for insufficient evidence. Inspect
individual component statuses and coverage as well. A missing measurement is
undefined. A measured zero is a value.

Tool failures set `isError` with a safe JSON object in structured content and
text. Check `error_code` and `message`. Argument errors can include `parameter`,
allowed values and bounds. A missing result (`result_not_found`), missing input
(`data_unavailable`) and unusable input (`analysis_unavailable`) require different
remedies. Protocol and HTTP transport failures retain their separate semantics.

Read `rate_limit.remaining` and `retry_after` in seconds. The 60-second window
is shared per peer address on anonymous HTTP, per authenticated client otherwise,
or per local STDIO process. Discovery, schema rejections and access denials do
not spend a slot. Authorized dispatches including failed data lookups count.
A rejected call at capacity returns `rate_limited` and a rounded-up wait.
An adapter restart resets the in-memory counters. Write receipts remain stable.

### Counts and ordering

SQLite Activity counts individual jobs and batch items. RQ counts queued jobs
and registry entries. The application requests a 24-hour success TTL. A registry
may still include expired entries. Reading it does not trigger cleanup. Durable
results can outlive those entries. `result_links` counts stored results, distinct
nonempty job IDs, results without a job ID and results assigned to campaigns.
An absent ID means unknown provenance. One job can produce several timeframes.
A campaign's backtest count counts linked runs, independent of job status.

* Search uses descending result ID to break ties in either direction.
* League follows the web ranking by Overall, Confidence, stored Score, date and ID. Check `ranking_method`, `overall_score` and `overall_status`. Stored fallbacks follow ranked strategies. Simulations change only the temporary stored-score calculation. Version 2.1 has no rejection gates. Missing indicator values contribute no points.
* Median ranks by source identity and timeframe, using the nearest score to
  the median as representative. Equal distances favor latest date, then highest
  ID. Groups sort by descending median, representative date and ID.

Use `compare_results` for two to five distinct IDs. It returns summary fields
in input order and rejects the whole comparison on duplicate or missing IDs.
Use individual tools for evidence or time series. General batch analysis would
multiply analysis work per rate-limit slot and risks exceeding the response
limit, so it remains outside this interface.

For SSH forwarding use the configured web port on both ends, normally
`ssh -N -L 127.0.0.1:5000:127.0.0.1:5000 user@server`. A different local
port can work in a browser while MCP rejects its Host header with HTTP 421.
When 5000 is already occupied, run the probe directly on the server.

For exact percentage calculations use 100 times the result fraction
`profit_total` when available. `profit_total_pct` can contain the rounded
comparison value. See [return conventions](05_USING_STRATSCORER.md#interpreting-returns).
