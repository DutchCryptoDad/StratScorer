"""Default, calibration-backed StratScorer scoring version 2.

Version 2 derives expectancy in R-multiples from each Freqtrade trade's
realized ``profit_ratio`` and ``initial_stop_loss_ratio``.  It never treats
Freqtrade's account-currency ``expectancy`` field as an R-multiple.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence


SCORING_VERSION = "v2.0"
METRIC_SCHEMA = "stratscorer.score.v2"
CONFIG_PATH = Path(__file__).with_name("scoring_config_v2.json")
REQUIRED_SUMMARY_METRICS = (
    "total_trades",
    "profit_factor",
    "max_drawdown_account",
    "sharpe",
    "sortino",
    "calmar",
    "cagr",
    "sqn",
    "winrate",
)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load and validate the immutable v2 scoring configuration."""
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("version") != SCORING_VERSION:
        raise ValueError(f"Expected scoring config {SCORING_VERSION}")
    if config.get("metric_schema") != METRIC_SCHEMA:
        raise ValueError(f"Expected metric schema {METRIC_SCHEMA}")
    return config


def calculate_expectancy_r(trades: Any) -> dict[str, Any]:
    """Calculate mean realized R per trade with explicit coverage metadata.

    For one trade, ``R = profit_ratio / abs(initial_stop_loss_ratio)``.
    Both inputs are ratios of the same position, so the result is dimensionless
    and unchanged when stake currency or stake amount is scaled.
    """
    if not isinstance(trades, Sequence) or isinstance(trades, (str, bytes)):
        trades = []
    r_values: list[float] = []
    invalid_reasons: dict[str, int] = {}
    canonical_trades: list[dict[str, float]] = []
    for trade in trades:
        if not isinstance(trade, Mapping):
            invalid_reasons["not_an_object"] = invalid_reasons.get("not_an_object", 0) + 1
            continue
        profit_ratio = _finite(trade.get("profit_ratio"))
        initial_risk_ratio = _finite(trade.get("initial_stop_loss_ratio"))
        if profit_ratio is None:
            invalid_reasons["invalid_profit_ratio"] = invalid_reasons.get("invalid_profit_ratio", 0) + 1
            continue
        if initial_risk_ratio is None or math.isclose(initial_risk_ratio, 0.0):
            invalid_reasons["invalid_initial_stop_risk"] = invalid_reasons.get(
                "invalid_initial_stop_risk", 0
            ) + 1
            continue
        risk = abs(initial_risk_ratio)
        r_value = profit_ratio / risk
        r_values.append(r_value)
        canonical_trades.append(
            {"profit_ratio": profit_ratio, "initial_stop_loss_ratio": initial_risk_ratio}
        )
    total = len(trades)
    return {
        "status": "complete" if r_values else "unavailable",
        "value": sum(r_values) / len(r_values) if r_values else None,
        "unit": "R per trade",
        "method": "mean(profit_ratio / abs(initial_stop_loss_ratio))",
        "sample_size": len(r_values),
        "total_trades": total,
        "coverage": len(r_values) / total if total else 0.0,
        "invalid_reasons": invalid_reasons,
        "input_hash": _canonical_hash(
            {
                "total_trades": total,
                "valid_trades": canonical_trades,
                "invalid_reasons": invalid_reasons,
            }
        ),
    }


def _normalize(value: float, anchor: Mapping[str, Any]) -> float:
    lower = float(anchor["L"])
    upper = float(anchor["U"])
    if math.isclose(lower, upper):
        raise ValueError("Scoring anchors must have a non-zero range")
    if anchor.get("inverse"):
        normalized = (upper - value) / (upper - lower)
    else:
        normalized = (value - lower) / (upper - lower)
    return 100.0 * max(0.0, min(1.0, normalized))


def _sample_size_score(total_trades: float, anchor: Mapping[str, Any]) -> float:
    lower = float(anchor["min"])
    upper = float(anchor["max"])
    if total_trades <= lower:
        return 0.0
    if total_trades >= upper:
        return 100.0
    return 100.0 * (
        (math.log(total_trades) - math.log(lower))
        / (math.log(upper) - math.log(lower))
    )


def _grade(score: float, config: Mapping[str, Any]) -> Mapping[str, Any]:
    for item in config["grades"]["thresholds"]:
        if score >= item["min_score"]:
            return item
    return config["grades"]["thresholds"][-1]


