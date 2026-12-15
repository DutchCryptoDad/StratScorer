# Strategy Analysis

The **Strategy Analysis** page runs Freqtrade's lookahead and recursive checks against a strategy file. These checks examine implementation validity; they do not prove profitability.

| Question | Command | Evidence to inspect |
|---|---|---|
| Did a decision depend on a future candle? | Lookahead Analysis | Biased entries or exits and the named indicator columns |
| Does starting with more history change a signal? | Recursive Analysis | Variation across startup lengths and its distance from decision thresholds |
| Does performance survive different trade sequences? | [Report → Robustness](07_CHARTS_AND_ROBUSTNESS.md#robustness) | Historical return paths and drawdowns |

## Before running

1. Use **Admin → Download Spot Data** and **Download Futures Data** as required.
2. Confirm `strategy_analysis_timeframe`, analysis timeranges, exchange and effective config paths, including [local overrides](04_CONFIGURATION.md).
3. Open **Strategy Analysis**, type at least two characters in **Search by strategy or filename**, and choose one of the matching results. Search is server-bounded and does not load the complete strategy directory into the browser. The displayed class, spot/futures type, timeframe, and source hash come from Freqtrade's resolver.

Strategies authoritatively resolved with `can_short = True` use the futures configuration; other strategies use spot. The server resolves the strategy again when an analysis starts and does not trust browser-supplied type information. The command uses the shared exchange data directory and streams output through Redis. For futures recursive analysis, keep both spot and futures data available when Freqtrade requires them.

## Lookahead analysis

Lookahead bias occurs when an indicator or decision uses information that would not have existed at the simulated decision time—for example, a future candle leaked through dataframe operations. This can create extraordinary but impossible backtest performance.

Run **Lookahead Analysis** and inspect Freqtrade's output for biased entries, exits, or columns. Any confirmed bias invalidates the affected backtest as research evidence. Fix the strategy logic, rerun the analysis, and then rerun its backtests; changing only the report cannot correct biased source data.

For example, a rule that uses the next candle’s high to enter on this candle has access to unavailable information. If only a few signals fired, record which branches were actually exercised. Too few trades or an untested exit cannot establish a clean result.

A clean result means the tool did not detect bias under the selected data, timerange, timeframe, and Freqtrade method. It is not a mathematical proof that no leakage exists.

## Recursive analysis

Recursive indicators can produce different values depending on how much history was loaded before a candle. Typical causes include insufficient startup candles, expanding calculations, or unstable recursive formulas. That can make a signal differ between backtest startup, later runs, and live operation.

Run **Recursive Analysis** and inspect the reported variance across startup-candle amounts. Material differences in indicators used by entry/exit logic mean startup requirements or calculations need review. Increase appropriate startup history or correct the indicator, then repeat the analysis and backtests.

For example, with an entry threshold of 50, startup histories yielding 49.9 and 50.1 can cause opposite decisions. Larger differences far from a threshold may leave that rule unchanged. Inspect the strategy's comparison, then repeat with sufficient warm-up data.

## Interpreting command completion

The UI polls and displays live command output. An exit code of zero means Freqtrade completed the command; the detailed rows still determine whether the strategy passed the analysis. A nonzero exit normally indicates missing data, invalid strategy/configuration, unsupported mode, or a Freqtrade error. Read the first concrete error in the output.

## Research gate

For a candidate strategy:

1. Require no material lookahead bias.
2. Require stable recursive indicator values at the intended startup history.
3. Rerun affected backtests after every strategy fix.
4. Continue with any external validation or paper testing you consider appropriate.

Keep the analysis output with the experiment record; StratScorer streams it for the session but does not turn it into a profitability guarantee.

## Archived and current code

The Strategy Analysis page runs checks on the active strategy file. MCP source comparison uses the archived files associated with result IDs. Verify provenance before attributing a new check to an earlier run. A quarantined MCP upload cannot be selected until reviewed and separately installed.
