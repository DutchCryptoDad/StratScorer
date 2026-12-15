# OpenRouter Setup and Testing

OpenRouter provides optional outbound-only AI analysis. It does not expose StratScorer publicly and requires no nginx, callback, inbound port, or certificate.

## 1. Create `.env`

Use `/opt/ss26/.env` for production:

```dotenv
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=replace-with-your-private-key
OPENROUTER_MODEL=anthropic/claude-opus-5.5
AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=false
OPENROUTER_MODEL_CHOICES=anthropic/claude-opus-5.5,anthropic/claude-sonnet-5.5,openai/gpt-5.6-luna,openai/gpt-5-mini,openai/gpt-oss-120b
OPENROUTER_FALLBACK_MODELS=openai/gpt-5-mini
```

Model identifiers in this guide are configuration examples. Use **Refresh Model Capabilities** to check current availability and review costs and retention before an external test.

`OPENROUTER_MODEL_CHOICES` fills the report selector; it does not call or charge those models. `OPENROUTER_FALLBACK_MODELS` is the ordered automatic fallback chain for a normal analysis. Never commit `.env` or paste its key into a strategy, report chat, screenshot, or support message.

Optional limits include:

```dotenv
AI_MAX_DAILY_REQUESTS=25
AI_MAX_DAILY_TOKENS=500000
AI_DAILY_COST_LIMIT_USD=5.00
AI_MAX_CONCURRENT_REQUESTS=2
AI_REQUEST_TIMEOUT_SECONDS=90
AI_MAX_OUTPUT_TOKENS=6000
OPENROUTER_REASONING_EFFORT=low
```

`AI_REQUEST_TIMEOUT_SECONDS` is the hard wall-clock limit for one foreground request, including endpoint negotiation and any configured fallback. `AI_MAX_OUTPUT_TOKENS` is the hard generated-token ceiling sent to the provider; StratScorer refuses a known endpoint that cannot enforce it. `AI_MAX_DAILY_TOKENS` and `AI_MAX_DAILY_REQUESTS` remain the cross-request daily ceilings. Restart the web service after changing `.env`.

StratScorer checks OpenRouter endpoint capabilities and omits unsupported optional controls such as `temperature` or reasoning effort. Narrative requests deliberately do not send `response_format` or require JSON Schema.

## 2. Migrate and restart

In an isolated development checkout with private runtime paths and its own Redis instance, run the following commands.

```bash
export STRATSCORER_DB_DIR="$PWD/data" REDIS_PORT=16382
.venv/bin/python -m migrations.run_migrations
.venv/bin/python -m migrations.run_migrations --check
WEB_HOST=127.0.0.1 WEB_PORT=5001 .venv/bin/python app.py
```

If schema verification fails, confirm that both processes use the same database directory and apply any pending migrations before startup.

Production code updates should use `deployment/update.sh`, which performs backup, migration, service, and health gates. Restart the web process after changing `.env` because environment variables load at startup.

## 3. Test the provider

Open **Admin → Settings → AI Provider**, confirm the redacted provider/model configuration, and tick the external-processing acknowledgement.

1. **Test AI Connection** requests the exact phrase `CONNECTION OK`. It verifies key, endpoint, routing, and usage metadata.
2. **Test Full Narrative** sends synthetic evidence with the real strategy-review prompt. It verifies that the selected model can return a substantial plain-text review. It does not read a real strategy or store the response.

The response reports requested/resolved model, upstream provider, response ID, tokens, known cost, negotiated parameters, word count, a short preview, and the local narrative-verification result. A connection pass proves transport only; run the narrative test before using a new model for real analysis.

## 4. Analyze a strategy

Open a stored report, choose **AI Analysis**, acknowledge external processing, and run the analysis. Confirm that:

- **AI Strategy Review** contains mechanics, performance, risk, robustness, cadence, limitations, and next steps;
- the review explains strategy mechanics only where the supplied archived evidence supports them;
- deterministic scores and charts remain separate;
- **Narrative Verification** either passes or explains specific evidence conflicts without removing the review;
- reopening the unchanged report loads the stored review without another provider request.

The page displays the selected model, fallback order, output ceiling, timeout, daily budgets, and current usage before dispatch. During a request, **Cancel AI Analysis** closes the active provider stream, stops fallback/retry routing, and returns promptly to the stored review or initial screen. A cancelled replacement does not overwrite the previous database record. If the provider connection cannot confirm closure, the page says so explicitly. Cancellation cannot refund tokens already processed upstream.

Use **Redo AI Analysis** to select another model. The previous review is replaced only after the new model returns a non-empty narrative.

## Troubleshooting

**Explicit acknowledgement required:** tick the checkbox immediately before the request.

**API key not configured:** verify `OPENROUTER_API_KEY` in the `.env` beside `app.py`, then restart Python.

**No endpoints found:** refresh model capabilities in Admin. StratScorer negotiates supported parameters automatically, but a model may temporarily have no usable endpoint.

**All models failed to return a narrative:** the routes were unavailable, timed out, or returned empty content. Retry later, select an exact model, or configure a stronger fallback. Unlike the previous schema workflow, unexpected headings or prose organization are not errors.

**Failed to fetch:** the browser connection ended before Flask replied. Check `/healthz`, the AI Transaction panel, and server logs. Slow free endpoints may exceed proxy/browser timeouts.

**Timed out:** increase `AI_REQUEST_TIMEOUT_SECONDS` only after checking the selected model and usage risk. The deadline applies to the entire request, not separately to every fallback.

**Token ceiling cannot be enforced:** select an endpoint that supports `max_tokens` or `max_completion_tokens`; StratScorer will not send an unbounded request.

**Application works but AI fails:** this is intentional isolation. Backtests, calculations, rankings, charts, and stored reports do not depend on OpenRouter.

See [AI Quality Evaluation](17_AI_QUALITY_EVALUATION.md) before changing the default prompt or model.

## Strategy code review

The editable system prompt lives in `prompts/strategy_review.md`.
The Expert Prompt and request preview in the report show the actual system prompt and the
evidence sent for that run. After an edit, restart the web process to load the prompt.
The cache key includes the prompt content, so edited prompts produce fresh analyses.

The review uses the archived class for the stored result. It combines recorded Freqtrade
settings and metrics with bounded excerpts of callbacks and selected local helpers. Comments
and nonstandard string literals are omitted or masked in excerpts. Excerpts are off by default. Set
`AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS=true` only after reviewing disclosure to every selected model and fallback.
Parsed rule and result evidence can still be sent.

An explicit `OPENROUTER_MODEL` takes precedence over the repository default. Compare configured models on the same synthetic evidence with the same token budget. Check citation accuracy, missing-source handling, latency and cost with the [quality evaluation workflow](17_AI_QUALITY_EVALUATION.md). OpenRouter credentials are independent of MCP client permissions.
