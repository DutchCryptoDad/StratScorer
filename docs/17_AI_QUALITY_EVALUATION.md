# AI Quality Evaluation

For the review you see in a saved result, start with [Report → AI Analysis](09_AI_ANALYSIS.md#reading-the-review). This guide covers reproducible evaluations across reviews and models.

StratScorer evaluates AI narratives without asking a second LLM to judge the first one. A normal review requests one narrative. Provider negotiation and configured fallbacks can involve additional network requests. Local deterministic checks and offline recorded responses provide the default quality gate at no additional AI cost.

## Offline regression gate

Run the credential-free suite after changing evidence construction, prompts, verification logic, or provider handling:

```bash
cd /opt/ss26
.venv/bin/python ai_evaluation.py
```

The command reads redacted fixtures only. It makes zero network calls and reports:

- coverage of strong, weak, contradictory, small-sample, missing-artifact, concentrated-profit, regime, robustness, and prompt-injection cases;
- expected versus actual warning codes;
- numeric and robustness checks;
- required-topic coverage;
- fixture assertion pass rate and elapsed time.

The frozen narratives intentionally contain known errors. A passing evaluation means those errors were detected and correct control text was not falsely rejected.

## Optional live model comparison

Live tests cost money and cannot start accidentally. Authorize one command explicitly:

```bash
STRATSCORER_LIVE_AI_EVAL=1 .venv/bin/python ai_evaluation.py \
  --live \
  --model openai/gpt-5.6-luna \
  --case-id strong-001 \
  --repetitions 1 \
  --max-cost-usd 0.10
```

Repeat `--model` to compare configured OpenRouter models. Use `--repetitions 2` or `3` only when measuring nondeterministic variation. Every repetition is another provider request. StratScorer rejects unknown provider cost, stops before further calls when the selected budget is exhausted, records usage, and permits at most a $1 evaluation budget. Because providers report final cost after a response, choose a conservative model and cap; the command also fails if a completed request crosses it.

The report compares latency, tokens, reported cost, word count, warning codes, and topic coverage. It makes no LLM-judge calls and does not store the test response as a strategy analysis.

## Interpreting results

Do not expect identical prose between repeated runs. Compare stable facts and conclusions: metric fidelity, robustness-gate direction, evidence availability, backtest limitations, and required-topic coverage. Human review is still required for nuanced causal or strategic interpretation. Only change the default model or prompt after the offline gate passes and an explicitly budgeted live sample is acceptable.

The AI evaluation command covers built-in reviews. Test MCP connections separately with the local protocol suite in [MCP Server](19_MCP_SERVER.md). No live provider calls are required for those tests.
