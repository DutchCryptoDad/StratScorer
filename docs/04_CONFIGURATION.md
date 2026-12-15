# Configuration

Application defaults, local overrides, integration secrets, service environment variables and database-backed settings have different lifetimes.

## `CONFIG.py`: application and backtest settings

The host operator manages optional Python overrides in
`data/CONFIG.local.py`. Treat that file and restored strategies as executable
code. The web form writes five validated settings to
`data/backtest-settings.json`, which takes precedence over the local defaults.
New jobs and downloads use saved form values immediately. Reload any already open Run Backtest page before submitting.

Backtest resource safety is configured through the production systemd environment:

- `BACKTEST_MAX_MEMORY_MIB` limits the aggregate resident memory of one Freqtrade process group. The systemd environment sets it to `2560` MiB by default.
- `BACKTEST_HOST_MEMORY_RESERVE_MIB` stops a backtest when available host memory stays below the reserve. The systemd environment sets it to `3072` MiB.
- `BACKTEST_MEMORY_SAMPLE_SECONDS`, `BACKTEST_MEMORY_BREACH_SAMPLES`, and `BACKTEST_TERMINATE_GRACE_SECONDS` control sustained-breach detection and graceful termination.
- `STALE_BATCH_MIN_AGE_SECONDS` controls how old missing worker jobs must be before the reconciler marks them cut off.

Unsafe values below 512 MiB fail closed. A resource cutoff never silently changes the requested timerange, pairs, or strategy.

| Setting | Meaning |
|---|---|
| `bt_tf` | Timeframes offered for normal backtests and downloaded by Admin |
| `bt_tr` | Freqtrade backtest timerange, for example `"20200101-20250101"` |
| `use_timeframe_detail`, `timeframe_detail` | Optional lower-timeframe intrabar simulation |
| `data_download_timerange` | Candlestick download range, for example `"20170101-"` |
| `lookahead_analysis_timerange` | Date range for lookahead checks |
| `recursive_analysis_timerange` | Date range for recursive checks |
| `strategy_analysis_timeframe` | Timeframe used by both strategy checks |
| `crypto_exch` | Exchange name used for data commands |
| `ft_dir`, `user_data_dir` | Freqtrade and user-data roots |
| `spot_cfg`, `futures_cfg` | Freqtrade configuration files |
| `strategies_dir` | Directory scanned for strategy files |
| `redis_host`, `redis_port`, `redis_db` | Set through the service environment below |
| `informative_patterns` | Legacy setting. Check the resolved strategy and the interval shown in Activity to identify informative-timeframe overrides. |

Use Freqtrade timerange syntax: `YYYYMMDD-YYYYMMDD`, `YYYYMMDD-`, or `-YYYYMMDD`. Ensure downloaded data fully covers the requested range and every relevant pair/timeframe.

Strategies with `can_short = True` are automatically run with `futures_cfg`; others use `spot_cfg`. `config_path` remains a legacy/general setting and does not override this automatic selection in queued backtests.

For strategies that use market orders, set `entry_pricing.price_side` to `"other"` for market entries and `exit_pricing.price_side` to `"other"` for market exits in the selected Freqtrade config. Check these settings when copying a config from another server.

