# Report · Regimes, Cycles, Stress and BTC Comparison

[Period charts](#period-charts) · [Stress diagnostics](#stress-diagnostics) · [BTC Comparison](#btc-comparison) · [Calculation details](#reading-the-numbers) · [All report tabs](START_HERE.md#backtest-report-tabs)

**Missing benchmark?** Open **Admin → Settings → Freqtrade Maintenance → Download / Update BTC Benchmark**. Check the installed-through date in Admin. This is separate from the candle download for backtesting. The [daily BTC/USDT series](01_INSTALLATION.md#install-the-optional-btc-benchmark) starts on 17 August 2017. Repeat the download to extend it through the latest published closed UTC day. Saved results can use it without a new backtest.

Calendar-year strategy data can still appear without BTC. The comparison and regime diagnostics require the daily file. A missing file can also explain `data_unavailable` from `get_btc_benchmark`, `get_market_regime_analysis` and `analyze_robustness`. These views use local data and do not call an AI provider.

## Regimes, Cycles & Stress

### Period charts

Under **Performance by period**, read the requested dates, actual measured dates and coverage before comparing the lines. A rising line means growth relative to its starting reference. A value of +25% means a starting value of 100 rose to 125. Check the return table for exact measurement boundaries. A short overlap can tell a different story from a full year.

| Chart group | Window | Interpretation |
|---|---|---|
| Calendar years | January through December where the archive overlaps | Check how many different years contributed. A January to March result is a partial year. |
| Bitcoin bull markets | BTC low to a later high in a cycle | Compare upside participation. The endpoints were selected with hindsight. |
| Bitcoin bear markets | Largest percentage decline from an earlier BTC high to a subsequent low within a cycle | Check loss containment and how many trades occurred. A flat strategy line can reflect inactivity. |
| Bitcoin halving cycles | Confirmed UTC halving date through the day before the next halving, where available | Inspect the entire sequence of market conditions. A current cycle can be incomplete. |

Choose **Traded pairs → Apply pairs** when overlays are available. The added price lines give context. They are separate from the strategy's realized equity. Adding an asset can shorten the common sample. Compare the dates again before attributing a changed return to strategy behavior. **Export to Markdown** saves the period analysis. Use **Skip to regime and stress diagnostics** to reach the next section.

Charts reset to the first aligned daily close. Tables can link consecutive calendar years or cycles using the prior closing balance. A difference at the first day of a year can therefore be legitimate. See [Reading the numbers](#reading-the-numbers) for the calculation. Bull, bear, cycle and year windows overlap. Never add those groups together.

### Stress diagnostics

Read the two coverage summaries separately. **BTC entry trades** counts positions with eligible entry context. **BTC entry group profit** sums their realized money. **Cost stress** can include more trades because priced closes can remain usable without BTC entry context. Check included and excluded counts, reasons and dates. A completed calculation can have partial coverage.

#### Performance by BTC Regime

Profit bars use stake currency and the line counts trades on a separate axis. Large profit paired with a large count may simply reflect more opportunities. In **Regime Performance**, compare trade count, winning share, total profit, mean money per trade (Expectancy) and the ratio of gross gains to gross losses (Profit factor). A single winner can dominate a small group.

- **BTC trend** is bullish when the daily close exceeds its 90-period exponential moving average and the trailing 30-day return exceeds +3%. Bearish requires a close below the average and a return below −3%. Other eligible observations are ranging.
- **BTC volatility** compares annualized trailing 30-day return variability with expanding quartiles. Below the 25th percentile is low, above the 75th is high and the middle is normal. Insufficient history can show as `no_data`.

A trade can appear in both a trend group and a volatility group. Do not sum those dimensions. The label uses the BTC close on the UTC opening date. For an intraday entry that close can occur later than the trade. Treat labels as retrospective context.

#### Trading Activity in BTC Regimes

Read each window's class beside trade count, expectancy in money and the dominant BTC trend. **Busy profitable windows**, **Busy unprofitable windows** and **Quiet windows** count periods. Compare them with [Trading Activity](15_TRADING_ACTIVITY.md) using the same sample and window settings. A dominant trend need not describe every day in a window.

#### Incremental Cost Stress

Move right from 0 to 5, 10, 20 and 50 extra round-trip basis points. The return line shows remaining performance and the drawdown line shows realized downside. Recorded fees remain included. Ten basis points equal 0.1%, or 1 USDT per 1,000 USDT of entry notional. Stake is the fallback where entry notional is absent.

**Break-even extra cost** divides the cost sample's net profit by total eligible notional and multiplies by 10,000. A value of 8 bps means an additional 10 bps would erase that sample's gain. A non-positive value indicates no positive cost cushion. The exercise holds executions fixed. It cannot model missed fills, different entries or altered stops.

#### Profit Dependency Stress

Each row removes a group independently. Read **Removed trades**, remaining money and the percentage of original net profit retained together.

| Scenario | Question |
|---|---|
| Remove largest winner or five largest winners | Would missing exceptional trades reverse the sign? |
| Remove strongest pair | Is performance concentrated in one instrument? For a one-pair run this can remove every trade. |
| Remove strongest BTC trend regime | Is the result dependent on one type of market at entry? |
| Remove strongest month | Did one month of trade closures generate most of the gain? |

If 100 falls to 20, the test retains 20%. If 100 falls to −10, the remaining trades lose money. With a zero or negative original total, use the absolute remaining amount. These scenarios do not reallocate freed capital.

## BTC Comparison

Read the overlap dates, number of shared UTC days, dataset date and warnings first. The strategy books money on close days and carries the balance on days without closes. BTC uses daily closing prices. A full backtest return and a truncated benchmark return are not directly comparable.

### Normalized Growth: Strategy vs BTC vs Cash

All series start at 100 on common dates. Strategy at 130 and BTC at 150 mean gains of 30% and 50%. Cash stays at 100 as a flat reference. The strategy trails by 20 percentage points even though it made money. Different timing of realized strategy gains and daily BTC repricing can cause large jumps.

### Drawdown Comparison

Each line measures the percentage below its own running high within the shared period. Zero indicates a high or full recovery. More negative values indicate a deeper decline. Compare duration as well as depth. Open strategy losses can remain invisible until positions close.

### Relative Wealth and 90-Day Excess Return

The left axis divides normalized strategy wealth by normalized BTC wealth. A ratio above 1 means the strategy leads since the shared start. In the 130 versus 150 example the ratio is about 0.87. A rising line below 1 means it is catching up.

The right axis sums daily strategy-minus-BTC return differences over up to 90 observations, beginning after 30 usable differences. This is an arithmetic rolling measure. A positive recent reading can coexist with a cumulative deficit. Missing dates can extend the calendar span.

### Comparison Metrics

| Indicator | Interpretation |
|---|---|
| Strategy return / BTC return / Total return | End value divided by first value minus one on the same dates. |
| Excess return | Strategy total return minus BTC total return, in percentage points. |
| CAGR | Compound growth annualized using 365.25 days. Treat short overlaps cautiously. |
| Maximum drawdown | Deepest drop relative to a preceding high on each shared daily curve. |
| Annualized volatility | Sample standard deviation of daily returns, scaled by the square root of 365.25. A large gain booked on one day can inflate this value. |
| Return / drawdown | Total return divided by maximum drawdown magnitude. Zero drawdown leaves this ratio undefined. It uses a different numerator from many Calmar formulas. |
| Longest underwater (days) | Longest period below a high. Compare recovery time even when drawdown depths are similar. |
| Daily correlation | Linear co-movement, from −1 to +1 when defined. Near zero can reflect different booking dates even with the same market exposure. |
| Daily beta | Covariance of strategy and BTC returns divided by BTC variance. A value of 0.5 describes a fitted half-sized response to BTC variation. It cannot establish a hedge. |
| Monthly outperformance | Share of reported monthly comparisons where strategy return strictly exceeds BTC return. Check the size of losses in the other months. |
| Upside and downside capture, where returned | Mean strategy return divided by mean BTC return on positive or negative BTC days separately, times 100. Downside capture of 50% means half the average BTC decline on negative days. |

### Monthly Returns

Each row compares consecutive available month-end levels. Excess is the difference in percentage points. The first observed month supplies the baseline, so it can be absent here even when **Charts Overview → Monthly Performance** shows it. The last month may be partial. Check the actual overlap.

For newer data configure a verified `btc_benchmark_file` and restart the web service. Keep unique UTC daily dates, positive closes and the columns `date`, `open`, `high`, `low`, `close` and `volume`. After a confirmed halving add its UTC date to `btc_additional_halving_dates` in local settings and refresh the benchmark.

## Comparing two strategies through MCP

`get_btc_benchmark` compares a run to the local BTC data. `analyze_correlation` compares two archived strategies on their shared UTC days. It uses realized returns and carries balances through days with no closes inside each archive. It requires three or more shared days and variation in both series. Check the overlap dates and partial-coverage flag before interpreting a coefficient.

## Reading the numbers

The default table and MCP compare only the strategy and BTC. Select extra
assets explicitly in the report. An overlay restricts every return to dates
shared by all selected assets and can shorten the measurement period.
Year and halving tables compound independently. Each chain starts at its first
shared UTC close. Later rows divide the last shared balance by the preceding
shared close, even across a missing December 31. This includes January 1 gains
and losses once. A nonpositive base yields an undefined return. Charts and
standalone bull and bear windows reset on their first shared close. Compare
unrounded table values over identical dates and selected assets. Missing BTC
closes are omitted. Changes spanning a gap represent multiple days, so inspect
`missing_days` before using daily statistics. Midnight ends are exclusive
unless the archive records P&L on that date.

The v2 BTC response identifies the exact file by SHA-256, last date and lag
since the last completed UTC day. A stale snapshot can cover an entire older
backtest. See the [update and rollback procedure](01_INSTALLATION.md#install-the-optional-btc-benchmark).

In v2 regime diagnostics, `status=complete` describes execution. Inspect
`coverage.partial` and `cost_coverage.partial` separately. Trade percentages
use all archived trades as denominator. Time coverage measures available BTC
days for entry analysis and the requested archive calendar for cost analysis.
An entry with BTC data remains included if it closes after BTC coverage ends.
Warm-up observations are grouped as `no_data`. Dependency stress uses the entry
group. Cost scenarios and break-even use every priced close with known P&L,
including trades without BTC context. Compare their zero-cost row with
`cost_profit_abs`. Each rejected record has one reason per analysis. For
empty inputs trade coverage is undefined. MCP exposes both selections in
`analyze_robustness` and entry coverage in `get_market_regime_analysis`.

The Charts tab and `get_equity_curve` provide full-run `drawdown_metrics`.
Start at the initial wallet balance. Apply absolute trade profits by UTC close
time in stable archive order for ties. Keep the earliest equal peak or maximum.
`trade_absolute` selects the largest loss in stake currency and gives its
percentage of that peak. `trade_relative` maximizes the percentage instead.
`daily_relative` uses realized UTC day-end balances and can miss intraday
declines. Each reports peak, trough, times, amount and percent. Mark-to-market
risk is unavailable. The BTC comparison uses only the overlapping daily path.

Stored Freqtrade `max_drawdown_account` and Calmar stay unchanged. Scoring
uses that archived drawdown for its gate and weighted input. Substitution
could change rejection, scores and League order and would require explicit
model versioning. Validation retains its existing daily series and thresholds.

## Inspecting a result over MCP

- `get_result` returns `metadata` from the saved result and sanitized settings.
  Market, stake and currency prefer the result. The fee ratio and count of
  explicit allowed pairs come from the saved configuration. Dynamic selection
  may produce a different universe. A missing list has unknown size. The
  trade archive supplies distinct traded pairs, with the first 50 shown.
  A partial list or unknown selection cannot establish the backtest universe.
- `score_evidence` reproduces v2 only when profile hash, input hash, status,
  grade and score match the saved record. Legacy or missing evidence is
  unavailable. Rejection gates bypass indicator aggregation and assign zero.
  Missing evidence gives no numerical contribution. `simulate_scoring_weights`
  uses a temporary v2 profile with the specified indicator percentages.
- `get_validation` and `analyze_robustness` use the same component decisions.
  Each entry in `checks` is named for the failure it tests. Its operator and
  threshold describe the **passing** condition. Look at `flags` for unmet
  conditions. A null decision is unavailable. The bootstrap seed and block
  length describe the calculation. Individual simulated paths stay local.
- `get_trade_history` orders by opening time and then `trade_id`. Identify a
  fill by result ID and trade ID within a database. New connections, restarts,
  pagination changes and exact database restores retain keys. Reimport or
  repair can replace rows. Keys from different databases need not agree.
- `get_btc_benchmark` stays compact unless `page` is supplied. Request pages
  starting at 1 with a limit of 1–50. Verify `daily.dataset_sha256` on every
  page. Restart if it changes. Both normalized series start at 100. Their
  initial zero change is a base marker. The next change compares with the
  previous shared close, even across a page or year boundary. Group by UTC
  end date and multiply the change factors to reproduce linked returns.
  `gap_days` counts skipped days, and `filled=false` means the BTC close was
  observed. No raw candles are shipped. See market data terms in `THIRD_PARTY.md`
  before sharing any derived series.
- Equity observations follow the archived daily P&L or recorded closes. The
  first point represents the opening wallet. Correlation carries the last
  realized balance across missing days within shared coverage. A low
  correlation can occur between trades with identical exposure and different
  exit dates. Mark-to-market analysis would require synchronized wallet
  valuations or complete positions, prices, costs and funding. Neither tool
  substitutes synthetic valuations for missing observations.

## Financial reference calculations

The following conventions were checked using synthetic trades and the
Freqtrade 2026.11 trade-summary functions. Other engine versions or wallet
metrics may use different conventions. Preserve the archive when comparing.
Let P be a trade's net profit in stake currency, B the initial wallet, N the
number of trades, D the number of elapsed whole days (at least one), and
R the sum of P divided by B. Include recorded fees once.

| Measure and source | Inputs and convention | Reference check |
|---|---|---|
| Engine total and CAGR | R as a fraction and (final/B)^(365/D) − 1 | Leap-year run with 366 elapsed days |
| Engine profit factor | Positive P sum divided by absolute loss sum | Engine reports zero with no losses. Regime diagnostics report unknown |
| Engine expectancy | Arithmetic mean of P, in stake currency | One-unit fee per trade decreases expectancy by one |
| Engine Sharpe and Sortino | R/D × √365 divided by population deviation of P/B across all trades or losing trades respectively | No variation gives the engine sentinel −100 |
| Engine Calmar | 100 × R/D × √365 divided by drawdown fraction at greatest absolute loss | Different from CAGR divided by the largest relative loss |
| Engine SQN | √N times mean P divided by sample deviation of P | Four decimal places, sentinel −100 for zero deviation |
| Benchmark CAGR and volatility | Elapsed calendar days with 365.25 day basis and sample deviation of successive shared returns × √365.25 | Base marker omitted from volatility, Pearson and beta |
| Realized correlation | Pearson over paired UTC changes, independent of open-position exposure | Two staggered settlements over 20 days give −1/19 |
| v2 contribution | Normalize against anchors, invert drawdown, take natural logs for profit factor and sample-size scale, clamp to 0–1, multiply by weight in percent | Sum before rounding to two decimals. Expectancy R averages profit ratio divided by absolute initial stop ratio |

`tests/test_financial_references.py` compares engine fixture values with
independent scalar arithmetic within 1e-10 absolute after engine rounding.
The synthetic anti-correlated close returns give Pearson and beta of −1.
Adding a fictitious initial zero would give +0.5. This correction affects
BTC comparison statistics only. Flat strategy correlation is undefined.
`tests/test_mcp_finance.py` checks the linked percentages to 1e-9 percentage
point, correlation to 1e-12 and per-indicator contributions to 1e-10 point.
