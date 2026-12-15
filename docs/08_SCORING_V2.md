# Scoring v2

Version 2.1 scores every stored backtest during import and upgrade. No new Freqtrade run is required. Earlier score records remain in history. A numeric score is a research comparison, never a probability or permission to trade.

## What the score does

The shipped defaults combine calibrated 0–100 component values using these weights. Check **Admin → Scoring Weights** for the active percentages.

| Component | Weight | Inputs within the component |
|---|---:|---|
| Risk-adjusted returns | 35% | Sharpe 40%, Sortino 35%, Calmar 25% |
| Profitability | 25% | log Profit Factor 40%, Expectancy R 30%, CAGR 30% |
| Consistency | 20% | SQN 45%, Win Rate 55% |
| Risk management | 15% | inverse Max Drawdown |
| Sample size | 5% | logarithmic Total Trades |

Seven indicators retain the frozen calibration endpoints. Trade count, Profit Factor and drawdown use continuous scales starting at zero. The active weights remain configurable. The revised model has not been validated as a predictor of live performance.

## Reading the ten weights

Open **Admin → Scoring Weights**. The weight of an individual metric is its share of the total score. For example, Sharpe accounts for 40% of the 35% risk-adjusted group, or 14 points at full credit. A normalized Sharpe score of 75 contributes 10.5 points at that default weight.

| Input | Default share | What increases its contribution |
|---|---:|---|
| Sharpe | 14% | More return relative to overall dispersion |
| Sortino | 12.25% | More return relative to dispersion among losses |
| Calmar | 8.75% | More engine-scaled return per unit of drawdown |
| Log Profit Factor | 10% | Higher gross gains relative to losses, with diminishing gains from the logarithm |
| Score Expectancy | 7.5% | Higher average payoff relative to the initial recorded stop risk |
| CAGR | 7.5% | Higher annualized growth |
| SQN | 9% | Higher mean trade outcome relative to variability and sample size |
| Win Rate | 11% | A larger share of winning trades |
| Maximum Drawdown | 15% | A smaller archived loss from the selected peak. This scale is inverted. |
| Total Trades | 5% | More observations. The logarithmic scale gives progressively less credit per additional trade. |

