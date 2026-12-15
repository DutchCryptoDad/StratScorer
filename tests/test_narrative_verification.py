"""Regression coverage for non-blocking AI narrative verification."""

from copy import deepcopy
from types import SimpleNamespace

import ai_evaluation
import ai_providers
import analysis_service
from ai_providers import ProviderResult
from evidence_contract import _robustness_evidence
from narrative_verification import VERIFICATION_SCHEMA_VERSION, verify_narrative


def packet():
    facts = [
        ("result.total_trades", 100, "trades"),
        ("result.total_profit_pct", 12.5, "percent"),
        ("result.win_rate", 55.0, "percent"),
        ("result.profit_factor", 1.4, "ratio"),
        ("result.sharpe", 1.2, "ratio"),
        ("result.max_drawdown_pct", 8.0, "percent"),
        ("score.performance", 55.0, "points_0_100"),
        ("robustness.overall_pass", False, "boolean"),
        ("robustness.time_slicing_pass", True, "boolean"),
        ("robustness.monte_carlo_pass", True, "boolean"),
        ("robustness.rolling_pass", False, "boolean"),
    ]
    return {
        "facts": [
            {"id": evidence_id, "value": value, "unit": unit, "available": True}
            for evidence_id, value, unit in facts
        ] + [
            {"id": "activity.market_regimes", "value": None, "unit": None, "available": False},
            {"id": "strategy.rules", "value": None, "unit": None, "available": False},
            {"id": "limitations", "value": ["Backtest only"], "unit": None, "available": True},
        ]
    }


def complete_narrative():
    return """# Verdict
This is backtest-only evidence and cannot establish future performance.

## Mechanics
Indicator, entry rule, exit rule, ROI, and stop-loss details are unavailable.

## Performance
The result has 100 total trades, 12.5% total return, a 55% win rate, profit factor 1.4,
Sharpe 1.2, maximum drawdown 8%, and deterministic score 55/100.

## Robustness
The three-test stack failed. Time-slicing passed. Monte Carlo passed. Rolling and underwater failed.

## Cadence
Trading activity and busy or quiet periods are unavailable.

## Next steps
Further validation should inspect artifacts and forward test before deployment.
"""


def warning_codes(result):
    return [item["code"] for item in result["warnings"]]


def test_complete_grounded_narrative_passes_without_rewriting_text():
    narrative = complete_narrative()
    result = verify_narrative(narrative, packet())
    assert result["schema_version"] == VERIFICATION_SCHEMA_VERSION
    assert result["status"] == "pass"
    assert result["warnings"] == []
    assert result["checks"]["numeric_claims_checked"] == 7
    assert result["checks"]["robustness_conclusions_checked"] == 4
    assert narrative == complete_narrative()


def test_mismatched_numbers_and_robustness_are_non_blocking_notes():
    narrative = complete_narrative().replace("100 total trades", "101 total trades").replace(
        "Monte Carlo passed", "Monte Carlo failed"
    )
    result = verify_narrative(narrative, packet())
    assert result["status"] == "notes"
    assert "numeric_claim_mismatch" in warning_codes(result)
    assert "robustness_conclusion_mismatch" in warning_codes(result)
    assert "101 total trades" in narrative


def test_unavailable_claims_future_certainty_and_missing_topics_are_reported():
    narrative = (
        "The strategy uses RSI and entry occurs when RSI is low. It will be profitable. "
        "The review observed bearish volatile markets that caused the profit and beat the peer median."
    )
    result = verify_narrative(narrative, packet())
    codes = set(warning_codes(result))
    assert {
        "unavailable_strategy_rules_claim", "unavailable_market_regime_claim",
        "unsupported_benchmark_claim", "future_performance_certainty",
        "unsupported_causal_claim", "missing_required_topic",
    }.issubset(codes)


def test_frozen_response_audit_does_not_add_fields_to_provider_narrative():
    analysis = {"narrative": complete_narrative(), "model_used": "fixture"}
    original = deepcopy(analysis)
    analysis["narrative_verification"] = verify_narrative(analysis["narrative"], packet())
    assert analysis["narrative"] == original["narrative"]
    assert set(analysis) == {"narrative", "model_used", "narrative_verification"}


