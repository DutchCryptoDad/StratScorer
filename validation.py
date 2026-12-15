"""Versioned robustness validation based on daily portfolio returns.

Trade-level ``profit_ratio`` values describe returns on individual positions,
not the entire wallet.  The validators in this module operate on Freqtrade's
absolute daily portfolio P&L divided by the preceding realized equity.  That
makes variable stakes and overlapping positions additive at portfolio level
before any return compounding is performed.
"""

from __future__ import annotations

import calendar
import math
import operator
import random
from datetime import datetime
from typing import Any, Mapping, Sequence

from portfolio_equity import (
    EQUITY_METHOD_VERSION,
    PortfolioObservation,
    PortfolioSeries,
    build_portfolio_series,
)


VALIDATION_SCHEMA_VERSION = "stratscorer.validation.v2"
VALIDATION_METHOD_VERSION = "portfolio-daily-returns.v2"

DEFAULTS = {
    "slice_min_trades": 10,
    "slice_profitable_fraction": 0.6,
    "slice_profit_share_cap": 0.6,
    "slice_dd_outlier_multiple": 3.0,
    "slice_dd_outlier_floor": 0.40,
    "mc_paths": 1000,
    "mc_ls_tol": 12,
    "rolling_window_months": 6,
    "rolling_step_months": 1,
    "rolling_min_trades": 10,
    "rolling_profitable_fraction": 0.6,
    "rolling_max_consec_negative": 3,
    "uw_max_months": 18,
    "uw_time_fraction_cap": 0.75,
    "mc_seed": 1337,
    "include_raw_distributions": False,
}


class ValidationContractError(ValueError):
    """Raised when a producer or consumer violates the validation contract."""