def _result_base(
    config: Mapping[str, Any], data_hash: str, expectancy: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "metric_schema": METRIC_SCHEMA,
        "scoring_version": SCORING_VERSION,
        "config_hash": _canonical_hash(config),
        "data_hash": data_hash,
        "expectancy_r": expectancy.get("value"),
        "expectancy_sample_size": expectancy.get("sample_size", 0),
        "metric_inputs": {"expectancy_r": dict(expectancy)},
        "limitations": list(config.get("limitations", [])),
    }


def calculate_score(
    backtest_data: Mapping[str, Any], *, config: Mapping[str, Any] | None = None,
    explain: bool = False,
) -> dict[str, Any]:
    """Calculate a strict, opt-in v2 research score."""
    if config is None:
        config = load_config()
    summary = {name: _finite(backtest_data.get(name)) for name in REQUIRED_SUMMARY_METRICS}
    expectancy = calculate_expectancy_r(backtest_data.get("trades"))
    canonical_inputs = {
        "summary": summary,
        "expectancy_input_hash": expectancy["input_hash"],
    }
    data_hash = _canonical_hash(canonical_inputs)
    base = _result_base(config, data_hash, expectancy)

    minimum_r_trades = int(config["metric_requirements"]["minimum_expectancy_trades"])
    minimum_coverage = float(config["metric_requirements"]["minimum_expectancy_coverage"])
    missing = [name for name, value in summary.items() if value is None]
    if missing:
        if expectancy["sample_size"] < minimum_r_trades:
            missing.append("expectancy_r_sample_size")
        if expectancy["coverage"] < minimum_coverage:
            missing.append("expectancy_r_coverage")
        return {
            **base,
            "status": "unavailable",
            "total_score": None,
            "grade": None,
            "rating": "Unavailable",
            "recommendation": "RESEARCH DATA INCOMPLETE - no ranking claim",
            "components": {},
            "deal_breakers": None,
            "unavailable_reasons": sorted(set(missing)),
        }

    total_trades = summary["total_trades"]
    profit_factor = summary["profit_factor"]
    max_drawdown = summary["max_drawdown_account"]
    assert total_trades is not None and profit_factor is not None and max_drawdown is not None
    deal_breakers: list[str] = []
    gates = config["deal_breakers"]
    if total_trades < gates["min_total_trades"]:
        deal_breakers.append(f"Trades {total_trades:g} < {gates['min_total_trades']}")
    if profit_factor < gates["min_profit_factor"]:
        deal_breakers.append(f"PF {profit_factor:.2f} < {gates['min_profit_factor']}")
    if max_drawdown > gates["max_drawdown"]:
        deal_breakers.append(f"DD {max_drawdown:.2%} > {gates['max_drawdown']:.0%}")
    if deal_breakers:
        return {
            **base,
            "status": "rejected",
            "total_score": 0.0,
            "grade": config["grades"]["deal_breaker_grade"],
            "rating": "Rejected by research gate",
            "recommendation": "RESEARCH REJECT - basic evidence gate failed",
            "components": {},
            "deal_breakers": deal_breakers,
            "unavailable_reasons": [],
        }

    if expectancy["sample_size"] < minimum_r_trades:
        missing.append("expectancy_r_sample_size")
    if expectancy["coverage"] < minimum_coverage:
        missing.append("expectancy_r_coverage")
    if missing:
        return {
            **base,
            "status": "unavailable",
            "total_score": None,
            "grade": None,
            "rating": "Unavailable",
            "recommendation": "RESEARCH DATA INCOMPLETE - no ranking claim",
            "components": {},
            "deal_breakers": None,
            "unavailable_reasons": sorted(set(missing)),
        }

    anchors = config["anchors"]
    normalized = {
        "sharpe": _normalize(summary["sharpe"], anchors["sharpe"]),
        "sortino": _normalize(summary["sortino"], anchors["sortino"]),
        "calmar": _normalize(summary["calmar"], anchors["calmar"]),
        "profit_factor_ln": _normalize(
            math.log(profit_factor), anchors["profit_factor_ln"]
        ),
        "expectancy_r": _normalize(expectancy["value"], anchors["expectancy_r"]),
        "cagr": _normalize(summary["cagr"], anchors["cagr"]),
        "sqn": _normalize(summary["sqn"], anchors["sqn"]),
        "win_rate": _normalize(summary["winrate"], anchors["win_rate"]),
        "max_drawdown": _normalize(max_drawdown, anchors["max_drawdown"]),
        "total_trades": _sample_size_score(total_trades, anchors["total_trades"]),
    }
    weights = config["weights"]
    subweights = weights["subweights"]
    components = {
        "risk_adjusted_returns": sum(
            normalized[name] * weight
            for name, weight in subweights["risk_adjusted_returns"].items()
        ),
        "profitability": sum(
            normalized[name] * weight
            for name, weight in subweights["profitability"].items()
        ),
        "consistency": sum(
            normalized[name] * weight
            for name, weight in subweights["consistency"].items()
        ),
        "risk_management": normalized["max_drawdown"],
        "sample_size": normalized["total_trades"],
    }
    total_score = sum(
        components[name] * weight for name, weight in weights["components"].items()
    )
    grade = _grade(total_score, config)
    return {
        **base,
        "status": "complete",
        "total_score": round(total_score, 2),
        "grade": grade["grade"],
        "rating": grade["label"],
        "recommendation": grade["recommendation"],
        "components": {name: round(value, 2) for name, value in components.items()},
        "normalized_metrics": {name: round(value, 4) for name, value in normalized.items()},
        **({"exact_normalized": normalized} if explain else {}),
        "deal_breakers": None,
        "unavailable_reasons": [],
    }