Use the [dashboard definitions](06_RESULTS_AND_INDICATORS.md#key-performance-indicators) to check units and limitations. Recalculate only after reviewing the full weighting profile. A change to one share affects the remaining allocation, and unavailable inputs receive no credit.

## Reproducing the stored score

Use the following raw endpoints with the default or custom weights. Other than trade count and Profit Factor, interpolate linearly. Apply the natural logarithm of **one plus** each raw value and endpoint for those two inputs. The Profit Factor upper endpoint is exp(0.96195175). The internal key is unchanged for weight compatibility. A 20% drawdown enters as 0.20. The archived v2.0 JSON retains the old anchors for historical reproduction.

| Input key | Zero | Full |
|---|---:|---:|
| sharpe | 0.10578984 | 3.41973079 |
| sortino | 0.25128705 | 8.38798347 |
| calmar | 1.11073386 | 99.61205223 |
| profit_factor_ln | 0 | 2.616798829657299 |
| expectancy_r | 0.00432692 | 0.20394985 |
| cagr | 0.03306965 | 0.78975718 |
| sqn | 0.9117 | 7.8665 |
| win_rate | 0.22913482 | 0.89583333 |
| max_drawdown | 1 | 0 |
| total_trades | 0 | 3227 |

Compute `(input − zero) / (full − zero)` on the indicated scale, clip to [0, 1] and multiply by the weight in points. For example, 75 trades earn `5 × ln(76) / ln(3228)` points with the default weights. A 65% drawdown earns 5.25 of 15 points. Multiply the Expectancy R contribution by the fraction of all trades with usable initial risk. Add before rounding. Grades use the unrounded total.

## Research gates

There are no automatic rejections in v2.1. Previously v2.0 assigned zero below 30 trades, below Profit Factor 1 or above 50% drawdown. It also required 30 valid R samples and 95% coverage. These conditions explain historical decisions only. A missing input contributes zero without increasing other weights. With zero trades the score is zero. When an archive is missing, available summary fields can still earn points. Inspect the score details for missing inputs.

## Grades

| Score | Grade | Intended action |
|---:|---|---|
| 90–100 | A+ | Highest research priority; still require validation |
| 80–89.99 | A | Advance to independent validation |
| 70–79.99 | B | Investigate sensitivity and regime stability |
| 60–69.99 | C | Mixed evidence; review weaknesses |
| 45–59.99 | D | Defer until weaknesses are resolved |
| 0–44.99 | F | Low score. Inspect weaknesses and evidence |

`F*` appears only in historical models. Grades do not authorize live trading.

The UI and exports always keep a valid zero distinct from missing evidence. For example, `F* 0.00/100` is a real rejected result and its deal-breaker remains visible. `N/A` means no usable score is stored and is accompanied by an unavailable reason. Zero must never be interpreted as missing, and `N/A` must never be interpreted as a pass.

## Score Expectancy in R

For each usable trade:

```text
realized R = profit_ratio / abs(initial_stop_loss_ratio)
Score Expectancy = mean(realized R)
```

Example: `0.08 R/trade` means the backtest gained an average of 0.08 times recorded initial risk per trade. A trade with 2% profit and a 5% initial stop contributes `+0.40R`. Stake scaling does not change this ratio.

This is different from the report's Freqtrade **Expectancy**, which is account-based. R quality depends on the recorded initial stop representing the strategy's true intended risk.

## Why values changed after upgrading

Historical v1 records used account expectancy against an R scale. Keep their version and configuration hash for reproduction and avoid pooling grades across versions. The underlying Freqtrade profit, trade, and engine metrics did not change. v2 replaced a legacy scoring interpretation that treated account expectancy as if it were R. Reports and League now show explicit score version/status, real R coverage, and research-only guidance. Historical score records are retained so a result's scoring provenance can be inspected.

## Recommended workflow

Use the score to prioritize reports, then inspect component weaknesses, raw metrics, concentration, robustness failures, strategy-analysis output, and any external validation you choose. The score does **not** prove future or live profitability.

## Stored score and Strategy League

The stored Score evaluates one backtest. The [Strategy League](14_RESEARCH_EVIDENCE_AND_RANKINGS.md) uses Overall first, then Confidence, then Score. All Results keeps every timeframe.

Deflated-Sharpe is an approximate diagnostic, not a promise; it uses trade count as a sample-size proxy because full independent return moments are unavailable. The former trial/holdout overfitting indicator is unavailable because formal experiment-stage administration is outside StratScorer's scope.

## Preview a scoring change

Use `get_scoring_weights` to obtain all indicator keys. Pass a complete percentage map totaling 100 to `simulate_scoring_weights` with a result ID. Compare the stored and simulated values and check the returned status. The preview uses the archived trades. It leaves the score history, active profile and League unchanged. Apply changes for all results through **Admin → Scoring Weights**.

## Public calibration sample

The public release keeps the ten scoring inputs, expectancy coverage and
sample count, eligibility, market mode and timeframe for each sampled run.
Random-looking group codes link observations from the same strategy within
this frozen sample. Record codes distinguish repeated observations. They
are unrelated to installation-specific database identifiers.

The public sample is pseudonymized. Someone with access to the original
measurements may still recognize individual runs. The sample omits original
labels, filenames, dates, balances, account-currency expectancy and trade
hashes. Each public input hash covers the exported record excluding the hash
itself. The dataset hash covers the complete document excluding dataset_hash.
Both use SHA-256 over sorted, compact JSON with ASCII escaping.

The sample supports distribution and score checks using the frozen expectancy
summaries. Reconstructing per-trade expectancy requires the underlying trades,
which are outside this dataset. Provenance hashes change when a different
calibration dataset is referenced, even if the numerical scoring rules match.
