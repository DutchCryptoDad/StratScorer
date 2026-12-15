# Strategy League · Ranking and evidence

## Strategy League

Open **Strategy League** to see a single winning timeframe for each strategy with a stored score. See the [score reference](#score-reference) for every preview indicator and a [worked report](#worked-report). Start with **All Timeframes**. Search by name and check **TF**, **Score**, **Trades**, **Profit %** and **DD %** together. See the [column and KPI guide](06_RESULTS_AND_INDICATORS.md#browse) for the other metrics.

**Timeframe** filters the winners already selected. If 5m won and you filter for 1h, the strategy disappears even when it has a 1h run. Open **All Results → Browse** to see that run. **Favorites only** checks the winning name and timeframe together. A change of winner can change the filtered list.

Use the column headings to change the display order. Opening a report by ID lets you check the test period, costs and sample. **Export to Markdown** creates a table for review. Keep IDs with your conclusions. A change in the [scoring weights](08_SCORING_V2.md) can change the winners without changing trade history.

[How ties and medians work](#how-strategy-league-ranks-results) · [Compare individual runs](06_RESULTS_AND_INDICATORS.md#compare-backtest-results) · [Screen index](START_HERE.md)

## No research administration required

Running a backtest requires only strategies and timeframes. StratScorer does not ask for experiment families, research roles, holdout labels, freezes, or trial IDs. Historical database columns for those concepts remain only for upgrade compatibility and do not control current rankings.

## What StratScorer records automatically

At execution and result import, StratScorer records:

- the resolved strategy identity and exact archived source hash;
- a filtered analysis configuration and its hash;
- selected strategy/execution parameters;
- result artifact hash, timerange, timeframe, market type, and resolver details;
- one provenance identity linking those inputs to the stored result.

Artifacts use content-addressed filenames. A later strategy or configuration with the same original filename therefore cannot overwrite evidence referenced by an older result.

## How Strategy League ranks results

Strategy League selects the highest unrounded Overall for each strategy across runs and timeframes. Ties use Confidence, then stored Score, then date and ID descending. Without an Overall for any run of that strategy, the best stored Score appears below ranked strategies. A historical non-rejected score wins a stored-score tie before date. All Results keeps every run.

MCP `get_rankings` follows the Strategy League page by default. The separate `/api/ranked-strategies` endpoint and MCP `get_rankings(view="median")` group by automatic source identity and timeframe and rank by the median of scored repetitions. The representative run is closest to the median. Its stored performance score can differ from the ranking score. Check evidence counts and compare like-for-like test conditions before drawing conclusions.

Source changes produce a new identity. StratScorer deliberately does not guess that two modified strategies are independent or identical. Optional AI family classification describes their trading concepts after analysis is requested, but it never changes calculated scores or ranking values.

## Limitations

Automatic provenance proves which stored artifacts and inputs belong to a result; it does not prove that the tested period was unseen or that future performance will match the backtest. Formal experiment and holdout administration is outside StratScorer's scope. Use rankings to prioritize inspection, then review calculations, charts, robustness, concentration, bias checks, and any external validation you choose.

## Analysis configuration and existing archives

New imports retain selected trading settings such as timeframe, market mode,
stake, fee, ROI and explicit trading pairs. Provider settings, arbitrary
nested data, pair patterns and unknown fields are omitted. Use the original
private configuration to reproduce a run. Original ZIPs, archived strategy
code, results and even filtered settings may contain private information.

### Reviewing older copies

1. Restrict access to existing archives and pause writers. Create and verify
   a [private backup](12_BACKUP_AND_RESTORE.md) before any changes.
2. On an isolated copy, inventory the configuration paths referenced by the
   database, unreferenced snapshots, original ZIPs, replicas and older backups.
   Check locally for secrets without copying values to logs or tickets.
3. Revoke and rotate exposed credentials. Keep original evidence private.
   Reimporting an existing run preserves its historical configuration and hash.
   For a new analysis copy, import into a separate empty installation and
   compare settings, trades, scores and artifact hashes. A changed filtered
   configuration produces a different hash. Never edit linked snapshots in place.
4. For encrypted recovery copies, verify the recipient fingerprint, create the
   backup with `--encrypt-recipient` and test decryption and a restore dry run
   on an isolated host. Protect the private key separately. Encryption leaves
   the local plaintext recovery set in place. Apply private storage permissions
   and retention rules to both forms and all replicas. Keep them out of Git.

## Repeating a result import

Each ZIP is identified by the SHA-256 of its full bytes. A renamed copy is
the same input. A replacement with different bytes, including a repacked ZIP,
is a separate input. Explicit replacement runs can still request a fresh row.

The scan reads each ZIP once to identify it. Completed imports skip extraction
and scoring when all strategy rows, score histories, expected trade counts and
linked files are present. This checks file presence only. Use backup verification
for a full artifact integrity check. Older imports with a recorded ZIP digest
are checked on the first scan to establish completion. Rows without a source
digest cannot be matched reliably by filename.

One database transaction covers all strategies in a ZIP. Immutable files can
survive a rollback and are reused on retry. Bulk processing continues past a bad
ZIP. The task reports processed, skipped and failed counts with per-file outcomes.
For queued work, inspect the job's `import_summary` metadata even when RQ reports
failure. Fix the failed sources and rerun. Already completed inputs are skipped.

## Score preview and report tabs

The research model `research.v3.1` uses four dimensions to calculate Overall. League, Markdown and MCP use the same winner. The Score column displays the stored number in its grade color. Select a number to see its calculation. The report, Word export and MCP result detail include research evidence. Check for limited evidence, thin periods and unavailable indicators. Horizontal scrolling exposes the remaining columns on small screens.

Within each tab, expand an indicator for the source, direction and endpoints.
The score is `100 × clamp((value − zero endpoint) / (full endpoint − zero endpoint), 0, 1)`.
For an inverse scale, the full endpoint is lower. Points equal score times
the indicator's percentage weight. Context rows carry no weight. For example,
15% CAGR on the −20% to 50% scale earns 50 points out of 100 and contributes
17.5 to Performance at 35%. Values are rounded only for display.

- **Performance Score** uses engine CAGR, Sharpe and Sortino, profit factor
  from absolute closed P&L and mean realized R using each initial stop.
  Win rate, payoff, net return per total entry notional and BTC comparison
  are context. BTC covers only the shared period shown in the expanded row.
- **Robustness** combines profitable calendar half-years, six-month rolling
  windows, simulated profitable paths, top trade concentration and additional
  cost headroom. Standard periods require ten closes. Indicative periods require three. The new simulation
  uses 1,000 paths with NumPy seed 1337. It samples contiguous ten-day blocks
  with replacement, shortens blocks for shorter series and truncates to the
  original calendar length. The legacy diagnostics below use their original
  observations and rules. Removing winners holds other trades fixed. No
  orders are replayed. Parameter sensitivity needs separate matching runs.
- **Risk Score** rewards smaller daily drawdowns, shorter recovery and
  smaller downside extremes. The peak includes initial capital. Time below
  the peak counts UTC closes, including flat days. The final unrecovered
  spell counts for the maximum and is excluded from median recovery.
  Maximum drawdown also considers the sampled wallet when available.
  The other five weighted indicators use realized daily values.
- **Evidence Confidence** measures sample size, first-to-last close span, distinct close
  dates and qualifying half-years. It cannot certify independence or
  predictive power. A losing method can have extensive evidence. Missing
  bias, walk-forward and out-of-sample tests are explicitly unverified.

Overall = `(1 + Performance)^0.30 × (1 + Robustness)^0.30 × (1 + Risk)^0.25 × (1 + Confidence)^0.15 − 1`. Use points from 0 to 100. Adding one before the weighted geometric mean and subtracting one afterwards preserves four equal scores and prevents one zero from erasing all other dimensions. Missing indicators contribute zero points at their original weights. A missing Risk dimension contributes zero in this formula. Score is separate.

The UTC calendar excludes an exact midnight end unless a trade actually closes there. Realized equity must reconcile to the ending wallet. Report limits are 64 MiB, 100,000 trades and 10,000 calendar days. Ranking snapshots are saved during import and recalculation. The report reads the archive independently. These weights are exploratory.

### Indicative estimate for infrequent trading

**Experimental research only.** A high score can occur during a single favorable market phase. It cannot predict profit or authorize live trading. Daily realized drawdowns can miss losses on open positions. Confidence measures activity and coverage. More trades can also mean more fees. Compare the same dates, market, position sizes and fees before comparing different timeframes.

A run with fewer than 30 trades or no eligible standard half-years or windows can use a separate estimate. The same rules apply to every timeframe, including intraday strategies. The program checks the sample before considering returns. It awards no bonus for using daily candles or earning a profit.

| Minimum for the indicative estimate | Requirement |
|---|---|
| Closed trades | 10 |
| Distinct UTC dates with closes | 10 |
| First through last close | 365 days inclusive |
| Calendar half-years | At least two with three or more closes each |
| Rolling windows | At least one with three or more closes |

The three-close rule only affects the two profitability fractions in Robustness. Confidence keeps the standard ten-close count. Missing windows earn no points. Independent validation diagnostics are unchanged.

For example, consider 12 trades on separate dates across two years, three in each half-year. With all inputs present, Robustness can now measure four half-years. Confidence gives zero points for qualifying half-years because none contains ten trades. With nine trades the thin-period estimator cannot be used. Other metrics still contribute to Overall.

Look for **Indicative** in the Overall column. Open the report to see how many dates and periods were used. Compare the underlying trades, cost headroom and drawdowns before acting on a difference in scores. Sorting combines both types of estimate. A high indicative value has less supporting evidence. Check the missing-input warnings alongside the score.

## Score reference

Read the **stored score** and its grade using [Scoring v2](08_SCORING_V2.md). To investigate an experimental result, use the same result ID throughout. Sorting the displayed winners does not change the selected timeframes.

Each table gives the raw value earning zero, the raw value earning full credit and the maximum points **within that dimension**. All intermediate values interpolate linearly. A zero in one row costs only that row's points. A zero for a dimension reduces Overall without erasing other dimensions.

### Performance Score

**No losing trades observed** means at least one trade closed and none closed below zero. Break-even trades count as non-losing. Zero trades have no evidence. The warning itself changes no points. Profit factor is undefined with zero gross losses. Sortino can also be unavailable. Available indicator weight is the sum of weights with usable values. Missing Profit factor (25%) and Sortino (10%) leave 65% coverage. This is coverage, not a score. The other 65% can still earn points. Those missing weights never move to another indicator.

| Indicator | Unit | Zero | Full | Points | How to read it |
|---|---|---:|---:|---:|---|
| CAGR | % | -20 | 50 | 35 | Annualized growth from the engine, multiplied by 100. Short runs can exaggerate growth. |
| Profit factor | × | 0.6 | 2 | 25 | Sum of winning amounts divided by absolute losing amounts. No losses leaves this undefined. A value of 1 breaks even. |
| Expectancy | R/trade | -0.2 | 0.4 | 20 | Average of each trade's profit ratio divided by its absolute initial stop ratio. All trades need a usable nonzero stop. A very tight stop can dominate the mean. |
| Sharpe | ratio | -1 | 2 | 10 | Engine return relative to overall variation. Check for infrequent large closes. |
| Sortino | ratio | -1 | 3 | 10 | Engine return relative to downside variation. Few losses can make this unstable. |

The preview treats an engine value of −100 for CAGR, Sharpe or Sortino as missing before unit conversion. See [dashboard indicators](06_RESULTS_AND_INDICATORS.md#key-performance-indicators) for the engine conventions.

**Win rate** counts positive closes over all trades, including flat trades in the denominator. **Payoff ratio** compares average win to average absolute loss. A high win rate can hide a poor payoff ratio. **Capital efficiency** divides net profit by total entry notional (sum of amount times entry price), expressed as a percentage. Repeated use of the same capital counts repeatedly. **Excess return vs BTC** subtracts BTC return from strategy return in percentage points on shared dates only. Check the dates before comparing this to full-run growth.

### Robustness score

Open **Robustness**. The first panel awards partial credit. The [three validation tests below it](07_CHARTS_AND_ROBUSTNESS.md#robustness) retain their separate pass criteria. A high score can coexist with a failed test, for example when gains occur in many periods but one period supplies most of the profit.

| Indicator | Unit | Zero | Full | Points | How to read it |
|---|---|---:|---:|---:|---|
| Profitable half-years | % | 0 | 100 | 20 | Share of eligible Jan–Jun and Jul–Dec slices with positive net profit. Partial slices count. |
| Profitable windows | % | 0 | 100 | 20 | Share of eligible six-month windows with positive return. Starts advance one month. Windows at the end can be shorter. |
| Positive simulation paths | % | 0 | 100 | 25 | Fraction of resampled histories ending above starting equity. A flat ending earns no credit. |
| Largest winner share | % | 60 | 0 | 15 | Largest winning trade divided by gross winnings. A large share suggests dependence on one event. Undefined without winners. |
| Cost headroom | bps | 0 | 50 | 20 | 10,000 times net profit divided by total entry notional. At 20 bps, another 0.20% round trip per entry would consume the net gain at unchanged fills and sizes. |

Each slice or window needs ten closes for the standard preview or three for an indicative estimate. No eligible periods means missing evidence. Overlapping windows reuse trades. Both cost measures require positive entry notional for every trade.

Simulations draw overlapping ten-day blocks with replacement from daily realized returns, including flat days. Blocks are shortened for histories under ten days. The calculation compounds each path, truncates to the original length and uses 1,000 paths with NumPy default_rng seed 1337. **Simulated drawdown p95** is the 95th percentile of each path's maximum decline from peak. **Simulated loss ≥ 90%** counts paths reaching that decline at any time. These simulations reuse observed events and cannot estimate liquidation or unseen shocks. The validation plots use the archived observation series and their own block rule.

**Without best trade** and **Without top five** subtract up to that many largest winners from net profit and divide by starting capital. Subsequent stakes stay fixed. **Profitable BTC regimes** counts trend groups with positive net profit using entry dates. Read it with BTC regime coverage. **Parameter sensitivity** needs separate comparable parameter runs and stays unverified here.

### Risk Score

Higher means smaller measured losses or shorter recoveries. A high score can still hide substantial exposure. Read the drawdowns and Evidence Confidence before comparing runs.

**What changed in preview 3.** Only the 30 points for maximum drawdown can change with wallet data. Compute each decline from its own running peak, then use the larger percentage. The other 70 points still measure realized daily outcomes. Performance, Robustness, Evidence Confidence, all weights and the stored V2 score keep their existing definitions.

- **Realized daily drawdown** uses trades closed each UTC day. It can miss losses during open positions.
- **Sampled wallet drawdown** uses Freqtrade’s archived `wallet_stats.max_relative_drawdown` fraction multiplied by 100. It reflects open positions at sampled times. It differs from the percentage at the largest currency loss. Sampling can miss intrabar moves and the last sample may precede forced exits.
- **Realized only** in the League means the wallet summary is absent or fails basic consistency checks. StratScorer checks finite values, starting capital, sample extrema, first and last sample and feasible decline bounds. This checks the summary without rereading the raw wallet series. Compare runs with matching coverage and sampling intervals.
- When the calculated Risk score would display as 100.00, Risk shows **N/A** and contributes zero in Overall. No decline was measured. This does not imply zero future risk.

**Example.** A realized curve that never falls can accompany a wallet decline of 5.75%. Maximum drawdown earns 30 × (1 − 5.75 / 60) = 27.125 points. With the full 70 realized points this gives 97.125 before display rounding. This score cannot tell you the probability of avoiding a future loss.

**Daily series.** For each UTC day add all closing profits and losses to the previous wallet. Carry it forward on days without closes. The running peak includes the starting wallet. Daily drawdown is 100 times the difference between peak and wallet divided by peak.

| Indicator | Unit | Zero | Full | Points | How to read it |
|---|---|---:|---:|---:|---|
| Maximum drawdown | % | 60 | 0 | 30 | Larger of realized daily and available sampled wallet declines. |
| Ulcer Index | % | 35 | 0 | 20 | Root mean square of daily drawdowns. Persistent deep losses matter more than brief small losses. |
| CDaR 95 | % | 55 | 0 | 15 | Average of the worst 5% of daily drawdowns, rounding the number of days up. Several days can belong to one decline. |
| Longest underwater period | days | 730 | 0 | 15 | Longest uninterrupted count of daily closes below peak, including an open spell. Validation uses elapsed time instead. |
| Time deeper than 20% | % | 50 | 0 | 10 | Percentage of all days strictly more than 20% below peak. |
| Worst daily loss | % | 25 | 0 | 10 | Largest negative change relative to the preceding wallet, expressed as a positive loss. Zero if no daily decline occurred. |

The remaining context rows use the realized daily series. **Average drawdown** includes peak days at zero. **Maximum absolute loss** is the largest peak-to-wallet gap in stake currency. **Recovery factor** divides net profit by that gap and is undefined for a zero gap. **Median recovery** counts days in completed underwater spells only. Compare it with **Open drawdown**, the last day's percentage gap. **Longest losing streak** counts consecutive negative days and resets on flat days. Infrequent closes can conceal losses in open positions even when the score looks excellent.

### Evidence Confidence

| Indicator | Unit | Zero | Full | Points | How to read it |
|---|---|---:|---:|---:|---|
| Closed trades | trades | 0 | 300 | 35 | More observations increase credit even when trades share exposure. |
| Close-to-close span | days | 0 | 1095 | 25 | Inclusive days from first to last close. Interior inactivity counts. |
| Distinct close days | days | 0 | 180 | 25 | Counts each UTC close date once. Compare to trade count to detect clustering. |
| Qualifying half-years | periods | 0 | 8 | 15 | Count of half-years with at least ten closes, regardless of profit. |

**Days since final close** reveals an inactive tail. **BTC regime coverage** is the percentage of trades included in the BTC trend analysis. Missing BTC data leaves the related details unavailable and costs no points. **Out-of-sample** needs untouched dates. **Walk-forward** needs linked training and evaluation runs. **Lookahead bias** and **Recursive analysis** need dedicated [Strategy Analysis](10_STRATEGY_ANALYSIS.md) checks. **Selection bias** requires a record of all attempted alternatives. A single archive cannot establish these facts. Even 100 points can describe a well-documented losing strategy.

### Overall and missing results

| Dimension | Overall weight |
|---|---:|
| Performance | 30% |
| Robustness | 30% |
| Risk | 25% |
| Confidence | 15% |

- **Limited evidence** flags fewer than 30 trades, 180 calendar days, ten distinct close dates or 180 days from first to last close inclusive, unless the indicative method applies. These warnings do not veto a score.
- **Indicative** marks the thinner period estimate. **Experimental** marks standard samples. Neither guarantees reliability.
- **No trades** earns zero. The individual measurements have no observations.
- **Incomplete** or **Invalid evidence** indicates an unverifiable archive, inconsistent wallet, non-positive daily equity, unsupported size or confirmed lookahead bias. Do not rely on the stored fallback for such runs.

### Worked report

Use a synthetic 2024 wallet of 1,000 with 50 closes every five days starting January 1. Alternate +3 and −2 on entry notional 100 with a 10% initial stop. End at midnight on January 1, 2025. Supply CAGR 2.5%, Sharpe 0.5 and Sortino 0.8. Profit factor is 75 / 50 = 1.5, contributing 25 × (1.5 − 0.6) / (2 − 0.6) = 16.07 points to Performance. The 25 gain over 5,000 of entries gives 50 bps headroom. There are only 50 close dates over a 246-day span.

| Performance | Robustness | Risk | Confidence | Overall |
|---:|---:|---:|---:|---:|
| 45.15 | 99.00 | 97.19 | 22.14 | 62.38 |

The alternating outcomes repeat inside the simulation blocks. That explains why the simulation looks so strong with such limited evidence. Check the last close and sample size before drawing conclusions.

### Testing a scoring model

Freeze the model and candidate list before comparing ranks to later results. Group variants of the same strategy together. Keep an untouched set of families and dates for a final check. Record missing scores, failures, zero trades and rejected runs. Compare with simple baselines such as prior return and the stored score on the same eligible runs. Evaluate later net return and later drawdown separately. Repeat across assets, regimes and realistic cost assumptions. A small retrospective comparison can reveal errors or fragile rankings. Optimizing on it and reporting the same results would overstate the evidence.