def continuous_anchors(config):
    """Use raw zero-based ranges for counts, Profit Factor and account drawdown."""
    anchors = config["anchors"]
    return {
        **anchors,
        "profit_factor_ln": {"L": 0, "U": math.exp(anchors["profit_factor_ln"]["U"])},
        "total_trades": {"L": 0, "U": anchors["total_trades"]["max"]},
        "max_drawdown": {"L": 0, "U": 1, "inverse": True},
    }


def calculate_continuous(data, *, config=None, explain=False):
    """Score the evidence available at fixed weights, preserving v2.0 for replay."""
    from score_presentation import ratio_notes

    config = config or load_config()
    summary = {k: _finite(data.get(k)) for k in REQUIRED_SUMMARY_METRICS}
    expectancy = calculate_expectancy_r(data.get("trades"))
    count = summary["total_trades"]
    missing = set(ratio_notes(data))
    raw = dict(summary)
    raw["profit_factor_ln"] = raw.pop("profit_factor")
    raw["max_drawdown"] = raw.pop("max_drawdown_account")
    raw["win_rate"] = raw.pop("winrate")
    raw["expectancy_r"] = expectancy["value"]
    normalized = {}
    anchors = continuous_anchors(config)
    for key, value in raw.items():
        anchor = anchors[key]
        if (value is None or key in missing or count == 0
                or (key == "profit_factor_ln" and "profit_factor" in missing)):
            normalized[key] = None
        elif key in ("total_trades", "profit_factor_ln"):
            normalized[key] = 100 * min(1, math.log1p(max(0, value)) / math.log1p(anchor["U"]))
        else:
            normalized[key] = _normalize(value, anchor)
    if count == 0:
        normalized["total_trades"] = 0.0
    # Incomplete stop evidence credits only the observed share of trades.
    if normalized["expectancy_r"] is not None and count and count > 0:
        normalized["expectancy_r"] *= min(1, expectancy["sample_size"] / count)
    weights = config["weights"]
    groups = {**weights["subweights"], "risk_management": {"max_drawdown": 1},
              "sample_size": {"total_trades": 1}}
    components = {group: math.fsum((normalized[key] or 0) * fraction
                                   for key, fraction in shares.items())
                  for group, shares in groups.items()}
    total = math.fsum(components[k] * weight for k, weight in weights["components"].items())
    grade = _grade(total, config)
    absent = sorted(k for k, value in normalized.items() if value is None)
    notes = ["Research score only."]
    if count == 0:
        notes.append("No closed trades. No evidence earned points.")
    elif absent:
        notes.append("No points for missing inputs: " + ", ".join(absent) + ".")
    if count and expectancy["sample_size"] < count:
        notes.append(f"Initial risk available for {expectancy['sample_size']}/{int(count)} trades.")
    digest = _canonical_hash({"summary": summary, "expectancy": expectancy["input_hash"],
                              "missing": absent, "archive": data.get("result_artifact_hash")})
    return {
        **_result_base(config, digest, expectancy),
        "scoring_version": "v2.1", "metric_schema": "stratscorer.score.v2.1",
        "status": "complete", "total_score": round(total, 2),
        "grade": grade["grade"], "rating": grade["label"], "recommendation": " ".join(notes),
        "components": {k: round(v, 2) for k, v in components.items()},
        "normalized_metrics": {k: round(v, 4) if v is not None else None for k, v in normalized.items()},
        **({"exact_normalized": normalized} if explain else {}),
        "deal_breakers": None, "unavailable_reasons": [],
        "limitations": notes,
    }
