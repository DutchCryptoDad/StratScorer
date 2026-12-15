
from research_evidence import build_unbiased_ranking


def row(identifier, score, *, role="research", family="family-a", timeframe="1h", **extra):
    return {
        "id": identifier,
        "strategy_name": extra.pop("strategy_name", f"Variant{identifier}"),
        "timeframe": timeframe,
        "performance_score": score,
        "evaluation_role": role,
        "experiment_family": family,
        "strategy_source_hash": extra.pop("strategy_source_hash", family),
        "run_date": f"2026-01-{identifier:02d}",
        "sharpe": extra.pop("sharpe", 1.0),
        "total_trades": extra.pop("total_trades", 100),
        "profit_total_pct": extra.pop("profit_total_pct", score),
        "max_drawdown_account": extra.pop("max_drawdown_account", 0.1),
        **extra,
    }


def test_legacy_roles_do_not_change_automatic_repeat_median():
    ranking = build_unbiased_ranking([
        row(1, 99, role="research", trial_id="a"),
        row(2, 70, role="holdout", trial_id="a"),
        row(3, 72, role="holdout", trial_id="b"),
    ])
    assert len(ranking) == 1
    result = ranking[0]
    assert result["ranking_score"] == 72
    assert result["best_observed_score"] == 99
    assert result["selection_gap"] == 27
    assert result["evidence_basis"] == "automatic_repeat_median"
    assert result["run_count"] == 3


def test_repeated_research_runs_use_median_not_maximum():
    result = build_unbiased_ranking([row(1, 20), row(2, 100), row(3, 40)])[0]
    assert result["ranking_score"] == 40
    assert result["best_observed_score"] == 100
    assert result["evidence_basis"] == "automatic_repeat_median"


def test_timeframes_are_separate_and_zero_negative_scores_are_retained():
    ranking = build_unbiased_ranking([
        row(1, 0, timeframe="1h", sharpe=0),
        row(2, -10, timeframe="4h", sharpe=-1),
    ])
    assert [(item["timeframe"], item["ranking_score"]) for item in ranking] == [
        ("1h", 0), ("4h", -10)
    ]


def test_legacy_trial_labels_do_not_create_an_overfit_probability():
    ranking = build_unbiased_ranking([
        row(1, 90, trial_id="winner"),
        row(2, 60, role="holdout", trial_id="winner"),
        row(3, 80, trial_id="stable"),
        row(4, 75, role="holdout", trial_id="stable"),
    ])
    pbo = ranking[0]["probability_of_overfitting"]
    assert pbo["available"] is False
    assert "outside StratScorer's scope" in pbo["reason"]


def test_missing_paired_trials_does_not_invent_probability():
    pbo = build_unbiased_ranking([row(1, 80), row(2, 70)])[0]["probability_of_overfitting"]
    assert pbo["available"] is False
    assert "outside StratScorer's scope" in pbo["reason"]