**Run Backtest** shows the timerange, exchange, configured timeframes, and collapsible **Spot pairs** and **Futures pairs** lists from those two Freqtrade configs. The selected strategy determines which list is authoritative at queue admission. Verify wallet, stake, maximum open trades and market mode in the selected Freqtrade profile. [Admin → Settings](11_ADMINISTRATION.md#settings) controls the backtest dates and intervals.

## Editing configuration safely

The Admin form validates five fields and saves them in `data/backtest-settings.json`. It accepts a start date with an optional end date (`YYYYMMDD-` or `YYYYMMDD-YYYYMMDD`). Edit Python overrides directly in `data/CONFIG.local.py` as a trusted administrator. Keep a verified backup before changing paths or backtest settings.

Only after editing Python overrides directly, restart both consumers when idle and run health checks.

```bash
sudo systemctl restart stratscorer-worker stratscorer-web
sudo /opt/ss26/deployment/health-check.sh
```

Existing queued jobs may already contain old choices; finish or cancel them before changing test ranges or paths.

## `.env`: optional integrations

`/opt/ss26/.env` holds secrets and integration choices such as:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=
OPENROUTER_MODEL=anthropic/claude-opus-5.5
AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=false
OPENROUTER_MODEL_CHOICES=anthropic/claude-opus-5.5,anthropic/claude-sonnet-5.5,openai/gpt-5.6-luna,openai/gpt-5-mini
DISCORD_ENABLED=false
DISCORD_WEBHOOK_URL=
```

OpenRouter is the default cloud router and uses `OPENROUTER_API_KEY`; direct providers use `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. Local Ollama remains available with `AI_PROVIDER=local`. Never commit `.env`. Restart the web service after changing it, then use the redacted Admin AI panel for a smoke test.

`OPENROUTER_MODEL_CHOICES` is a comma-separated convenience list shown in report model selectors.
It does not cause automatic requests. Only `OPENROUTER_FALLBACK_MODELS` defines models StratScorer
may try automatically after the primary model fails.

### Outbound data controls

Use `AI_PROVIDER=disabled`, `AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=false`
and disable delivery in **Admin → Settings → Discord Integration** for offline
analysis without AI or Discord requests. On a fresh installation the Discord
default is `DISCORD_ENABLED=false`. Restart web after changing environment values. This profile leaves manual downloads available.
`AI_PROVIDER=local` sends data to the configured Ollama endpoint, which may
be on another host. Confirm its address and retention policy.

Cloud analysis can send strategy and pair names, calculated rules, risk,
performance, benchmark and trade summaries, prompts and conversation text.
Review the exact request before sending. Set
`AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=true` only if you may share the
implementation. Derived rules can reveal trading logic even with excerpts off.
OpenRouter fallback models can receive the same evidence. Catalog refresh
contacts OpenRouter for model capabilities. When delivery is enabled, confirming a report sends the strategy, timeframe, completion
time and metrics including score to Discord. Forum retry includes a thread title.

[Discord Integration](11_ADMINISTRATION.md#discord-integration) stores local
overrides in `data/discord.json` with file mode 0600. The webhook is a secret
stored in plain text. The application never sends it back to the browser.
Before the first save, `DISCORD_ENABLED` and `DISCORD_WEBHOOK_URL` supply
defaults. Saving in Admin overrides the enable flag. A saved URL overrides
the environment URL. A blank field preserves the current source, and removal
blocks the environment URL. Admin never edits `.env`. To return to environment
management, stop web, review both variables, remove the override file and
start web again.

## systemd environment

The installed services, manual worker, diagnostics and maintenance use
`deployment/config/environment` followed by optional
`deployment/config/runtime.env`. Keep that file private, administrator-owned
and readable by the service account. Use plain unquoted assignments without
spaces. For example, to select a separate local instance, set

```dotenv
REDIS_HOST=127.0.0.1
REDIS_PORT=16379
REDIS_DB=0
WEB_HOST=127.0.0.1
```

Choose an IPv4 loopback Redis address, a free port and database 0 through 15.
HTTP and MCP share `WEB_PORT` (default 5000). A saved override in `deployment/config/runtime.env` accepts 1024–65535 and must differ from Redis. To allow LAN reads, review the firewall and
set `WEB_HOST=0.0.0.0`. `WEB_LAN_ACCESS=read-only` is the default. With this bind address,
`WEB_LAN_ACCESS=full` enables unauthenticated administration and Python execution
for every reachable client. Never expose the server to the internet. Drain jobs before switching endpoints. Restart Redis,
worker, web and reconciler together. Inspect **Admin → Active service settings**
and run the health check. Retire old `system_params.json` files after review.
For a separate development process, export the matching variables explicitly.

## Strategy scoring weights

Open **Administration → Scoring Weights** to set the percentages for the ten v2
indicators. Enter percentages totaling 100 and select **Recalculate strategy scores**.
The app recalculates saved results in one database transaction. Active weights apply to future stored Scores. Overall uses separate fixed weights and determines the winning timeframe. Score can break a tie after Confidence or rank strategies without an Overall. Historical scores are retained. Missing indicators earn no points.

**Use default weights** fills in the shipped percentages. Select **Recalculate strategy
scores** to apply them. CLI recalculation and deployment verification use the active
profile once one has been applied.

## Process overrides and MCP

Set `STRATSCORER_DB_DIR` before startup to select the database directory and its local Python overrides. Environment values for `REDIS_HOST`, `REDIS_PORT` and `REDIS_DB` take precedence over the local file. Changing the database directory alone leaves strategy, candle and archive defaults pointing at the original host paths.

Configure the adapter separately following [MCP Server](19_MCP_SERVER.md). The web process needs the same explicit database directory and a separate operator credential for console access. Use MCP_WEB=1 to serve read-only /mcp on WEB_PORT. MCP_LAN_IP sets the address in the console examples. Any reachable client can read. Only authenticated LAN mode (lan) requires MCP_LAN_CIDR. Keep client tokens and OAuth credentials out of the web settings.