def _percentile(values: Sequence[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * pct / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    return float(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower))


def _add_months(value: datetime, months: int) -> datetime:
    month = value.month - 1 + months
    year = value.year + month // 12
    month = month % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _half_year_slices(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    current = datetime(start.year, 1 if start.month <= 6 else 7, 1, tzinfo=start.tzinfo)
    slices: list[tuple[datetime, datetime]] = []
    while current <= end:
        following = _add_months(current, 6)
        slices.append((current, following))
        current = following
    return slices


def _coerce_series(data: Mapping[str, Any] | Sequence[dict], config: Mapping[str, Any]) -> PortfolioSeries:
    if isinstance(data, Mapping):
        return build_portfolio_series(data)
    if isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
        starting_balance = config.get("starting_balance")
        synthetic = {
            "starting_balance": starting_balance,
            "stake_currency": config.get("stake_currency", ""),
            "trades": list(data),
        }
        return build_portfolio_series(synthetic)
    return build_portfolio_series({})


def _drawdown(observations: Sequence[PortfolioObservation]) -> float:
    if not observations:
        return 0.0
    peak = observations[0].equity_before
    maximum = 0.0
    for observation in observations:
        peak = max(peak, observation.equity_after)
        current = (peak - observation.equity_after) / peak if peak > 0 else 1.0
        maximum = max(maximum, current)
    return maximum


def _metadata(series: PortfolioSeries) -> dict[str, Any]:
    return {
        "validation_method": VALIDATION_METHOD_VERSION,
        "equity_method": EQUITY_METHOD_VERSION,
        "starting_balance": series.starting_balance,
        "currency": series.currency,
        "observation_count": len(series.observations),
        "trade_count": sum(item.trade_count for item in series.observations),
        "start": series.observations[0].dt.isoformat() if series.observations else None,
        "end": series.observations[-1].dt.isoformat() if series.observations else None,
        "limitations": list(series.limitations),
        "warnings": list(series.warnings),
    }


def _criterion(name, value, relation, threshold, unit="fraction"):
    """Build the same predicate used for both the decision and the explanation."""
    compare = {"<=": operator.le, ">=": operator.ge, "<": operator.lt}[relation]
    return {"metric": name, "value": value, "operator": relation, "threshold": threshold,
            "unit": unit, "pass": compare(value, threshold) if value is not None else None}


def _failed(checks):
    return [reason for reason, check in checks.items() if not check["pass"]]


def _unavailable_component(name: str, series: PortfolioSeries) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "pass": None,
        "method": f"{name}.{VALIDATION_METHOD_VERSION}",
        "sample_size": {
            "observations": len(series.observations),
            "trades": sum(item.trade_count for item in series.observations),
        },
        "inputs": _metadata(series),
        "limitations": list(series.limitations),
        "flags": ["portfolio_equity_unavailable"],
        "checks": {},
    }


def time_slicing(
    data: Mapping[str, Any] | Sequence[dict], config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    cfg = {**DEFAULTS, **(config or {})}
    series = _coerce_series(data, cfg)
    if not series.available or not series.observations:
        return _unavailable_component("time_slicing", series)

    observations = series.observations
    slices: list[dict[str, Any]] = []
    for start, end in _half_year_slices(observations[0].dt, observations[-1].dt):
        selected = [item for item in observations if start <= item.dt < end]
        if not selected:
            continue
        trade_count = sum(item.trade_count for item in selected)
        thin = trade_count < cfg["slice_min_trades"]
        start_equity = selected[0].equity_before
        end_equity = selected[-1].equity_after
        profit_abs = sum(item.profit_abs for item in selected)
        slices.append(
            {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "n_observations": len(selected),
                "n_trades": trade_count,
                "profit_abs": profit_abs,
                "return": (end_equity / start_equity - 1.0) if start_equity > 0 else None,
                "dd_abs": _drawdown(selected),
                "thin": thin,
            }
        )

    valid = [item for item in slices if not item["thin"]]
    if not valid:
        result = _unavailable_component("time_slicing", series)
        result.update({"slices": slices, "flags": ["insufficient_slices"]})
        result["checks"]["insufficient_slices"] = _criterion(
            "max_trades_in_slice", max((s["n_trades"] for s in slices), default=0),
            ">=", cfg["slice_min_trades"], "trades")
        return result

    profitable_fraction = sum(item["profit_abs"] > 0 for item in valid) / len(valid)
    positive_profit = sum(max(item["profit_abs"], 0.0) for item in valid)
    profit_share_max = (
        max(max(item["profit_abs"], 0.0) / positive_profit for item in valid)
        if positive_profit > 0
        else 1.0
    )
    drawdowns = [item["dd_abs"] for item in valid]
    median_drawdown = _percentile(drawdowns, 50) or 0.0
    floor = cfg["slice_dd_outlier_floor"]
    multiple = cfg["slice_dd_outlier_multiple"] * median_drawdown
    # Outlier requires BOTH exceeding the floor and reaching the relative cutoff.
    relative_binds = multiple > floor
    checks = {
        "insufficient_profitable_slices": _criterion("frac_profitable", profitable_fraction, ">=",
                                                     cfg["slice_profitable_fraction"]),
        "profit_concentration": _criterion("profit_share_max", profit_share_max, "<=",
                                           cfg["slice_profit_share_cap"]),
        "slice_dd_outlier": _criterion("max_drawdown", max(drawdowns), "<" if relative_binds else "<=",
                                       max(floor, multiple)),
    }
    flags = _failed(checks)
    return {
        "status": "complete",
        "pass": not flags,
        "method": f"time_slicing.{VALIDATION_METHOD_VERSION}",
        "sample_size": {"slices": len(valid), "observations": len(observations)},
        "inputs": {
            **_metadata(series),
            "slice_months": 6,
            "minimum_trades": cfg["slice_min_trades"],
        },
        "limitations": list(series.limitations),
        "slices": slices,
        "frac_profitable": profitable_fraction,
        "profit_share_max": profit_share_max,
        "dd_median_abs": median_drawdown,
        "checks": checks,
        "flags": flags,
    }


def _longest_losing_streak(values: Sequence[float]) -> int:
    longest = 0
    current = 0
    for value in values:
        if value < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def _histogram(values: Sequence[float], bins: int = 30) -> dict[str, list[float | int]]:
    if not values:
        return {"centers": [], "counts": []}
    low, high = min(values), max(values)
    if math.isclose(low, high):
        return {"centers": [low], "counts": [len(values)]}
    width = (high - low) / bins
    counts = [0] * bins
    for value in values:
        index = min(int((value - low) / width), bins - 1)
        counts[index] += 1
    centers = [low + (index + 0.5) * width for index in range(bins)]
    return {"centers": centers, "counts": counts}


def _discrete_histogram(values: Sequence[int]) -> dict[str, list[int]]:
    """Count exact integer outcomes without inventing fractional bin centers."""
    if not values:
        return {"centers": [], "counts": []}
    centers = sorted(set(values))
    return {
        "centers": centers,
        "counts": [sum(value == center for value in values) for center in centers],
    }


def monte_carlo_bootstrap(
    data: Mapping[str, Any] | Sequence[dict],
    config: Mapping[str, Any] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    cfg = {**DEFAULTS, **(config or {})}
    series = _coerce_series(data, cfg)
    if not series.available:
        return _unavailable_component("monte_carlo", series)
    returns = [item.return_ratio for item in series.observations if item.return_ratio is not None]
    if len(returns) < 10:
        result = _unavailable_component("monte_carlo", series)
        result.update({"flags": ["insufficient_observations"]})
        result["checks"]["insufficient_observations"] = _criterion(
            "usable_returns", len(returns), ">=", 10, "observations")
        return result

    rng = random.Random(seed if seed is not None else cfg["mc_seed"])
    n = len(returns)
    block_len = max(5, min(10, max(1, n // 20), n))
    blocks = [returns[index : index + block_len] for index in range(n - block_len + 1)]
    path_count = max(1, int(cfg["mc_paths"]))
    grid = sorted(set(round(index * (n - 1) / min(199, n - 1)) for index in range(min(200, n))))
    grid_values: list[list[float]] = [[] for _ in grid]
    drawdowns: list[float] = []
    losing_streaks: list[int] = []

    for _ in range(path_count):
        path: list[float] = []
        while len(path) < n:
            path.extend(rng.choice(blocks))
        path = path[:n]
        equity = 1.0
        peak = 1.0
        maximum_drawdown = 0.0
        grid_index = 0
        for index, value in enumerate(path):
            equity *= 1.0 + value
            peak = max(peak, equity)
            maximum_drawdown = max(
                maximum_drawdown, (peak - equity) / peak if peak > 0 else 1.0
            )
            if grid_index < len(grid) and index == grid[grid_index]:
                grid_values[grid_index].append(equity)
                grid_index += 1
        drawdowns.append(maximum_drawdown)
        losing_streaks.append(_longest_losing_streak(path))

    observed_drawdown = series.reconstructed_drawdown or 0.0
    dd95 = _percentile(drawdowns, 95)
    dd99 = _percentile(drawdowns, 99)
    ls95 = _percentile(losing_streaks, 95)
    checks = {
        "dd_mc_95_exceeded": _criterion("dd_mc_95", dd95, "<=", min(2.0 * observed_drawdown, 0.60)),
        "dd_mc_99_exceeded": _criterion("dd_mc_99", dd99, "<=", 2.5 * observed_drawdown),
        "losing_streak_exceeded": _criterion("ls_mc_95", ls95, "<=", cfg["mc_ls_tol"], "observations"),
    }
    flags = ["mc_calc_error"] if None in (dd95, dd99, ls95) else _failed(checks)

    result: dict[str, Any] = {
        "status": "complete",
        "pass": not flags,
        "method": f"moving_block_bootstrap.{VALIDATION_METHOD_VERSION}",
        "sample_size": {
            "observations": n,
            "nonzero_observations": sum(value != 0 for value in returns),
            "paths": path_count,
        },
        "inputs": {
            **_metadata(series),
            "block_length": block_len,
            "seed": seed if seed is not None else cfg["mc_seed"],
        },
        "limitations": list(series.limitations)
        + ["The moving-block bootstrap resamples realized daily portfolio returns, not individual trades."],
        "dd_hist_abs": observed_drawdown,
        "dd_mc_05": _percentile(drawdowns, 5),
        "dd_mc_50": _percentile(drawdowns, 50),
        "dd_mc_95": dd95,
        "dd_mc_99": dd99,
        "ls_mc_50": _percentile(losing_streaks, 50),
        "ls_mc_95": ls95,
        "block_len": block_len,
        "n_paths": path_count,
        "equity_percentiles": {
            "steps": [index + 1 for index in grid],
            "p05": [_percentile(values, 5) for values in grid_values],
            "p50": [_percentile(values, 50) for values in grid_values],
            "p95": [_percentile(values, 95) for values in grid_values],
        },
        "dd_histogram": _histogram(drawdowns),
        "ls_histogram": _discrete_histogram(losing_streaks),
        "checks": checks,
        "flags": flags,
    }
    if cfg.get("include_raw_distributions"):
        result["dd_samples"] = drawdowns
        result["ls_samples"] = losing_streaks
    return result


def _underwater_metrics(observations: Sequence[PortfolioObservation]) -> dict[str, float | int]:
    if not observations:
        return {"uw_max_duration_months": 0.0, "uw_time_fraction": 0.0, "uw_count": 0}
    peak = observations[0].equity_before
    underwater_start: datetime | None = None
    durations: list[float] = []
    for observation in observations:
        peak = max(peak, observation.equity_after)
        if observation.equity_after < peak and underwater_start is None:
            underwater_start = observation.dt
        elif observation.equity_after >= peak and underwater_start is not None:
            durations.append((observation.dt - underwater_start).total_seconds())
            underwater_start = None
    if underwater_start is not None:
        durations.append((observations[-1].dt - underwater_start).total_seconds())
    total = (observations[-1].dt - observations[0].dt).total_seconds()
    return {
        "uw_max_duration_months": max(durations, default=0.0) / (30 * 86400),
        "uw_time_fraction": sum(durations) / total if total > 0 else 0.0,
        "uw_count": len(durations),
    }


def rolling_underwater(
    data: Mapping[str, Any] | Sequence[dict], config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    cfg = {**DEFAULTS, **(config or {})}
    series = _coerce_series(data, cfg)
    if not series.available or not series.observations:
        return _unavailable_component("rolling_underwater", series)
    observations = series.observations
    current = datetime(
        observations[0].dt.year,
        observations[0].dt.month,
        1,
        tzinfo=observations[0].dt.tzinfo,
    )
    windows: list[dict[str, Any]] = []
    while current <= observations[-1].dt:
        end = _add_months(current, cfg["rolling_window_months"])
        selected = [item for item in observations if current <= item.dt < end]
        if selected:
            trades = sum(item.trade_count for item in selected)
            start_equity = selected[0].equity_before
            end_equity = selected[-1].equity_after
            windows.append(
                {
                    "start": current.isoformat(),
                    "end": end.isoformat(),
                    "n_observations": len(selected),
                    "n_trades": trades,
                    "ret": (end_equity / start_equity - 1.0) if start_equity > 0 else None,
                    "dd_abs": _drawdown(selected),
                    "thin": trades < cfg["rolling_min_trades"],
                }
            )
        current = _add_months(current, cfg["rolling_step_months"])

    valid = [item for item in windows if not item["thin"] and item["ret"] is not None]
    if not valid:
        result = _unavailable_component("rolling_underwater", series)
        result.update({"windows": windows, "flags": ["insufficient_windows"]})
        result["checks"]["insufficient_windows"] = _criterion(
            "max_trades_in_window", max((w["n_trades"] for w in windows), default=0),
            ">=", cfg["rolling_min_trades"], "trades")
        return result
    profitable_fraction = sum(item["ret"] > 0 for item in valid) / len(valid)
    max_negative = 0
    current_negative = 0
    for item in valid:
        if item["ret"] <= 0:
            current_negative += 1
            max_negative = max(max_negative, current_negative)
        else:
            current_negative = 0
    underwater = _underwater_metrics(observations)
    checks = {
        "insufficient_profitable_windows": _criterion("frac_profitable", profitable_fraction, ">=",
                                                      cfg["rolling_profitable_fraction"]),
        "max_consecutive_negative_exceeded": _criterion("max_consec_neg", max_negative, "<=",
                                                        cfg["rolling_max_consec_negative"], "windows"),
        "underwater_duration_exceeded": _criterion("uw_max_duration_months", underwater["uw_max_duration_months"],
                                                   "<=", cfg["uw_max_months"], "months"),
        "underwater_fraction_exceeded": _criterion("uw_time_fraction", underwater["uw_time_fraction"],
                                                   "<=", cfg["uw_time_fraction_cap"]),
    }
    flags = _failed(checks)
    returns = [item["ret"] for item in valid]
    drawdowns = [item["dd_abs"] for item in valid]
    return {
        "status": "complete",
        "pass": not flags,
        "method": f"rolling_windows.{VALIDATION_METHOD_VERSION}",
        "sample_size": {"windows": len(valid), "observations": len(observations)},
        "inputs": {
            **_metadata(series),
            "window_months": cfg["rolling_window_months"],
            "step_months": cfg["rolling_step_months"],
            "minimum_trades": cfg["rolling_min_trades"],
        },
        "limitations": list(series.limitations),
        "windows": windows,
        "frac_profitable": profitable_fraction,
        "max_consec_neg": max_negative,
        **underwater,
        "ret_stats": {
            "median": _percentile(returns, 50),
            "p75": _percentile(returns, 75),
            "p95": _percentile(returns, 95),
        },
        "dd_stats": {
            "median": _percentile(drawdowns, 50),
            "p75": _percentile(drawdowns, 75),
            "p95": _percentile(drawdowns, 95),
        },
        "checks": checks,
        "flags": flags,
    }


def validate_result_contract(result: Mapping[str, Any]) -> None:
    """Fail loudly when a producer or consumer sees an incompatible schema."""
    if result.get("schema_version") != VALIDATION_SCHEMA_VERSION:
        raise ValidationContractError("unsupported validation schema_version")
    if result.get("status") not in {"complete", "unavailable"}:
        raise ValidationContractError("validation status is missing or invalid")
    if not isinstance(result.get("inputs"), Mapping):
        raise ValidationContractError("validation inputs must be an object")
    if not isinstance(result.get("limitations"), list):
        raise ValidationContractError("validation limitations must be a list")
    if not isinstance(result.get("warnings"), list):
        raise ValidationContractError("validation warnings must be a list")
    overall_pass = result.get("overall_pass")
    if result["status"] == "complete" and not isinstance(overall_pass, bool):
        raise ValidationContractError("complete validation requires boolean overall_pass")
    if result["status"] == "unavailable" and overall_pass is not None:
        raise ValidationContractError("unavailable validation requires null overall_pass")
    for name in ("time_slicing", "monte_carlo", "rolling_underwater"):
        component = result.get(name)
        if not isinstance(component, Mapping):
            raise ValidationContractError(f"validation component missing: {name}")
        for field in ("status", "pass", "method", "sample_size", "inputs", "limitations", "flags"):
            if field not in component:
                raise ValidationContractError(f"{name} is missing {field}")
        if component["status"] not in {"complete", "unavailable"}:
            raise ValidationContractError(f"{name} has an invalid status")
        component_pass = component["pass"]
        if component["status"] == "complete" and not isinstance(component_pass, bool):
            raise ValidationContractError(f"complete {name}.pass must be boolean")
        if component["status"] == "unavailable" and component_pass is not None:
            raise ValidationContractError(f"unavailable {name}.pass must be null")
        if not isinstance(component["sample_size"], Mapping):
            raise ValidationContractError(f"{name}.sample_size must be an object")
        if not isinstance(component["inputs"], Mapping):
            raise ValidationContractError(f"{name}.inputs must be an object")
        if not isinstance(component["limitations"], list):
            raise ValidationContractError(f"{name}.limitations must be a list")
        if not isinstance(component["flags"], list):
            raise ValidationContractError(f"{name}.flags must be a list")


def run_all(
    data: Mapping[str, Any] | Sequence[dict],
    config: Mapping[str, Any] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Run and validate the canonical three-test robustness contract."""
    cfg = {**DEFAULTS, **(config or {})}
    series = _coerce_series(data, cfg)
    time_result = time_slicing(data, cfg)
    monte_carlo_result = monte_carlo_bootstrap(data, cfg, seed=seed)
    rolling_result = rolling_underwater(data, cfg)
    statuses = {
        time_result["status"], monte_carlo_result["status"], rolling_result["status"]
    }
    status = "complete" if statuses == {"complete"} else "unavailable"
    result = {
        "schema_version": VALIDATION_SCHEMA_VERSION,
        "method_version": VALIDATION_METHOD_VERSION,
        "status": status,
        "overall_pass": (
            bool(time_result["pass"] and monte_carlo_result["pass"] and rolling_result["pass"])
            if status == "complete"
            else None
        ),
        "inputs": _metadata(series),
        "limitations": list(series.limitations),
        "warnings": list(series.warnings),
        "time_slicing": time_result,
        "monte_carlo": monte_carlo_result,
        "rolling_underwater": rolling_result,
    }
    validate_result_contract(result)
    return result
