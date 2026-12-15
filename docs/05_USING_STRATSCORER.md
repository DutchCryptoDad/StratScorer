# Run Backtest · Activity and Coverage

[Run a single strategy](#run-a-single-strategy) · [Run a batch](#run-a-batch) · [Activity](#activity) · [Coverage](#coverage) · [Browse & Manage](#remove-stored-results) · [Screen index](START_HERE.md)

## Before you start

Use **Execution context** to check exchange data, timerange, intervals and pair lists. Verify the actual files with **Admin → Settings → Freqtrade Maintenance → List Spot Data** or **List Futures Data**. Include enough earlier candles for indicators to warm up.

| Control | Effect |
|---|---|
| Upload files | Adds trusted Python source to the strategy directory. Read the per-file status and message. Only upload code you are willing to execute as the service account. |
| Select uploaded / Select not tested | Choose newly uploaded strategies or find gaps in saved history. Check the selection count and intended timeframes before submitting. |
| Search and Status | Narrow the visible inventory. Changing the page or filter can leave previously selected items active. |
| Table header checkbox / Clear | The checkbox affects selectable strategies on this page. Clear resets the strategy selection across pages. |
| Timeframes | Select the intervals for the requested runs. The empty selection means all configured intervals. Select one explicitly for a single-interval test. |
| Existing results | Add retains prior runs. Replacement is available for one strategy. Skipping existing work is available for a batch. Review the scope below. |

Backtest activity distinguishes normal failures from safety intervention. `Failed` means Freqtrade or StratScorer returned an ordinary error, `Aborted` means a user stopped the run, and `Cut off` means StratScorer stopped the process to protect host memory or reconciled a disappeared worker. Cut-off jobs are not retried automatically. Reduce the timerange or pair set, optimize the strategy, or use a host with more memory before retrying.

Strategies whose class name is defined in more than one Python file remain visible but disabled. The interface lists the conflicting filenames; remove or retire the unwanted copy before queueing that class.

## Run a single strategy

1. Open **Run Backtest**.
2. Browse the strategy list, search by strategy name or filename, or upload a `.py` file. Use **Select not tested** to find strategies with no test history.
3. Select one strategy and the required timeframes. Clearing every checkbox requests all configured intervals for both single runs and batches. Informative strategies use their resolved interval.
4. Click **Run backtest**. If the strategy has saved results, even for different dates or intervals, choose **Cancel** (or Escape) to stop, **Add** to keep the history and save a new run, or **Update** to replace the entire history for this strategy.
5. After queueing, StratScorer opens the stable **Activity** URL for that job. Watch its status and logs there; refreshing the page does not lose the selected job.

Before queueing, Freqtrade itself resolves and instantiates exactly one strategy class. The worker resolves it again at execution time. StratScorer then archives content-addressed result and strategy files, a secret-redacted effective configuration, selected parameters, hashes, timerange, timeframe, and resolver metadata. No experiment, holdout, or trial fields are required. Unknown, ambiguous, invalid, and path-like inputs are rejected before a job exists.

When you choose **Update**, StratScorer replaces every stored timeframe for that strategy only after all newly requested timeframes finish successfully. Until then, the previous results and files remain available. A failed or cancelled replacement removes its partial new rows and keeps the previous generation. Overwrite is rejected while another job for the same strategy is queued or running.

Activity shows the requested interval followed by an arrow and the resolved
interval when an informative strategy overrides the selection. A literal
empty informative_pairs list or tuple does not force that override. Dynamic
hooks are treated conservatively. Check the archived interval for each
result. Older effective_timeframe fields may contain the resolver default.
A multi-interval job without an override has no single effective interval.

## Run a batch

Open **Run Backtest** and select multiple strategies. Use **Upload files**, **Select uploaded**, or **Select not tested**, or search the paginated strategy inventory. Selections remain active while moving between result pages and filters. Choose the required timeframes and one existing-results mode:

- **Add results** — queue the selected strategies and retain existing stored results.
- **Skip already tested** — skip an entire selected strategy when the requested timeframes already have a match. Check coverage first.

Choose **Run batch backtest**. In the status table **Strategy** identifies the batch item, **Status** includes the current timeframe, **Results** links to saved runs and **Details** can show errors, elapsed time and the remaining timeout budget. A timeout budget is the time left before a limit, not a completion forecast. Use **Show batch logs** when the progress count stalls.

Batch work is processed by the worker and can take hours. Closing the browser does not cancel it. Each queued batch has a stable Batch Backtest status URL. Use its status/log controls to diagnose failures and the abort action to request cancellation. Deleting a job record is different from deleting a completed backtest result.

Batch queueing uses the cached strategy inventory so the browser is not held open while Freqtrade loads every selected strategy. The worker still resolves each strategy with Freqtrade before running it; an unknown or ambiguous strategy is recorded as a failed batch item and the remaining items continue.

## Activity

The Backtests navigation contains three independently loaded sections: **Run Backtest**, **Activity**, and **Coverage**. Moving between them does not load the complete strategy and backtest history into one page.

**Run Backtest → Activity** shows queue counters, running work, and server-paginated recent jobs. Search by strategy or job ID and filter by status. Queue and job polling occurs only on this operational view or on an explicitly opened batch.

| Activity status | Next action |
|---|---|
| Queue unconfirmed | Check the job ID and refresh before retrying. A request may already have reached Redis. |
| Queued / Running | Check queue depth, workers and live logs. One worker can process several intervals in sequence. |
| Completed | Confirm the expected result IDs and actual intervals in All Results. |
| Failed / Aborted / Canceled / Cut off | Read the error and last log lines. Check available data, user cancellation and resource limits before submitting again. |

Use the job detail page for **Live logs**. **Delete selected** removes eligible job records. Use [Browse & Manage](#remove-stored-results) when you intend to delete results. For an interrupted batch, check the [cleanup controls](11_ADMINISTRATION.md#result-cleanup-maintenance).

## Coverage

**Run Backtest → Coverage** distinguishes tested, running/queued, failed, not tested, and missing strategy files. Search, filtering, sorting, and pagination are handled by the server so this view remains bounded with thousands of strategies. Use it to find gaps, but inspect the selected timeframes and test period before assuming two results are directly comparable.

Use **Refresh** after adding a file. **Backtests** counts stored evidence, **Failures** shows unsuccessful attempts and **Pending** indicates outstanding work. **Last tested** is the run time. A missing file can coexist with historical results. Succeeded means some evidence exists, even if a particular interval or date range is missing.

Run Backtest shows a compact execution context with timerange, exchange, configured timeframes, and collapsible **Spot pairs** and **Futures pairs** lists. The selected strategy's `can_short` capability determines which configuration and pair list queue admission uses. Check wallet, stake, maximum open trades and trading mode in the selected Freqtrade profile before a large batch. A wrong whitelist or market mode can invalidate an otherwise successful run.

## Results and reports

- **All Results → Browse** lists stored backtests through bounded server-side pages and opens each report.
- **All Results → Browse & Manage** provides the filter, selection, preview, and confirmation workflow for safe bulk cleanup.
- **Strategy League** shows the highest Overall per strategy, falling back to stored Score if no Overall is available. Open **All Results** to compare every timeframe.
- **Campaigns** at `/campaigns` shows groups, progress and aggregate summaries. Creating a campaign alone does not attach existing results or queue jobs.
- A report contains performance, trading activity, regime and cost stress, BTC comparison, robustness, charts, trades, optional AI analysis, narrative output, and export actions. The **Trading Activity** tab identifies relative busy/quiet windows and separates profitable from unprofitable bursts; see [Trading Activity: Busy and Quiet Periods](15_TRADING_ACTIVITY.md). The deterministic benchmark tabs are explained in [Regime, Stress, and BTC Comparison](18_REGIME_STRESS_AND_BTC_COMPARISON.md).

Use League to shortlist, not to make a deployment decision. Open every shortlisted report and compare test period, market mode, trade count, drawdown, score status, and robustness flags.

## Campaigns

Open `/campaigns` for the separate grouping page. Enter a name and choose **Create Campaign**. **View** opens group details. **Complete** changes the group status. Check the linked sample before interpreting aggregate figures.

Creating a campaign creates an empty group. This version has no control
to attach a run from Run Backtest or to assign existing results. A batch
does not populate a campaign. Use **All Results** to compare independent
runs. Campaign summaries only cover results already linked in stored data.

## Interpreting returns

The result API exposes `profit_total` as a fraction. Multiply it by 100 for
the unrounded percentage. The comparison field `profit_total_pct` can be
rounded by Freqtrade (for example 1.00 for 0.998859986 percent). Use
unrounded returns from non-overlapping periods for compounding. The daily
trade and profit averages in the report divide by days with a closed trade,
excluding inactive calendar days. With no losing trades the engine can
report profit factor 0. The stored model gives an unavailable factor no points. It still scores the other indicators. Check the sample and loss count before comparing runs.

## Remove stored results

Open **All Results → Browse & Manage**. the ordinary Browse section is non-destructive. Filter by strategy, grade, timeframe, market, profitability, score, or date. **D or worse** selects D, F, and F* but deliberately excludes N/A. Select individual rows, the current page, all matching results, or use **Expand to selected strategies** to include every stored timeframe for explicitly selected strategies.

Keep **Retire eligible active strategy sources** off when only result history should be removed. Turn it on only when eligible, unchanged strategy files should also leave Run Backtest and Coverage and move into recoverable retirement.

Click **Preview cleanup** and review the exact records, dependent rows, terminal/partial jobs, files, retained unsafe/shared artifacts, eligible bytes, source actions, and active blockers. Under **Final confirmation required**, copy the displayed phrase into the **Confirmation phrase** field exactly, including capitals and spaces. **Delete previewed results** remains disabled until it matches and no active blocker exists. The persisted preview IDs—not the current filter—are executed. See the production checklist and recovery details in [Operations and Troubleshooting](13_OPERATIONS_AND_TROUBLESHOOTING.md#bulk-result-cleanup-runbook).

## Result actions

From a stored result you can download archived strategy and backtest JSON files, export the report to Word, edit Markdown notes and send a summary through the configured Discord webhook. Remove one or many stored results through **All Results → Browse & Manage** so the database and owned artifacts remain consistent.

Cleanup affects stored results and provenance. Create a verified backup first when the result may be needed later. By default, selected database records and eligible unreferenced archives are removed while active strategy sources and shared or unsafe files are retained. Never remove archived files manually because the database-to-artifact reconciliation gate will then reject future backups.

## Recommended research sequence

Backtest success → inspect score and charts → run strategy bias/stability checks → request optional AI interpretation → perform any external validation you consider appropriate. StratScorer does not administer freezes or holdout stages, and a backtest or favorable AI analysis is not proof of future profitability.

## Query results through chat

Start with `search_results` and cite the returned IDs. Ask for the score, evidence coverage and BTC comparison for a specific run. Local STDIO can read results. A remote client with additional rights can propose actions for approval in **Admin → MCP Server**. See [MCP Server](19_MCP_SERVER.md).
