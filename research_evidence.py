"""Automatic strategy-identity rankings that avoid best-run selection bias."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from statistics import NormalDist
from typing import Any, Iterable, Mapping


VALID_EVALUATION_ROLES = {"research", "validation", "holdout", "walk_forward"}
OOS_ROLES = {"holdout", "walk_forward"}


def normalize_evaluation_role(value: object) -> str:
    role = str(value or "research").strip().lower().replace("-", "_")
    if role not in VALID_EVALUATION_ROLES:
        raise ValueError(
            "evaluation_role must be research, validation, holdout, or walk_forward"
        )
    return role


def normalize_experiment_family(value: object, strategy_name: str) -> str:
    family = str(value or "").strip()
    if not family:
        return f"strategy:{strategy_name}"
    if len(family) > 160 or any(ord(char) < 32 for char in family):
        raise ValueError("experiment_family must be 1-160 printable characters")
    return family


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _family(row: Mapping[str, Any]) -> str:
    source_hash = str(row.get("strategy_source_hash") or "").strip()
    return f"source:{source_hash}" if source_hash else f"strategy:{row['strategy_name']}"


def _evidence_rows(rows: list[dict]) -> tuple[str, list[dict]]:
    # Experiment roles are legacy metadata and deliberately do not influence
    # ranking. Every compatible stored run contributes to the repeat median.
    return "automatic_repeat_median", rows


def _deflated_sharpe(rows: list[dict], trial_count: int) -> dict:
    sharpes = [_finite(row.get("sharpe")) for row in rows]
    sharpes = [value for value in sharpes if value is not None]
    trades = [_finite(row.get("total_trades")) for row in rows]
    trades = [value for value in trades if value is not None and value > 1]
    if not sharpes or not trades:
        return {"available": False, "reason": "Sharpe or sample size is unavailable"}
    observed = statistics.median(sharpes)
    spread = statistics.pstdev(sharpes) if len(sharpes) > 1 else 0.0
    trials = max(1, trial_count)
    if trials == 1 or spread == 0:
        expected_max = 0.0
    else:
        normal = NormalDist()
        gamma = 0.5772156649
        expected_max = spread * (
            (1 - gamma) * normal.inv_cdf(1 - 1 / trials)
            + gamma * normal.inv_cdf(1 - 1 / (trials * math.e))
        )
    sample_size = int(statistics.median(trades))
    denominator = math.sqrt(max(1e-12, 1 + 0.5 * observed * observed))
    z_score = (observed - expected_max) * math.sqrt(max(1, sample_size - 1)) / denominator
    return {
        "available": True,
        "probability": NormalDist().cdf(z_score),
        "observed_sharpe": observed,
        "expected_max_sharpe_under_multiple_testing": expected_max,
        "trial_count": trials,
        "sample_size_proxy": sample_size,
        "method": "deflated-Sharpe approximation using trade count; research diagnostic only",
        "limitations": "Trade count substitutes for independent return observations; skew and kurtosis are unavailable.",
    }


def _overfit_probability(rows: list[dict]) -> dict:
    return {
        "available": False,
        "reason": "Formal trial and holdout administration is outside StratScorer's scope",
    }


def _median_metrics(rows: list[dict]) -> dict[str, float | None]:
    fields = (
        "profit_total_pct", "sharpe", "sortino", "max_drawdown_account",
        "winrate", "profit_factor", "total_trades",
    )
    result = {}
    for field in fields:
        values = [_finite(row.get(field)) for row in rows]
        finite_values = [value for value in values if value is not None]
        result[field] = statistics.median(finite_values) if finite_values else None
    return result


def build_unbiased_ranking(rows: Iterable[Mapping[str, Any]]) -> list[dict]:
    """Return one repeat-median row per automatic source identity/timeframe."""
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for source in rows:
        row = dict(source)
        score = _finite(row.get("performance_score"))
        if score is None:
            continue
        family = _family(row)
        row["experiment_family"] = family
        grouped[(family, str(row.get("timeframe") or "unknown"))].append(row)

    ranked = []
    for (family, timeframe), family_rows in grouped.items():
        basis, evidence = _evidence_rows(family_rows)
        if not evidence:
            continue
        evidence_scores = [float(row["performance_score"]) for row in evidence]
        ranking_score = statistics.median(evidence_scores)
        representative = max(
            evidence,
            key=lambda row: (
                -abs(float(row["performance_score"]) - ranking_score),
                str(row.get("run_date") or ""),
                int(row.get("id") or 0),
            ),
        ).copy()
        best_observed = max(float(row["performance_score"]) for row in family_rows)
        representative.update({
            "experiment_family": family,
            "strategy_identity": family,
            "ranking_score": ranking_score,
            "ranking_method": "median of repeated runs for the same automatic source identity and timeframe",
            "evidence_basis": basis,
            "evidence_count": len(evidence),
            "trial_count": len(family_rows),
            "run_count": len(family_rows),
            "role_counts": {},
            "best_observed_score": best_observed,
            "selection_gap": best_observed - ranking_score,
            "is_out_of_sample": False,
            "evidence_metrics": _median_metrics(evidence),
            "source_variant_count": len({
                row.get("strategy_source_hash") or row.get("strategy_name")
                for row in family_rows
            }),
            "deflated_sharpe": _deflated_sharpe(evidence, len(family_rows)),
            "probability_of_overfitting": _overfit_probability(family_rows),
        })
        ranked.append(representative)
    return sorted(
        ranked,
        key=lambda row: (float(row["ranking_score"]), str(row.get("run_date") or ""), int(row.get("id") or 0)),
        reverse=True,
    )
