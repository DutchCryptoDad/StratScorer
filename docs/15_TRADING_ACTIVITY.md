# Report · Trading Activity

Open a stored result and select **Trading Activity**. This analysis derives activity from the trade open times in that exact Freqtrade result; it does not recalculate the backtest or alter stored scores.

## Trade Activity and Expectancy Timeline

Start with **All pairs**, **Long and short**, **All trades** and non-overlapping windows. Choose a window length and **Apply filters**. Check **Filtered trades** before reading **Busy profitable**, **Busy unprofitable**, **Quiet periods** and **Normal periods**. Those four cards count windows. Changing the filters also changes the reference population.

| Element | How to read it |
|---|---|
| Bars | Number of positions opened in the window. A spike shows clustered entries. An open position can extend far beyond its entry window. |
| Expectancy % line | Arithmetic mean of the selected positions' final percentage outcomes. Read the second axis. A busy window below zero combines frequent entries with negative average return. |
| Detected Periods | Match start and end dates, class and count to the timeline. Check win rate, realized money and the sum of position percentages separately. Different stakes can reverse the sign of money versus mean percentage. |
| Add local OHLCV context | Adds price direction and volatility from local candles where available. Open, high, low, close and volume describe the market, while the trade columns describe the strategy. |

A position opened on 31 January and closed on 2 February contributes its eventual result to the January entry cohort. Its wallet change appears in February on the [Equity Curve](07_CHARTS_AND_ROBUSTNESS.md#equity-curve). Filtering to profitable entries necessarily removes losses. Return to All trades before evaluating performance.

## Classifications

- **Busy · profitable** — trade count reached the busy threshold and mean realized return per trade was positive.
- **Busy · unprofitable** — activity reached the busy threshold but mean realized return was zero or negative.
- **Quiet** — trade count was at or below the quiet threshold.
- **Normal** — activity was between the two thresholds.
- **No data** — valid backtest boundaries or required observations were unavailable. This differs from a genuine zero-trade quiet window.

The timeline uses bars for trade count and a line for expectancy. The table adds win rate, absolute profit, summed trade-return percentages, expectancy, and available market context. Rolling periods overlap, so never add their totals together.

## Robust thresholds

Thresholds are recalculated after applying the pair, direction, and outcome filters. The default rule combines the median trade count, median absolute deviation (MAD), and 25th/75th percentiles. MAD is scaled by `1.4826`; busy starts above the median and at the stricter upper threshold. When MAD is zero, common in sparse histories, the 10th/90th percentiles distinguish bursts from any non-zero window.

Interpretation requires at least eight windows and 20 filtered trades. Smaller selections remain visible as **descriptive only**. The recommended window automatically scales by strategy timeframe: seven days up to 15 minutes, 14 days above 15 minutes through one hour, 30 days through four hours, 60 days through 12 hours and 90 days for longer timeframes.

## Filters and market context

**Outcome** separates profitable, losing and break-even trades using realized absolute profit. Zero counts as a draw. Trades with missing amounts stay in All and are excluded from the win-rate denominator.

Use **Pair**, **Direction**, and **Outcome** to locate where activity and losses originated. The timeframe is fixed because one stored result represents one timeframe. Choose non-overlapping calendar windows for additive summaries or rolling windows for smoother change detection.

When enabled, market context reads existing local Freqtrade OHLCV Feather files—no internet request is made. Each period receives an equal-weight market return, realized candle volatility, and a bullish, bearish, or ranging label. Volatility is labeled low/normal/high relative to the other displayed periods. Missing candle files are reported without blocking trade analysis.

## Limits

Busy and quiet are relative historical descriptions, not future schedules. Do not disable a live bot merely because the same calendar dates were quiet before. Validate any market-condition activation rule outside this descriptive report before relying on it. Win rate alone is insufficient: a busy period with many small wins and a few large losses can still be unprofitable.
