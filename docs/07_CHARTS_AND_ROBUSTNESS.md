# Report · Charts Overview and Robustness

[Charts Overview](#charts-overview) · [Robustness](#robustness) · [Dashboard metrics](06_RESULTS_AND_INDICATORS.md#performance-dashboard) · [All report tabs](START_HERE.md#backtest-report-tabs)

## Charts Overview

Start with the methodology message above the charts. Confirm the currency, period and available trade history. Hover over a point for its value. When a zoom control is present, use the same date range on related charts. An empty plot can indicate missing archive data. Check the warnings before treating an empty interval as inactivity.

### Equity Curve

Read time from left to right and wallet value vertically. Start with the initial balance and add realized profits and losses in stake currency on the UTC close day. A late step can represent weeks of earlier exposure. A flat section can mean positions stayed open. In **Trades**, sort by close date to find which positions caused a step.

For a 1,000 USDT wallet, two positions closing at +20 and −5 leave 1,015. Their combined wallet return is 1.5%. Summing the two position percentages would ignore position size.

### Drawdown

The chart measures decline from the highest realized balance seen so far. A return to that peak ends the episode. Read depth for severity and horizontal length for persistence. The three highlighted troughs rank separate episodes. The average is the mean of episode depths, including an unfinished decline. It does not average every day below the peak.

| Measure | What it selects | When it matters |
|---|---|---|
| Largest absolute decline | Largest currency drop between a peak and later trough, with its percentage at that peak | Size of the loss in money and the percentage associated with that particular loss |
| Largest relative decline | Biggest percentage loss from any preceding trade-level peak | Risk relative to the wallet at the time |
| Daily relative decline | Largest percentage decline using realized UTC day-end balances | Intraday losses that recovered before day-end may disappear |
| Underwater duration | Time spent below a prior high, including time after the trough | How long capital waited for recovery |

Example with successive balances of 100, 70, 300 and 240. The first loss is 30 units or 30%. The second is 60 units or 20%. The largest money loss therefore carries a 20% drawdown although the worst percentage was 30%. A change of measurement can change the ranking of two results.

None of these realized series measures unrealized losses inside open positions. The [Risk Score](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#risk-score) separately compares their maximum daily decline with the archived sampled wallet decline when available. That comparison leaves the chart and Monte Carlo validation unchanged. [BTC Comparison](18_REGIME_STRESS_AND_BTC_COMPARISON.md#btc-comparison) also restricts its curves to shared dates.

### Monthly Performance

Each bar is net realized money during a month divided by the balance entering that month. Positive and negative bars show profitable and losing months. Check for dependence on a single month and for short first or last months. Compound consecutive periods by multiplying their growth factors. A gain of 10% followed by a loss of 10% leaves 99% of starting capital.

### Trade Distribution

The horizontal axis groups position returns in two-percentage-point buckets. Each bar counts trades. A −1% trade falls in the bucket starting at −2%. A tall cluster near zero can hide a long loss tail. Find the extreme trades and check absolute amounts before deciding which tail drove the wallet.

### Trade Duration Distribution

Bars count positions in holding-time intervals measured in minutes. The cumulative line uses the percentage axis. At 80%, four out of five positions have closed by that interval's upper edge. Check the tooltip for the number of observations, win rate and mean profit. A thin tail of long losing positions can occupy most available slots. Compare mean and median when interpreting skew.

### Entry Signals Distribution

Slice size represents the number of trades with each entry tag. A dominant slice means the strategy relied on that signal frequently. Compare its share with **Total Profit by Entry Signal**. An untagged group gives limited insight into the underlying rule.

### Exit Reasons Distribution

Slices count the reasons positions closed. A large stop-loss slice indicates frequent stops. A small slice can still cause large losses. Inspect forced exits near the final date and the money associated with each reason.

### Entry/Exit Signal Flow

Follow a band in the Sankey diagram from an entry tag to an exit reason. Width counts trades. A wide path to a stop is a reason to inspect those trades. It tells you nothing about the amount lost until you compare the profit bars.

### Total Profit by Entry Signal

Each bar sums absolute profit across one entry tag. Compare positive and negative contributions and divide by count to estimate the typical contribution per occurrence. A tag earning 60 from 300 trades earns less per trade than one earning 30 from ten.

### Total Profit by Exit Reason

Each bar sums absolute profit for one closing reason. A negative stop bar can coexist with a profitable system. Removing the stop would change the trades themselves. Entry and exit bars describe the same trades from two perspectives, so adding their totals double-counts the result.

### Pair Performance

Bars rank pairs by total realized money. Hover for trade count. A large first bar can reflect higher activity, larger positions or a few exceptional wins. Cross-check [Trades → Pair Performance](06_RESULTS_AND_INDICATORS.md#trades) and the strongest-pair removal scenario under [Regimes, Cycles & Stress](18_REGIME_STRESS_AND_BTC_COMPARISON.md#stress-diagnostics).

## Robustness

Start with the [continuous Robustness score](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#robustness-score). Below it, inspect each validation decision separately. The three pass flags have no direct weight in Overall. An [indicative preview](14_RESEARCH_EVIDENCE_AND_RANKINGS.md#indicative-estimate-for-infrequent-trading) can use three closes per period. The tests below retain their original limits. A thin sample can make the two sets of calculations disagree, especially when the archived daily series omits inactive days.

The validation stack uses realized daily portfolio returns. Start with **Overall Pass/Fail** and read the component flags. A complete run passes only when all three tests pass. **Unavailable** means a component lacks usable evidence. A remaining chart can still be descriptive. The checks below describe the shipped defaults for `portfolio-daily-returns.v2`.

Expand **decision criteria** under a test to see each measured value, comparison and limit. Failed tests expand automatically. All checks use unrounded inputs. A failure in any complete component prevents an overall pass. Insufficient data leaves the overall verdict unavailable. The observed drawdown in the Monte Carlo test is based on realized daily equity and can differ from the engine drawdown in the dashboard.

### Time-Slicing: Profit & Drawdown

Calendar half-years appear on the horizontal axis. Bars show net profit in money and the line shows drawdown in percent on the second axis. Check for large declines inside profitable slices. Thin slices with fewer than ten trades are excluded from the decision and plot. The first and last slices can contain only part of a half-year.

| Card | Reading the default test |
|---|---|
| Profitable slices | At least 60% of valid slices must earn more than zero. |
| Max profit share | The largest positive slice may contribute at most 60% of the sum of positive slice profits. A single profitable slice accounts for 100% and fails this check. |
| Median slice DD | Middle drawdown of the valid slices. The outlier check fails when the worst exceeds 40% and reaches at least three times the median. |

### Monte Carlo: Daily Portfolio Equity Percentiles

The engine samples blocks of five to ten successive returns with replacement until each simulated history has the observed length. It needs at least ten usable returns. **Blocks / Paths** gives the block length and simulation count, normally 1,000 paths with seed 1337. Blocks retain some short-term clustering.

The horizontal axis counts daily observations. The vertical axis is a multiplier, so 0.8 means 80% of initial equity. At each step the curves show the 5th, 50th and 95th percentiles across paths. A widening spread suggests more sensitivity to the sampled history. A percentile curve can switch between different paths at different steps.

### Monte Carlo: Drawdown Distribution

Bars count paths by their worst peak-to-trough drop. The cumulative line shows the share at or below a depth. Compare the historical marker with the right tail. A p95 of 25% means roughly 5% of simulated paths fell more than 25%. It says nothing about shocks absent from the source history.

### Monte Carlo: Losing Streak Distribution

Each path contributes its longest sequence of losing daily observations. Bars give frequency, the line gives cumulative percentage and the p95 marker locates a long simulated streak. Several losing trades can close on the same day. Compare this with the dashboard's trade-level streak only after accounting for the difference in units.

### Monte Carlo: Summary Comparison

Read historical drawdown, DD p95 and DD p99 on the percentage axis. The losing-streak bar uses the observations axis. Use the numbers to check the limits, since equal bar heights can have different units.

| Check | Default maximum |
|---|---|
| DD p95 | Twice the observed realized drawdown, capped at 60% |
| DD p99 | 2.5 times the observed realized drawdown |
| Losing streak p95 | 12 consecutive losing daily observations |

For example, observed drawdown of 12% implies limits of 24% and 30% for p95 and p99. A p95 of 26% fails even if the historical curve looked smooth.

### Rolling Returns (6M)

Each point measures a window starting one month after the previous start. The target length is six months. Near the end of the archive the calculation can use fewer months. Windows with fewer than ten trades are thin and skipped. At least 60% of valid windows must be profitable. **Max non-positive windows** counts consecutive non-positive windows, including flat ones. Four in succession fail the default test. The sequence considers eligible windows only. Skipped windows do not break a streak.

### Rolling Drawdowns (6M)

Each point gives the worst percentage drawdown within the corresponding window. Inspect dates with large drawdown alongside rolling returns. Positive returns can hide a difficult recovery. A single event can affect several overlapping windows, so the count overstates independent evidence.

**Longest underwater** measures the longest episode below a high, converting 30 days to a month. **Time underwater** is the fraction of total observed time spent below a peak. The full-series limits are 18 months and 75%. An episode starts at the first daily close below the prior high. Recovery to the same high is enough to end it. An open episode ends at the last available observation for this calculation. A loss on the very last observation therefore adds no elapsed time. The denominator spans the first to last recorded daily observation. A long pause with no new high after a loss can account for a large fraction of elapsed time, even in a profitable run.

## Following up

Use the dates and flags to pick a specific follow-up. For concentration, remove major winners in the stress tab. For long drawdowns, inspect losing trades and market regimes. For high simulated risk, check how many independent events the original run contains. Recheck conclusions on unseen dates. A historical pass cannot establish future profitability.

MCP `get_validation` returns the component decisions. `analyze_robustness` also needs the separate BTC data for stress diagnostics. A missing benchmark can block this combined tool even when the report's Robustness tab works.
