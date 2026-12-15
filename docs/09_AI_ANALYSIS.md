# Report · AI Analysis

## Reading the review

1. Check the result ID, provider, model and evidence before requesting a review. Reopen an existing review first to avoid unnecessary requests.
2. Read **AI Strategy Review** next to [Performance Dashboard](06_RESULTS_AND_INDICATORS.md#performance-dashboard). Verify numerical claims in the report. An explanation for a drawdown is a hypothesis.
3. Check **Narrative Verification** for discrepancies. A supported figure does not verify a prediction. **Partial AI Response** can omit later sections.
4. Use **Ask Questions About This Strategy** to explore one claim at a time. Ask which trades support it, then inspect those dates in Trades.
5. Check **AI Transaction** for provider, request status, token usage and cost where reported. Missing cost information does not mean the request was free. Treat debug prompts, requests, responses and logs as private.

AI Analysis turns one deterministic evidence packet into a readable, blog-style strategy review. It is optional: it cannot run a backtest, change a score or chart, alter a validation gate, or establish future profitability. The Performance, Robustness, Trading Activity, and Trades tabs remain authoritative.

The evidence packet also includes compact deterministic summaries from **Regimes, Cycles & Stress** and **BTC Comparison** when the local BTC Feather data overlaps the result. The model receives strategy/BTC return and risk metrics, correlation and capture statistics, monthly excess-return extremes, BTC trend/volatility performance, incremental-cost scenarios, profit-dependency removals, and the activity/regime matrix. Daily chart series are deliberately excluded to control token usage. These facts remain descriptive and do not prove that BTC conditions caused the strategy outcome.

For `.env`, migration, and Admin test instructions, see [OpenRouter Setup and Testing](16_OPENROUTER_SETUP_AND_TESTING.md).

## What the review contains

StratScorer asks the model for one coherent Markdown narrative rather than a fragile JSON form. The prompt explicitly requires:

- an executive verdict and backtest limitations;
- strategy family, timeframe, market/direction scope, and uncertainty;
- indicators, parameters, entry/exit rules, ROI, stop-loss, trailing-stop, and risk controls;
- return, trades, win rate, profit factor, expectancy, risk-adjusted metrics, drawdown, score, and comparative context;
- time-slicing, Monte Carlo, rolling-return, and underwater robustness results;
- pair and long/short performance, including trade share, win rate, expectancy, and closed-profit/loss contribution;
- recorded Freqtrade entry tags, exit reasons, and entry-to-exit flows matching the Charts Sankey source data;
- largest winning and losing trades, profit/loss concentration, and pair concentration;
- the largest realized closed-trade drawdown episodes and their recorded pair, entry-tag, exit-reason, and trade contributors;
- stable, bursty, quiet, or dormant activity and busy profitable/unprofitable periods;
- observed OHLCV regimes when available;
- strengths, weaknesses, tradability, monitoring considerations, and prioritized next tests.

The model must say when evidence is missing and must not invent values or causal explanations. Entry tags come from Freqtrade's `enter_tag`/legacy `buy_tag`; StratScorer reports `unknown` when a strategy did not record one. An exit, pair, or activity period associated with a loss is a diagnostic finding, not proof that it caused the loss. Evidence IDs may appear naturally in the prose, but StratScorer no longer rejects an otherwise useful answer because it omitted a field or citation object.

## Deterministic trade investigation

StratScorer calculates the investigation data before contacting the model. The provider does not receive the complete raw trade list and does not calculate the displayed statistics. Each group includes a bounded selection covering frequently traded groups, strongest contributors, and worst contributors, so an infrequent large loss is not hidden by a simple top-by-count list.

Concentration uses gross profit and gross loss separately. For example, **top five winners' share of gross profit** answers how dependent the result is on a few winners without dividing by a small or negative net result. Pair HHI approaches `1` as activity, gross profit, or gross loss becomes concentrated in fewer pairs.

Drawdown attribution reconstructs realized closed-trade equity from `profit_abs` and the recorded starting balance. It can identify trades and categories present on the path from an equity peak to its trough. The archived drawdown alone cannot establish open-position risk.

## Narrative verification

After the provider returns one Markdown review, StratScorer checks it locally. This does not send a second prompt and does not use another model. The verifier compares recognizable metric claims with the evidence packet, checks stated robustness pass/fail conclusions, flags claims based on unavailable benchmarks, strategy rules, or OHLCV regimes, detects future-profit certainty, and reports omitted major topics.

The **Narrative Verification** panel appears directly below the review. A pass means the automated checks found no obvious conflict; it is not proof that every qualitative interpretation is correct. Verification notes are deliberately non-blocking: the original Markdown is preserved and stored unchanged. Resolve important notes by consulting the deterministic tabs or rerunning the review with a better model.

## Running and redoing an analysis

Open a stored report and select **AI Analysis**. StratScorer first checks SQLite for the one analysis stored against that exact result. When one exists, **Load Stored AI Analysis — Free** displays it without contacting a provider. The detection and load requests are database reads and consume no AI credits. An older analysis remains loadable when a prompt or evidence-method change has made it stale; the page explains what changed and leaves the deterministic report authoritative.

If no stored review exists, acknowledge external processing and click **Run AI Analysis**. Opening the tab alone makes no provider call. **AI Transaction** shows the system instruction, evidence request, route, and response; after completion it remains at the bottom of the page.

Before dispatch, the page shows the primary model, ordered fallbacks, maximum output tokens, hard timeout, daily request/token/cost ceilings, and today's usage. While the foreground request is active, **Cancel AI Analysis** signals Flask and closes the current provider stream. Cancellation stops retries and model fallback. The page distinguishes completed, failed, timed out, cancelled, and cancellation-not-confirmed outcomes. Closing or navigating away requests cancellation and never starts a replacement request.

Cancellation prevents avoidable additional work; it cannot refund or guarantee zero charge for tokens the provider processed before receiving the disconnect. `AI_REQUEST_TIMEOUT_SECONDS` covers the complete routing lifecycle, while `AI_MAX_OUTPUT_TOKENS` is sent as the hard provider output ceiling. A known model endpoint that cannot enforce the token ceiling is rejected before dispatch. Change both values in the installation's `.env` and restart the web process.

The primary result is the full **AI Strategy Review**. It is already suitable as a blog-style article, so there is no duplicate Blog or separate strategy-rules section. The page formats its Markdown headings, emphasis, lists, quotations, code, and tables for comfortable reading. **Copy Full Review** copies the untouched raw Markdown so it can be pasted into another Markdown editor or publishing system.

Use **Redo AI Analysis** to choose another configured model. The existing stored review remains intact until a new non-empty narrative succeeds. The replacement uses the selected model exactly; it does not silently fall through to another model. StratScorer intentionally stores one analysis per result: a successful redo replaces that database record, while a failed, timed-out, or cancelled redo preserves it. Historical analysis versioning is not part of this workflow.

## Persistence and provenance

A successful review is stored in SQLite with its evidence packet, exact result and artifact hashes, comparative cohort, calculation versions, prompt version, requested/resolved model, provider, response ID, token usage, reported cost, and local verification result. Reopening an unchanged result reuses that review. A relevant evidence, source, model, or prompt change makes the old review stale. A verifier update is applied locally to the stored narrative and does not trigger another paid provider request.

Provider text is untrusted. The browser renders the small supported Markdown subset through text nodes, never as provider HTML. The stored narrative is advisory; its prose is not parsed back into scores, classifications, or other authoritative database fields.

## Asking questions

The question box selects an allow-listed, read-only evidence view from the wording of the question. Pair questions receive pair evidence; drawdown questions receive drawdown, losing-trade, and robustness evidence; Sankey questions receive entry-to-exit flows. Lists are capped at 12 rows for chat, history sent to the model is bounded, and there is no arbitrary SQL, filesystem, command, or backtest tool.

User questions and assistant answers appear as familiar chat bubbles. Assistant Markdown is formatted inside its bubble for readability, while user input remains literal plain text. Each completed AI response has a bottom-right **Copy** button that copies its untouched raw Markdown. Ask specific questions such as:

- “Which pairs contribute most to gross losses, and is that concentrated?”
- “Which entry tags most often end through stop-loss exits in the Sankey flow?”
- “Which trades and exit reasons are present in the worst realized drawdown?”
- “Were busy unprofitable periods associated with a particular observed regime?”
- “Why did the rolling robustness gate fail, and which next test would challenge that concern?”

The answer may mention evidence IDs from the selected view. Verify important conclusions against the deterministic Trades, Charts, Trading Activity, and Robustness tabs.

For local inspection without spending AI credits, request a bounded deterministic view such as:

```text
/api/analysis/backtest/123/investigation?views=pairs,entry_exit,drawdowns&limit=12
```

Supported views are `overview`, `pairs`, `entries`, `exits`, `entry_exit`, `drawdowns`, `outliers`, `concentration`, `activity`, `robustness`, and `rules`. This endpoint is read-only and never contacts an AI provider.

## Privacy and availability

Cloud requests contain derived strategy rules and evidence. Archived code excerpts
require explicit opt-in. See [outbound data controls](04_CONFIGURATION.md#outbound-data-controls)
for local operation, model fallback and Discord delivery.

For offline regression checks and deliberately authorized model comparisons, see [AI Quality Evaluation](17_AI_QUALITY_EVALUATION.md).

The report question box and the [MCP server](19_MCP_SERVER.md) use separate permission models. Provider settings govern built-in reviews. A remote MCP client can request full source only with the explicit source permission. Its model provider and data handling are controlled by that client.
