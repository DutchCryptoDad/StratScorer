"""Version dispatcher and provenance helpers for StratScorer scores."""

from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Any, Mapping

from scoring import StrategyScorer
from scoring_v2 import calculate_score as calculate_v2_score
from scoring_v2 import calculate_continuous, load_config


V1_VERSION = "v1.0"
V1_METRIC_SCHEMA = "stratscorer.score.v1-legacy"
V2_VERSION = "v2.0"
DEFAULT_SCORING_VERSION = "v2.1"
SUPPORTED_VERSIONS = (V1_VERSION, V2_VERSION, DEFAULT_SCORING_VERSION)
V1_INPUT_FIELDS = (
    "total_trades",
    "profit_factor",
    "max_drawdown_account",
    "sharpe",
    "sortino",
    "calmar",
    "expectancy",
    "cagr",
    "sqn",
    "winrate",
)
METRIC_LABELS = {
    "sharpe": "Sharpe ratio", "sortino": "Sortino ratio", "calmar": "Calmar ratio",
    "cagr": "CAGR", "expectancy_r": "Expectancy (R)", "profit_factor_ln": "Profit factor",
    "sqn": "SQN", "win_rate": "Win rate", "max_drawdown": "Maximum drawdown",
    "total_trades": "Total trades",
}


def indicator_weights(config: Mapping[str, Any]) -> dict[str, float]:
    """Flatten the existing component model into indicator percentages."""
    weights = config["weights"]
    groups = {**weights["subweights"],
              "risk_management": {"max_drawdown": 1}, "sample_size": {"total_trades": 1}}
    return {
        metric: round(weights["components"][group] * share * 100, 8)
        for group, metrics in groups.items() for metric, share in metrics.items()
    }


def config_with_indicator_weights(weights: Any) -> dict[str, Any]:
    """Validate percentages and convert them into the v2 component model."""
    if not isinstance(weights, dict) or weights.keys() != METRIC_LABELS.keys():
        raise ValueError("Provide one percentage for every scoring indicator.")
    if any(type(value) not in (int, float) or not 0 <= value <= 100
           for value in weights.values()):
        raise ValueError("Each weight must be a number from 0 to 100.")
    total = math.fsum(weights.values())
    if not math.isclose(total, 100, rel_tol=0, abs_tol=0.000001):
        raise ValueError("Weights must add up to 100%.")
    config = load_config()
    if weights == indicator_weights(config):
        return config
    settings = config["weights"]
    for group, metrics in settings["subweights"].items():
        subtotal = math.fsum(weights[metric] for metric in metrics)
        settings["components"][group] = subtotal / total
        if subtotal:
            settings["subweights"][group] = {metric: weights[metric] / subtotal for metric in metrics}
    settings["components"]["risk_management"] = weights["max_drawdown"] / total
    settings["components"]["sample_size"] = weights["total_trades"] / total
    return config


def canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def v1_data_hash(backtest_data: Mapping[str, Any]) -> str:
    """Hash exactly the legacy summary inputs used by scoring v1."""
    return canonical_hash({field: backtest_data.get(field) for field in V1_INPUT_FIELDS})


def selected_scoring_version() -> str:
    """Return the configured scoring version, defaulting new work to v2."""
    version = os.getenv("STRATSCORER_SCORING_VERSION", DEFAULT_SCORING_VERSION)
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(
            "STRATSCORER_SCORING_VERSION must be one of "
            + ", ".join(SUPPORTED_VERSIONS)
        )
    return version


def calculate_score(
    backtest_data: Mapping[str, Any], version: str = DEFAULT_SCORING_VERSION,
    *, config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Calculate one explicitly selected score version."""
    if version == DEFAULT_SCORING_VERSION:
        return calculate_continuous(backtest_data, config=config)
    if version == V2_VERSION:
        return calculate_v2_score(backtest_data, config=config)
    if version != V1_VERSION:
        raise ValueError(
            f"Unsupported scoring version {version!r}; choose {', '.join(SUPPORTED_VERSIONS)}"
        )
    result = dict(StrategyScorer.calculate_score(dict(backtest_data)))
    rejected = bool(result.get("deal_breakers"))
    result.update(
        {
            "metric_schema": V1_METRIC_SCHEMA,
            "data_hash": v1_data_hash(backtest_data),
            "status": "rejected" if rejected else "complete",
            "expectancy_r": None,
            "expectancy_sample_size": 0,
            "unavailable_reasons": [],
            "limitations": [
                "Legacy v1 uses Freqtrade account expectancy in an R-labeled anchor; preserve for reproducibility only."
            ],
        }
    )
    return result
