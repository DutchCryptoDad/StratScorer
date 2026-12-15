# All Results · Performance Dashboard, Trades and Notes

[Browse](#browse) · [Compare](#compare-backtest-results) · [Performance Dashboard](#performance-dashboard) · [Trades](#trades) · [Notes](#notes) · [All report tabs](START_HERE.md#backtest-report-tabs)

## Browse

Open **All Results → Browse** to inspect individual runs, including repeated tests and different timeframes. **Overall** uses the same weighted combination of Performance, Robustness, Risk and Confidence as Strategy League, for each individual run. Click the number to inspect its breakdown. Sort by Overall to compare across pages. A run with no trades shows 0.00. Runs without a saved Overall show N/A and sort last in both directions. Search for a strategy, narrow the timeframe and sort a column before paging. A result ID identifies one stored run. The same strategy name can span different code revisions. The Browse table shows a subset of the fields listed below. Strategy League exposes additional ratios. Check the [saved evidence](14_RESEARCH_EVIDENCE_AND_RANKINGS.md) before treating two rows as repeats.

A favorite follows the strategy name and timeframe. **Favorites only** can therefore include multiple runs. **Browse & Manage** adds filters and cleanup controls. Read the [deletion preview procedure](05_USING_STRATSCORER.md#remove-stored-results) before removing anything.

| Column | Read it as |
|---|---|
| ID, Date, Strategy, TF | Saved run, execution date, class and actual candle interval. Date is when the test ran. Find the simulated dates inside the report. |
| Score and grade | [Scoring v2.1](08_SCORING_V2.md) combines ten inputs. F is a low grade. F* belongs to earlier scoring versions. Overall selects the League winner. |
| Trades, Win %, Profit %, PF, DD % | Closed sample size, winning share, wallet return, profit factor and archived drawdown. See the dashboard below. |
| Sharpe, Sortino, Calmar, CAGR | Return and risk statistics. Verify the period and losing sample before comparing. |
| Score Expectancy | Mean trade return divided by initial stop risk on eligible trades, expressed in R per trade. Check the [coverage requirement](08_SCORING_V2.md). |

## Compare backtest results

Select two to four distinct results in the browser and choose **Compare results**. Use **Clear selection** to start over. Review each column's ID and open its report to verify market, fees, wallet, stake, pair universe, timeframe, detail data and period. Change one condition at a time. **Export to Word** and **Export to Markdown** preserve a comparison for review. MCP accepts two to five IDs.

| Display | Interpretation |
|---|---|
| Metric rows | Each value describes that run's own test. Colors rank only the selected columns within the row. Even the best return can be negative. A dash means missing evidence. Descriptive or fully tied rows can be uncolored. |
| Realized equity | Indexed to 100 on the shared chart period. A value of 112 represents 12% growth from that base. Read the UTC chart dates above the table. |
| Realized drawdown | Percentage decline from a peak inside the shared period. An earlier peak outside it can explain a larger full-run drawdown. |
| Trade outcomes | Wins, draws and losses over each full test. A small loss segment can still account for most of the money lost. Check amounts in Trades. |

Additional comparison rows help explain apparent differences.

- **Backtest days** and **Trades per backtest day** include elapsed time. The active-day averages consider only days with closes.
- **Average trade return** gives each trade equal weight. **Median trade return** is the middle outcome. A high mean alongside a negative median suggests a few large winners.
- **Long trades / Short trades** split the sample by direction. **Average trade duration** combines winners and losers. Inspect each subset before comparing holding time.
- **Maximum drawdown (absolute)** is a currency loss. **Drawdown duration** uses the engine's recorded interval.
- **Stoploss** shows the configured stop ratio as a percentage. **Trailing stop** indicates whether the configured stop can follow favorable price changes. These settings cannot guarantee an execution price.
- **Scoring version** identifies the formula applied to the result. Compare grades computed with the same configuration.

Each chart row shares a scale. If there is no usable overlap, compare the full-period figures only with the date differences clearly stated.

## Performance Dashboard

Check the score breakdown above the tabs and in the individual Word and Markdown exports. **No losing trades observed** refers to closed trades. Open **Risk Score** to compare realized daily drawdown with sampled wallet drawdown. **Performance Score** shows the available weight and any missing inputs. See the [worked example and limitations](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#risk-score).

For the stored grade see [Scoring v2](08_SCORING_V2.md). For the separate experimental report tabs and Overall, follow the [score reference](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#score-reference).

First verify **Backtesting Period** and **Starting Balance**. The report reads the archived engine summary. Daily charts independently reconstruct realized gains and losses. Colors on the cards are visual guides. Scoring and robustness apply separate tests.

### Key Performance Indicators

| Card | Meaning | How to interpret it |
|---|---|---|
| Total Profit | Net gain as a percentage of starting wallet value. | A 100 USDT gain on 1,000 is 10%. Compare equal periods and inspect which months contributed. |
| Win Rate | Winning trades divided by all trades, including draws. | Nine gains of 1 and one loss of 12 give 90% wins and a net loss of 3. Check average loss size. |
| Max Drawdown | Archived peak-to-trough decline as a percentage of the selected peak. | The engine can select the largest currency loss. A different decline may be larger in percentage terms. [Compare drawdowns](07_CHARTS_AND_ROBUSTNESS.md#drawdown). |
| Profit Factor | Gross sum of profitable trades divided by the absolute sum of losing trades. | 1.25 means 1.25 gained per unit lost. With no losses Freqtrade can store 0 because the denominator vanishes. Check the loss count. |
| Total Trades | Number of closed trades. | Count independent opportunities as well. Many positions opened on the same signal can share one risk. |
| Sharpe Ratio | Engine return scaled by variability across trade outcomes. | A higher value can reflect smoother outcomes or tiny dispersion in a small sample. It counts upside and downside variation. |
| Sortino Ratio | Similar scaling using dispersion of losing outcomes. | Inspect the number and variety of losses. A handful of similar losses makes the ratio unstable. |
| Calmar Ratio | Engine return scaled by its selected account drawdown. | A small denominator can inflate the ratio. Replacing the numerator with CAGR changes the calculation. |
| Expectancy | Average net money per trade, equal to win frequency × mean win minus loss frequency × mean absolute loss. | Multiply by trade count to estimate net profit before display rounding. Position size affects this value. |
| Expectancy Ratio | In Freqtrade 2026.11, with losses, `(1 + mean win / mean absolute loss) × win fraction − 1`. | Dimensionless. A positive value suggests the win frequency and payoff cover losses under this convention. Draws affect the win fraction. Without losses the engine can return 100 as a fallback. The dashboard shows N/A ⓘ when the closed trades confirm this. |
| CAGR | Annual compound rate implied by start value, end value and elapsed time. | A short run extrapolates a small sample over a year. Check the actual total return alongside it. |
| SQN | System Quality Number. Square root of trade count times mean trade outcome divided by its sample standard deviation. | More trades or less dispersion can raise it. Correlated positions weaken the evidence. |

**N/A ⓘ** — Hover over the icon, focus it with Tab or tap it to see why a ratio is unavailable. Press Escape to dismiss it. For example, with seven winning trades and no losses, Profit Factor has no loss denominator. Sortino has no losing sample and Calmar has no closed-trade drawdown. A strategy can still lose money while positions are open. A genuine zero Profit Factor on losing trades remains visible. If the trade record is incomplete, check the raw values against the original archive. These display rules leave stored scores and raw engine data unchanged.

**Engine conventions.** For the trade-based ratios in Freqtrade 2026.11, let `r` be net profit divided by starting balance and `d` the tested days, at least one. Sharpe divides `r / d` by the population standard deviation of individual absolute trade profits scaled by starting balance. Sortino uses the losing subset for that deviation. Calmar divides `100 × r / d` by the engine drawdown fraction. Each uses a square-root-of-365 multiplier. A zero or undefined denominator can produce `-100`. Check the archive and engine version before treating an extreme number as a measured result.

**Units.** The API fields `winrate`, `cagr` and `max_drawdown_account` are fractions. A value of 0.125 means 12.5%. Money uses the archived stake currency or the label “stake currency” when the unit is missing. A zero wallet balance is a valid observation. **Max Trade Duration** in Word uses all trades with a valid duration, including losses and break-even trades.

For REST trade history and pair statistics, prefer `profit_ratio` and `avg_profit_ratio` for fractions or `profit_percent` and `avg_profit_percent` for percentage points. Legacy `profit_pct` and `avg_profit_pct` on those two REST routes remain fractions. MCP `get_trade_stats.avg_profit_pct` is in percentage points. For example, 0.025 as a ratio equals 2.5 percent. See [MCP units](19_MCP_SERVER.md#trade-units).

### General Metrics

| Field | What to check |
|---|---|
| Backtesting Period | Actual engine boundaries after data availability and warm-up. A midnight end may exclude that day. |
| Max Open Trades | Configured concurrent position limit. A low limit may prevent overlapping signals from entering. |
| Total Trades and Trades per active close day | Closed count and count divided by days with a close. Ten closes on two days average five even in a month of inactivity. |
| Starting Balance, Final Balance and Absolute Profit | Opening capital, closing capital and gain in stake currency. Reconcile the difference against closed-trade amounts. |
| Total Trade Volume | Turnover reported by the engine. Large turnover relative to capital makes small extra execution costs worth testing. |

### Trade Statistics

| Field | How to read it |
|---|---|
| Wins / Draws / Losses | Positive, flat and negative outcomes. Their sum should match Total Trades. |
| Avg Duration Winners and Avg Duration Losers | Typical time in profitable and losing positions. Slow losses can tie up slots despite frequent quick wins. |
| Avg Stake Amount | Mean committed stake per position. Check leverage and position adjustments before inferring exposure. |
| Max Consecutive Wins and Max Consecutive Losses | Longest sequences in the trade history. Compare loss size as well as length. Monte Carlo counts losing daily observations separately. |
| Profit per active close day | Net money divided by days with at least one close. Inactive days are excluded, so multiplying by calendar days overstates activity. |

### Best/Worst Analysis

- **Best Pair / Worst Pair** show the engine's extreme pair contributions. On a one-pair test both can be the same.
- **Best Trade / Worst Trade** compare position returns. The largest percentage winner may have a small stake.
- **Best Day / Worst Day** use the archived daily sums of trade return ratios. A sum of 0.15 displays as 15%. **Realized portfolio** divides daily net profit by the opening wallet balance on each observed day. A 15 gain on a 1,000 wallet is 1.5%. These extrema can occur on different dates. They exclude unrealized changes in open positions.
- **Days Win / Draw / Lose** group realized daily amounts by sign. Flat days can include days without closes inside the engine's daily series.
- **Max Drawdown Duration** counts whole days between the archived drawdown start and end. Recovery to the old peak may take much longer.

### Entry/Exit Reasons

**Entry Tags** identify the strategy rule recorded at entry. **Exit Reasons** explain why a position closed, such as a stop, signal, profit target or forced end-of-test exit. Compare count and average outcome. A rare tag with a high mean may represent one trade. A forced exit can move profit into the final day. Missing labels can appear as Default or unknown.

## Trades

Select **Trades** inside the tab to inspect positions. Click a sortable column heading to change the order. The displayed row number depends on the view. Use result ID, pair and timestamps when recording a finding.

| Column | Interpretation |
|---|---|
| Pair and Direction | Instrument and long or short exposure. A fall in price can benefit a short. |
| Open Date and Close Date | Entry and realization times. Look for simultaneous positions and check which date contributed to equity. |
| Open Rate and Close Rate | Execution prices. Fees, leverage and position adjustments can make the net trade return differ from simple price change. |
| Profit % and Profit Abs | Return on the position and net amount in stake currency. Sum absolute amounts when reconciling wallet growth. |
| Duration | Elapsed holding time. Compare this with the candle interval and available slots. |

**Pair Performance** aggregates count, win rate, total profit and average duration by pair. **Avg Profit** divides total absolute profit by trade count in stake currency. **Avg Profit %** gives equal weight to each trade. Check it using the mean of `profit_ratio × 100` or MCP `get_trade_stats.avg_profit_pct`. The chart of the same name shows total money per pair.

## Notes

Open **Notes → Edit note** to record assumptions in Markdown. Save the note, then reopen the tab to verify it. Use the result ID, changed setting, comparison ID, unexpected dates and next test. Notes belong to the result. Shared MCP read tools omit them. Anyone with full web access can access the report, so keep secrets out of notes.

Report actions include **Export to Word**, **Download Strategy File**, **Download Backtest JSON** and **Send to Discord** where available. Review source, data and recipients before sharing. A Discord send posts to the configured channel.

## Worked example

A reference SampleStrategy run on BTC/USDT spot from January through March 2024 starts with 1,000 USDT. The 5m run closes 43 trades, 39 profitable. Its 7.57469405 USDT net gain gives about 0.76% wallet growth, 90.70% winners and 0.1762 USDT per trade. Those three figures have different denominators.

The 1h example earns 9.98859986 USDT on just ten trades. All ten win, so the archived Profit Factor can be zero. The unavailable factor earns no points and limited evidence is flagged. The run can still receive a score.
