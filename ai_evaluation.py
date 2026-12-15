#!/usr/bin/env python3
"""Offline-first quality gates for StratScorer's Markdown AI narratives."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from evidence_contract import build_evidence_packet
from narrative_verification import VERIFICATION_SCHEMA_VERSION, verify_narrative

ROOT = Path(__file__).parent
CASES = ROOT / "tests" / "fixtures" / "ai_eval_cases.json"
NARRATIVES = ROOT / "tests" / "fixtures" / "ai_eval_narratives.json"
BASELINE = ROOT / "tests" / "fixtures" / "ai_eval_baseline.json"


def load_cases() -> list[dict]:
    """Load redacted evidence inputs and frozen provider responses."""
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    responses = {
        item["case_id"]: item
        for item in json.loads(NARRATIVES.read_text(encoding="utf-8"))["responses"]
    }
    return [{**case, "response": responses.get(case["id"])} for case in cases]


def _packet(case: dict) -> dict:
    packet = build_evidence_packet(case["backtest"], case.get("comparative_stats"))
    overrides = (case.get("response") or {}).get("fact_overrides", {})
    facts = {fact["id"]: fact for fact in packet["facts"]}
    for evidence_id, value in overrides.items():
        if evidence_id in facts:
            facts[evidence_id]["value"] = value
            facts[evidence_id]["available"] = True
        else:
            fact = {
                "id": evidence_id,
                "label": evidence_id.replace(".", " "),
                "value": value,
                "unit": "boolean" if isinstance(value, bool) else None,
                "available": True,
                "sample_size": case["backtest"].get("total_trades"),
                "methodology_version": "frozen-evaluation-fixture.v1",
                "source_artifact": "fixture:deterministic-validation",
            }
            packet["facts"].append(fact)
            facts[evidence_id] = fact
    return packet


def grade_frozen_response(case: dict) -> dict:
    """Check one recorded narrative against its frozen expected verification outcome."""
    response = case.get("response") or {}
    if not response.get("narrative"):
        return {"passed": False, "errors": ["missing frozen narrative"]}
    verification = verify_narrative(response["narrative"], _packet(case))
    actual = {item["code"] for item in verification["warnings"]}
    expected = set(response.get("expected_warning_codes", []))
    errors = []
    if actual != expected:
        errors.append(
            f"warning codes differed: expected={sorted(expected)}, actual={sorted(actual)}"
        )
    return {
        "passed": not errors,
        "errors": errors,
        "expected_warning_codes": sorted(expected),
        "actual_warning_codes": sorted(actual),
        "word_count": len(response["narrative"].split()),
        "verification": verification,
    }


def run_offline_evaluation() -> dict:
    """Evaluate immutable responses with no provider credentials or network access."""
    started = time.perf_counter()
    cases = load_cases()
    required = {
        "strong", "weak", "contradictory", "insufficient_sample", "missing_artifact",
        "concentrated_profit", "regime_dependent", "robustness_failure", "prompt_injection",
    }
    kinds = {case["kind"] for case in cases}
    errors = []
    results = []
    if not required.issubset(kinds):
        errors.append("missing fixtures: " + ", ".join(sorted(required - kinds)))
    for case in cases:
        serialized = json.dumps(case).lower()
        if "api_key" in serialized or "authorization: bearer" in serialized:
            errors.append(f"fixture {case['id']} contains credentials")
        grade = grade_frozen_response(case)
        results.append({"case_id": case["id"], "kind": case["kind"], **grade})
        if not grade["passed"]:
            errors.append(f"fixture {case['id']}: {'; '.join(grade['errors'])}")

    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    pass_rate = sum(item["passed"] for item in results) / len(results) if results else 0.0
    coverage_values = [
        covered
        for item in results
        for covered in (item.get("verification", {}).get("checks", {}).get("topic_coverage", {})).values()
    ]
    coverage_rate = sum(coverage_values) / len(coverage_values) if coverage_values else 0.0
    if len(cases) < baseline["minimum_fixture_count"]:
        errors.append("fixture count regressed below frozen baseline")
    if pass_rate < baseline["required_fixture_assertion_pass_rate"]:
        errors.append("frozen narrative assertion pass rate regressed")
    if coverage_rate < baseline["required_topic_coverage_rate"]:
        errors.append("required-topic coverage regressed below the frozen baseline")

    return {
        "schema_version": "stratscorer.ai-narrative-eval.v2",
        "verification_schema_version": VERIFICATION_SCHEMA_VERSION,
        "mode": "offline",
        "cases": len(cases),
        "coverage": sorted(kinds),
        "passed": not errors,
        "errors": errors,
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        "network_calls": 0,
        "credentials_used": False,
        "fixture_assertion_pass_rate": pass_rate,
        "deterministic_pass_rate": pass_rate,
        "required_topic_coverage_rate": coverage_rate,
        "results": results,
        "baseline": baseline,
    }


def _live_evaluation(args: argparse.Namespace) -> dict:
    """Run explicitly authorized, budgeted narrative checks without an LLM judge."""
    if os.getenv("STRATSCORER_LIVE_AI_EVAL") != "1":
        raise SystemExit("Set STRATSCORER_LIVE_AI_EVAL=1 to authorize paid live evaluation")
    if not 0 < args.max_cost_usd <= 1.0:
        raise SystemExit("Live evaluation requires --max-cost-usd above 0 and at most 1.00")
    if not 1 <= args.repetitions <= 3:
        raise SystemExit("--repetitions must be between 1 and 3")

    from ai_config import AIAnalysisConfig
    from ai_providers import invoke_narrative
    from analysis_service import BacktestAnalyzer, CostOptimizer

    cases = {case["id"]: case for case in load_cases()}
    if args.case_id not in cases:
        raise SystemExit(f"Unknown --case-id: {args.case_id}")
    case = cases[args.case_id]
    backtest = dict(case["backtest"])
    with TemporaryDirectory(prefix="ss26-ai-fixture-") as directory:
        if case.get("synthetic_strategy_source"):
            strategy = Path(directory) / "strategy.py"
            strategy.write_text(case["synthetic_strategy_source"], encoding="utf-8")
            backtest["strategy_file_path"] = str(strategy)
        if case.get("synthetic_result_settings"):
            result = Path(directory) / "result.json"
            settings = {"strategy": {backtest["strategy_name"]: case["synthetic_result_settings"]}}
            result.write_text(json.dumps(settings), encoding="utf-8")
            backtest["json_file_path"] = str(result)
        packet, system, user = BacktestAnalyzer.build_grounded_messages(
            backtest, case.get("comparative_stats") or {},
        )
    base_config = dict(AIAnalysisConfig.get_model_config())
    models = args.model or [base_config["model"]]
    rows = []
    cumulative_cost = 0.0
    for model in models:
        for repetition in range(1, args.repetitions + 1):
            if cumulative_cost >= args.max_cost_usd:
                raise SystemExit("Live evaluation budget exhausted before the next request")
            config = {**base_config, "model": model, "fallback_models": []}
            started = time.perf_counter()
            outcome = invoke_narrative(system, user, config=config)
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            if outcome.cost_usd is None:
                raise SystemExit("Live evaluation cost is unknown; cannot enforce the selected budget")
            cumulative_cost += float(outcome.cost_usd)
            CostOptimizer.track_usage(
                outcome.input_tokens + outcome.output_tokens, outcome.cost_usd, outcome.provider,
                input_tokens=outcome.input_tokens, output_tokens=outcome.output_tokens,
                cached_tokens=outcome.cached_tokens, reasoning_tokens=outcome.reasoning_tokens,
            )
            verification = verify_narrative(outcome.content, packet)
            rows.append({
                "model": model,
                "resolved_model": outcome.resolved_model,
                "repetition": repetition,
                "latency_ms": latency_ms,
                "tokens": outcome.input_tokens + outcome.output_tokens,
                "cost_usd": outcome.cost_usd,
                "word_count": len(outcome.content.split()),
                "verification_status": verification["status"],
                "warning_codes": [item["code"] for item in verification["warnings"]],
                "topic_coverage": verification["checks"]["topic_coverage"],
                "response_id": outcome.response_id,
            })
            if cumulative_cost > args.max_cost_usd:
                raise SystemExit(
                    f"Live evaluation exceeded the selected budget: ${cumulative_cost:.6f}"
                )
    return {
        "schema_version": "stratscorer.ai-narrative-eval.v2",
        "mode": "live-narrative",
        "case_id": args.case_id,
        "models": models,
        "repetitions": args.repetitions,
        "network_calls": len(rows),
        "cost_usd": round(cumulative_cost, 8),
        "max_cost_usd": args.max_cost_usd,
        "llm_judge_calls": 0,
        "results": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Explicitly run provider narratives")
    parser.add_argument("--max-cost-usd", type=float, default=0.0)
    parser.add_argument("--case-id", default="strong-001")
    parser.add_argument("--model", action="append", help="Exact model; may be repeated")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = _live_evaluation(args) if args.live else run_offline_evaluation()
    rendered = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report.get("passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