def test_live_evaluation_compares_models_without_an_llm_judge(monkeypatch):
    monkeypatch.setenv("STRATSCORER_LIVE_AI_EVAL", "1")
    frozen = ai_evaluation.load_cases()[0]["response"]["narrative"]
    calls = []
    usage = []

    def invoke(_system, _user, config):
        calls.append(config["model"])
        return ProviderResult(
            frozen, config["model"], config["model"], "openrouter", "response-1",
            "fixture-provider", 100, 200, 0, 0, 0.01,
        )

    monkeypatch.setattr(ai_providers, "invoke_narrative", invoke)
    monkeypatch.setattr(analysis_service.CostOptimizer, "track_usage", lambda *args, **kwargs: usage.append(args))
    args = SimpleNamespace(
        max_cost_usd=0.10, repetitions=2, case_id="strong-001",
        model=["provider/model-a", "provider/model-b"],
    )
    report = ai_evaluation._live_evaluation(args)
    assert calls == ["provider/model-a", "provider/model-a", "provider/model-b", "provider/model-b"]
    assert report["network_calls"] == 4
    assert report["llm_judge_calls"] == 0
    assert report["cost_usd"] == 0.04
    assert len(usage) == 4


def test_robustness_evidence_uses_overall_pass_and_exposes_decision_metrics():
    outcome = {
        "status": "complete", "overall_pass": True,
        "time_slicing": {
            "status": "complete", "pass": True, "frac_profitable": 0.7,
            "profit_share_max": 0.438, "dd_median_abs": 0.08, "flags": [],
        },
        "monte_carlo": {
            "status": "complete", "pass": True, "dd_mc_95": 0.267,
            "dd_mc_99": 0.324, "ls_mc_95": 9, "n_paths": 1000,
            "block_len": 10, "flags": [],
        },
        "rolling_underwater": {
            "status": "complete", "pass": False, "frac_profitable": 0.833,
            "max_consec_neg": 6, "uw_max_duration_months": 9.3,
            "uw_time_fraction": 0.912, "inputs": {"window_months": 6},
            "flags": ["max_consecutive_negative_exceeded"],
        },
    }
    facts = {fact.id: fact for fact in _robustness_evidence(outcome, 500)}
    assert facts["robustness.overall_pass"].value is True
    assert facts["robustness.rolling_pass"].value is False
    assert facts["robustness.time_slicing.profitable_slices_pct"].value == 70.0
    assert facts["robustness.monte_carlo.drawdown_p95_pct"].value == 26.7
    assert facts["robustness.rolling.time_underwater_pct"].value == 91.2


def test_unavailable_robustness_is_not_converted_to_false_failure():
    component = {"status": "unavailable", "pass": None, "flags": ["insufficient_data"]}
    outcome = {
        "status": "unavailable", "overall_pass": None,
        "time_slicing": dict(component), "monte_carlo": dict(component),
        "rolling_underwater": dict(component),
    }
    facts = {fact.id: fact for fact in _robustness_evidence(outcome, 5)}
    assert facts["robustness.overall_pass"].available is False
    assert facts["robustness.overall_pass"].value is None
    assert facts["robustness.time_slicing_pass"].available is False


def test_realistic_large_result_does_not_create_subset_or_unit_false_positives():
    evidence = packet()
    values = {
        "result.total_trades": 1807,
        "result.total_profit_pct": 1502.45,
        "result.win_rate": 38.51687880464859,
        "robustness.overall_pass": False,
        "robustness.time_slicing_pass": True,
        "robustness.monte_carlo_pass": True,
        "robustness.rolling_pass": False,
    }
    for fact in evidence["facts"]:
        if fact["id"] in values:
            fact["value"] = values[fact["id"]]
    narrative = """# Review
This backtest-only review cannot establish future performance.

## Mechanics
Indicator, entry rule, exit rule, ROI, and stop-loss details are unavailable.

## Performance
The backtest produced 1,807 trades. One pair contributed 56 trades, another 73 trades,
and two smaller groups contributed 57 and 59 trades. Total profit was 1,502.45% and the
win rate was 38.5%.

## Robustness
The three-test stack failed despite time-slicing and Monte Carlo passing. Rolling and underwater failed.

## Cadence
Trading activity includes busy and quiet periods.

## Recommended validation plan
Forward test the strategy and investigate the failing rolling gate.
"""
    result = verify_narrative(narrative, evidence)
    assert result["warnings"] == []
