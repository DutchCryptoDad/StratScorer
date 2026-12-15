# Find a screen or report tab

Choose the name you see in the navigation bar. For a first installation, start with [Installation](01_INSTALLATION.md). To check a finished run, open **All Results → Browse**, select its report and use the second table below.

## Main navigation

| Screen | Where to go |
|---|---|
| Run Backtest | [Choose strategies and timeframes](05_USING_STRATSCORER.md#run-a-single-strategy) · [Run a batch](05_USING_STRATSCORER.md#run-a-batch) · [Activity](05_USING_STRATSCORER.md#activity) · [Coverage](05_USING_STRATSCORER.md#coverage) |
| Strategy Analysis | [Lookahead Analysis](10_STRATEGY_ANALYSIS.md#lookahead-analysis) checks for future information. [Recursive Analysis](10_STRATEGY_ANALYSIS.md#recursive-analysis) checks sensitivity to startup history. |
| Strategy League | [Compare all scores](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#score-reference) · [Read the ranking](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#strategy-league) · [Understand grades and F*](08_SCORING_V2.md#research-gates) |
| All Results | [Browse and compare runs](06_RESULTS_AND_INDICATORS.md#browse) · [Browse & Manage](05_USING_STRATSCORER.md#remove-stored-results) · [Campaigns](05_USING_STRATSCORER.md#campaigns) |
| Documentation | Select a guide in the sidebar. Return to this first guide to switch tasks. Use browser Find to locate an exact chart or field name in the open guide. |
| Admin | [Settings](11_ADMINISTRATION.md#settings) · [Download data](11_ADMINISTRATION.md#candlestick-data-actions) · [Scoring Weights](11_ADMINISTRATION.md#scoring-weights) · [MCP Server](11_ADMINISTRATION.md#mcp-server) |

Missing controls? Read-only LAN access exposes a reduced menu. See [access modes](01_INSTALLATION.md#optional-lan-access-and-redis-selection). In full LAN mode anyone who can reach the web port can run uploaded Python and change settings. Keep the port off the public internet.

## Backtest report tabs

| Tab | Question it answers |
|---|---|
| [Performance Dashboard](06_RESULTS_AND_INDICATORS.md#performance-dashboard) | What did the wallet earn, how much risk was recorded and which metrics need a closer look? |
| [Charts Overview](07_CHARTS_AND_ROBUSTNESS.md#charts-overview) | Was growth steady? Which trades, pairs or signals drove the result? |
| [Trading Activity](15_TRADING_ACTIVITY.md) | When were entries clustered or scarce? Did busy periods make money? |
| [Trades](06_RESULTS_AND_INDICATORS.md#trades) | Which individual positions explain a jump or loss? What was each pair worth? |
| [Regimes, Cycles & Stress](18_REGIME_STRESS_AND_BTC_COMPARISON.md#period-charts) | How did the run behave across market conditions, extra costs and removal of large winners? |
| [BTC Comparison](18_REGIME_STRESS_AND_BTC_COMPARISON.md#btc-comparison) | How did the strategy compare with holding BTC over shared dates? |
| [Performance Score](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#performance-score) | Which returns, ratios and trade risks earned points? |
| [Robustness score](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#robustness-score) | How consistent are profits after accounting for concentration and costs? |
| [Risk Score](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#risk-score) | How do sampled wallet losses compare with realized drawdowns and recovery time? |
| [Evidence Confidence](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#evidence-confidence) | How many trades, active dates and periods support the result? |
| [Overall in the report summary](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#overall-and-missing-results) | How are the dimensions combined and why can a score be missing? |
| [Robustness](07_CHARTS_AND_ROBUSTNESS.md#robustness) | Did the result survive time slicing, resampling and overlapping windows? |
| [AI Analysis](09_AI_ANALYSIS.md) | Which claims are supported by saved evidence? What information leaves the server? |
| [Notes](06_RESULTS_AND_INDICATORS.md#notes) | How do I record a hypothesis, exceptions and a follow-up test for this result? |

## First run checklist

1. **Admin → Settings → Freqtrade Maintenance → List Spot Data**. Check BTC/USDT on 5m and 1h, including November and December 2023 for warm-up. **Download Spot Data** supplies missing candles for the configured range.
2. **Run Backtest**. Select SampleStrategy and only 5m. Choose **Add results**. Follow **Activity** until completion. Repeat for 1h.
3. **All Results → Browse**. Check both result IDs, intervals, dates and market. A single job can produce multiple results. League can show just one. [Walk through the example](06_RESULTS_AND_INDICATORS.md#worked-example).
4. **Admin → Settings → Freqtrade Maintenance → Download / Update BTC Benchmark** installs the optional series if you skipped it during setup or adds missing closed days. It enables BTC comparison and regime diagnostics for saved results. See [benchmark coverage](18_REGIME_STRESS_AND_BTC_COMPARISON.md).

## Setup and operations

| Task | Guide |
|---|---|
| Configure paths, services and limits | [Configuration](04_CONFIGURATION.md) · [Architecture](03_ARCHITECTURE.md) |
| Maintain the installation | [Updating](02_UPDATING.md) · [Backup and Restore](12_BACKUP_AND_RESTORE.md) · [Troubleshooting](13_OPERATIONS_AND_TROUBLESHOOTING.md) |
| Connect an assistant | [MCP Server](19_MCP_SERVER.md) · [OpenRouter](16_OPENROUTER_SETUP_AND_TESTING.md) · [Evaluate AI output](17_AI_QUALITY_EVALUATION.md) |
| Verify evidence | [Scoring v2](08_SCORING_V2.md) · [Source identity and rankings](14_RESEARCH_EVIDENCE_AND_RANKINGS.md) |

Keep the result ID, test dates and actual timeframe with every conclusion. A backtest describes a simulation under specific assumptions. It cannot establish future profitability.
