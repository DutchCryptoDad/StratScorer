# Admin · Settings, Scoring Weights and MCP Server

[Settings](#settings) · [Discord](#discord-integration) · [Data downloads](#candlestick-data-actions) · [Cleanup](#result-cleanup-maintenance) · [Scoring Weights](#scoring-weights) · [MCP Server](#mcp-server)

## Settings

| Panel | Purpose and verification |
|---|---|
| AI Provider | Inspect the masked provider and model. Refresh Model Capabilities updates available model information. Test AI Connection checks connectivity. Test Full Narrative can incur charges. Review [outbound data](09_AI_ANALYSIS.md#privacy-and-availability) first. |
| Discord Integration | Save or remove a webhook and test delivery. The test sends a real message. |
| Backtest defaults | Enter comma-separated intervals such as `5m,1h` and dates such as `20240101-20240401` for subsequent jobs. Detail timeframe uses finer candles for intrabar simulation. Verify those files exist. Choose Save defaults. Reload Run Backtest to see the new intervals. Existing results keep their original assumptions. |
| Active service settings | Compare the effective web listener and Redis settings with the intended installation. Check the version at `/healthz` and component status at `/api/service-health`. |
| Freqtrade Maintenance | Inspect installed software, inventory, markets and price data. Follow Command Output to completion. |
| Result Cleanup Maintenance | Inspect prior operations, recover interrupted cleanup and restore eligible retired strategy files. |

Open Admin locally, via SSH or directly in full LAN mode. The settings form validates
timeframes, backtest dates, spot and futures download dates, the detail switch and detail timeframe.
Saving applies immediately. Each new job keeps the settings selected at submission, including batch items and retries. Changing the form does not start a download or interrupt running jobs. The service panel shows
the effective web and Redis settings. See [Configuration](04_CONFIGURATION.md)
for changes to paths, network settings and outbound processing.

Review strategy source, dependencies and provenance before allowing a file
into the external strategy directory or approving a quarantined upload.
Freqtrade runs this Python code as the service user. Keep private keys and live
exchange credentials outside its reach. Only trusted operators should be able
to write the checkout, runtime settings or strategy files.

### Try a longer scoring run from the example installation

1. Under **Backtest defaults**, enter `1h,5m`, backtest dates `20240101-20261201` and download dates `20231101-20261201`. The two extra months provide warm-up history for this example. Leave detail off. The end date is exclusive.
2. Select **Save defaults**. A warning means the requested download range would leave part of the test uncovered. It does not check existing files.
3. Under **Freqtrade Maintenance**, choose **Download Spot Data**. After completion use **List Spot Data** and verify BTC/USDT coverage for both intervals. Check actual start dates and gaps, especially after extending an older dataset.
4. Reopen **Run Backtest** and confirm the displayed period. Run SampleStrategy on 1h alone with **Add results**. Inspect the new result ID in **All Results**. Repeat on 5m. The League can retain an earlier winner.
5. The three-month installation check is shorter than the 180-day standard score minimum. Even a long test may have too few closes or unavailable indicators. See the [score requirements](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#score-preview-and-report-tabs).

## Discord Integration

Open **Admin → Settings → Discord Integration** using your selected access
mode in [Installation](01_INSTALLATION.md). In Discord, copy the complete
webhook URL from **Server Settings → Integrations → Webhooks** for the target
channel. This URL contains the credential. Treat it as a password.

1. Paste the HTTPS URL beginning with `https://discord.com/api/webhooks/`.
   Choose **Enable Discord delivery** and click **Save Discord**.
2. Check the status. The masked field never displays the saved URL.
   Leaving it blank preserves the credential. Changes apply immediately.
3. Click **Send Test Message** to send only “StratScorer test message”.
   Check the destination. A forum channel may receive a new test thread.
4. Use **Send to Discord** on a report to share the strategy name, timeframe,
   completion time, score and trading metrics. Saving settings alone sends nothing.

Clear the checkbox and save to pause delivery. **Remove Webhook** forgets the
locally saved credential and suppresses any environment fallback. It leaves
the original environment file, existing backups and Discord itself unchanged.
Revoke a compromised webhook in Discord. To resume, paste a new URL and save.
See [Configuration](04_CONFIGURATION.md#outbound-data-controls) for precedence.

## Freqtrade information actions

| Button | Current action |
|---|---|
| Status | Runs `freqtrade --version`; verifies the binary, not service health |
| Version | Runs the same version command |
| List Strategies | Lists strategies in `CONFIG.strategies_dir` |
| List Exchanges | Lists exchanges supported by installed Freqtrade |
| List Pairs | Lists pairs for `CONFIG.crypto_exch` as JSON |
| List Markets | Lists markets for the configured exchange as JSON |

For actual StratScorer status use:

```bash
sudo /opt/ss26/deployment/health-check.sh
```

## Candlestick data actions

**Which download do I need?**

| Goal | Action |
|---|---|
| Backtest spot or futures | Select **List Spot Data** or **List Futures Data**. Download missing candles for the corresponding market, then check the dates again. |
| Compare saved results with BTC or investigate regimes | Select **Download BTC Benchmark**. It downloads an independent daily BTC/USDT series. Refresh the page and check the installed-through date. Existing backtests can use it immediately. |

The [benchmark snapshot](01_INSTALLATION.md#install-the-optional-btc-benchmark) is independent of the backtest dates and selected candle intervals. Its status can be stale for recent runs yet fully cover an older run. The two market downloads below serve a different purpose.

**Download Spot Data** runs Freqtrade with `spot_cfg`; **Download Futures Data** uses `futures_cfg`. Both use:

- `data_download_timerange`;
- every timeframe in `bt_tf` plus the detail interval when enabled, without duplicates;
- the configured exchange data directory;
- Feather OHLCV format;
- the pair whitelist and market mode from the selected Freqtrade config.

The commands update/extend local candle files; they do not recalculate existing stored backtests. Run new backtests to use new candles. Downloads can take a long time and stream output to the panel. Check the final exit code and errors, especially missing markets or unavailable old candles.

The Freqtrade maintenance panel allows 30 seconds per regular command and
two hours for candle downloads. The clock starts when the process launches,
even when it emits no output. Stopping the web service cancels these commands.
Output is limited to 1,000 lines of up to 2,048 bytes, including completion messages.
If Redis loses the final status, the panel stops polling after one additional
minute plus any in-flight request. It reports an unknown outcome.
After an interruption, check the available candle dates before using them.

**List Spot Data** and **List Futures Data** show locally available datasets and timeranges. Use them before backtesting or strategy analysis to confirm that every pair and timeframe covers the requested range.

## Service and log administration

```bash
sudo systemctl status stratscorer-{redis,worker,web}
sudo systemctl restart stratscorer-worker stratscorer-web
sudo journalctl -u stratscorer-worker -f
sudo /opt/ss26/deployment/logs-viewer.sh all -n 100
```

Restarting the worker interrupts active work. Check **Run Backtest → Activity** and any open Batch Backtest status page first. Avoid restarting Redis while jobs are queued or active.

## Result Cleanup Maintenance

This panel is the audit and recovery surface for cleanup operations. **Refresh cleanup history** lists persisted previews/manifests and their status. A `partial` operation can retry only its remaining filesystem/source work. A stale `running` operation can be reconciled and released only after confirming that no web process is still executing it.

Use **Scan for stale batches** when Activity reports no queued/running work but cleanup still reports active job or batch-item blockers. The scan fails closed if Redis/RQ cannot be checked. It reports only old database-active batches whose RQ job is missing or terminal, plus terminal batches that still contain unfinished item statuses. Review the batch ID, reason, unfinished count, and completed count before choosing **Reconcile**. Reconciliation performs one atomic database update, preserves completed/failed items and all backtest results, and marks only pending/queued/started/running items as aborted.

The retired-source list contains strategy files moved by an explicitly requested, hash-verified retirement. **Restore** returns an eligible source to the active strategy directory; conflicts or changed files are not overwritten. Permanent purge of retired sources, orphan handling, and SQLite `VACUUM` are intentionally absent from the web UI and require the reviewed maintenance procedure in [Operations and Troubleshooting](13_OPERATIONS_AND_TROUBLESHOOTING.md#bulk-result-cleanup-runbook).

## Scoring Weights

These controls change the stored Score. [Overall](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#score-reference) uses fixed weights. Score breaks ties after Confidence and ranks fallback results.

Review the ten percentages and the total. **Use default weights** loads the defaults into the form. Confirm the values before **Recalculate strategy scores**. This affects stored scores and can change rankings. Check the same result ID before and after the operation.

The form requires exactly 100% in total. Check the counts processed, scored and unavailable. See [Stored Score](08_SCORING_V2.md) to preview a change.

## MCP Server

| Panel | What to check |
|---|---|
| Local operator access | Unlock locally with the operator credential. Refresh to inspect current settings. Lock when finished. |
| Streamable HTTP | Check the displayed endpoint, mode, permissions and heartbeat. The standard read-only endpoint shares the web port. Full LAN web access does not unlock this policy console. |
| Client access | Match the client identity and minimum permissions to its use. A client with proposal rights still needs an operator decision. Keep tokens out of shared configuration examples. |
| Proposals | Check who requested which action and the target. Approve only the intended action. Verify a submitted job under Activity. |
| Recent activity | Check the recorded outcome after changing access or making a decision. |

**MCP Server** at `/admin/mcp` shows remote access policy, listener heartbeat, URL-only read examples or authenticated client grants, proposals and recent activity. Connect locally, unlock with the separate operator token and refresh before deciding. Check the client, subject, target, timeframes and text. Reject requests you do not recognize. Approval dispatches immediately. A completed queue request means a job was submitted. Check Activity for its eventual outcome. Lock the console when finished. See [MCP Server](19_MCP_SERVER.md).
