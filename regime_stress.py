"""Market-regime, activity, concentration, and incremental-cost diagnostics."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping
import math

import pandas as pd

from activity_analysis import _parse_datetime, build_activity_analysis
from btc_benchmark import load_btc_daily


SCHEMA_VERSION = "stratscorer.regime-stress.v2"
COST_SCENARIOS_BPS = (0, 5, 10, 20, 50)


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _date(value: Any) -> pd.Timestamp | None:
    try:
        stamp = _parse_datetime(value)
        return pd.Timestamp(stamp).normalize() if stamp else None
    except (ValueError, OverflowError, OSError):
        return None


def _profit_factor(values: list[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = abs(sum(value for value in values if value < 0))
    return gains / losses if losses > 0 else None


def _max_drawdown(profits_by_day: dict[pd.Timestamp, float], starting_balance: float) -> float:
    equity = peak = starting_balance
    maximum = 0.0
    for profit in (profits_by_day[key] for key in sorted(profits_by_day)):
        equity += profit
        peak = max(peak, equity)
        maximum = max(maximum, (peak - equity) / peak if peak > 0 else 1.0)
    return maximum * 100


def _classify_btc(btc: pd.DataFrame) -> pd.DataFrame:
    frame = btc.copy()
    returns = frame["close"].pct_change()
    frame["return_30d"] = frame["close"].pct_change(30)
    frame["volatility_30d"] = returns.rolling(30, min_periods=20).std(ddof=1) * math.sqrt(365.25)
    frame["ema_90"] = frame["close"].ewm(span=90, adjust=False, min_periods=30).mean()
    frame["trend_regime"] = "no_data"
    trend_ready = frame["ema_90"].notna() & frame["return_30d"].notna()
    frame.loc[trend_ready, "trend_regime"] = "ranging"
    frame.loc[(frame["close"] > frame["ema_90"]) & (frame["return_30d"] > 0.03), "trend_regime"] = "bullish"
    frame.loc[(frame["close"] < frame["ema_90"]) & (frame["return_30d"] < -0.03), "trend_regime"] = "bearish"
    # Expanding quantiles use only information available on or before each date.
    low = frame["volatility_30d"].expanding(min_periods=60).quantile(0.25)
    high = frame["volatility_30d"].expanding(min_periods=60).quantile(0.75)
    frame["volatility_regime"] = "no_data"
    volatility_ready = frame["volatility_30d"].notna() & low.notna() & high.notna()
    frame.loc[volatility_ready, "volatility_regime"] = "normal"
    frame.loc[frame["volatility_30d"] < low, "volatility_regime"] = "low"
    frame.loc[frame["volatility_30d"] > high, "volatility_regime"] = "high"
    frame["btc_drawdown_pct"] = (frame["close"] / frame["close"].cummax() - 1.0) * 100
    return frame


def _coverage(strategy, dates, reasons, basis):
    start = _date(strategy.get("backtest_start"))
    end = _date(strategy.get("backtest_end"))
    trades = strategy.get("trades") or []
    total = len(trades)
    if start and end and end > start and _parse_datetime(strategy["backtest_end"]) == end:
        if not any(_date(t.get("close_date") or t.get("close_timestamp")) == end for t in trades):
            end -= pd.Timedelta(days=1)
    excluded = sum(reasons.values())
    days = (end - start).days + 1 if start and end and end >= start else None
    first, last, observed = start, end, days
    if dates is not None:
        selected = dates
        if start:
            selected = selected[selected >= start]
        if end:
            selected = selected[selected <= end]
        first, last = (selected[0], selected[-1]) if len(selected) else (None, None)
        observed = len(selected)

    def iso(day):
        return day.date().isoformat() if day is not None else None

    return {
        "basis": basis, "requested_start": iso(start), "requested_end": iso(end),
        "effective_start": iso(first), "effective_end": iso(last),
        "total_trade_count": total, "included_trade_count": total - excluded,
        "excluded_trade_count": excluded, "exclusion_reasons": dict(reasons),
        "coverage_pct": (total - excluded) * 100 / total if total else None,
        "time_coverage_pct": observed * 100 / days if days else None,
        "partial": bool(excluded or not total or not days or observed != days),
    }


def _trade_rows(strategy, regimes):
    rows, costs = [], []
    missing, unpriced = Counter(), Counter()
    outside = 0
    for trade in strategy.get("trades") or []:
        opened = _date(trade.get("open_date") or trade.get("open_timestamp"))
        closed = _date(trade.get("close_date") or trade.get("close_timestamp"))
        profit = _number(trade.get("profit_abs"), None)
        if closed is None or profit is None:
            reason = "invalid_close" if closed is None else "missing_profit"
            missing[reason] += 1
            unpriced[reason] += 1
            continue
        row = dict(open_date=opened, close_date=closed, profit_abs=profit,
                   pair=str(trade.get("pair") or "Unknown"),
                   profit_ratio=_number(trade.get("profit_ratio"), profit))
        cost = _number(trade.get("amount")) * _number(trade.get("open_rate"))
        if cost <= 0:
            cost = _number(trade.get("stake_amount"))
        if cost > 0 and math.isfinite(cost):
            costs.append(dict(row, cost_base=cost))
        else:
            unpriced["missing_notional"] += 1
        if opened is None or opened > closed:
            missing["invalid_open"] += 1
        elif opened not in regimes.index:
            missing["missing_btc_open_day"] += 1
        else:
            market = regimes.loc[opened]
            rows.append(dict(row, trend=str(market["trend_regime"]),
                             volatility=str(market["volatility_regime"])))
            outside += int(closed not in regimes.index)
    coverage = _coverage(strategy, regimes.index, missing, "BTC on UTC entry day")
    coverage["included_closes_without_btc"] = outside
    cost_coverage = _coverage(strategy, None, unpriced, "UTC close, profit and entry notional or stake")
    return rows, costs, coverage, cost_coverage


def _aggregate(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row[key])].append(row)
    output = []
    for label, members in sorted(groups.items()):
        profits = [item["profit_abs"] for item in members]
        ratios = [item["profit_ratio"] for item in members]
        output.append({
            "label": label,
            "trade_count": len(members),
            "win_rate_pct": sum(value > 0 for value in ratios) / len(ratios) * 100,
            "total_profit_abs": sum(profits),
            "expectancy_abs": sum(profits) / len(profits),
            "profit_factor": _profit_factor(profits),
        })
    return output


def build_regime_stress(
    strategy: Mapping[str, Any], timeframe: str, btc_path: str | Path
) -> dict[str, Any]:
    """Build diagnostics from one stored result and the local BTC daily benchmark."""
    btc = _classify_btc(load_btc_daily(btc_path))
    rows, costs, coverage, cost_coverage = _trade_rows(strategy, btc)
    starting_balance = _number(strategy.get("starting_balance"))

    cost_stress = []
    total_notional = sum(item["cost_base"] for item in costs)
    cost_profit = sum(item["profit_abs"] for item in costs)
    for bps in COST_SCENARIOS_BPS if costs else ():
        adjusted = [item["profit_abs"] - item["cost_base"] * bps / 10_000 for item in costs]
        by_day: dict[pd.Timestamp, float] = defaultdict(float)
        for item, profit in zip(costs, adjusted):
            by_day[item["close_date"]] += profit
        total = sum(adjusted)
        cost_stress.append({
            "additional_round_trip_bps": bps,
            "total_profit_abs": total,
            "total_return_pct": total / starting_balance * 100 if starting_balance > 0 else None,
            "expectancy_abs": total / len(adjusted),
            "profit_factor": _profit_factor(adjusted),
            "max_realized_drawdown_pct": _max_drawdown(by_day, starting_balance) if starting_balance > 0 else None,
        })

    base_profit = sum(item["profit_abs"] for item in rows)
    stresses = []
    if rows:
        sorted_winners = sorted((item for item in rows if item["profit_abs"] > 0), key=lambda item: item["profit_abs"], reverse=True)
        scenarios = [("Remove largest winner", sorted_winners[:1]), ("Remove five largest winners", sorted_winners[:5])]
        for field, label in (("pair", "Remove strongest pair"), ("trend", "Remove strongest BTC trend regime")):
            totals: dict[str, float] = defaultdict(float)
            for item in rows:
                totals[item[field]] += item["profit_abs"]
            strongest = max(totals, key=totals.get)
            scenarios.append((f"{label}: {strongest}", [item for item in rows if item[field] == strongest]))
        months: dict[str, float] = defaultdict(float)
        for item in rows:
            months[item["close_date"].strftime("%Y-%m")] += item["profit_abs"]
        best_month = max(months, key=months.get)
        scenarios.append((f"Remove strongest month: {best_month}", [item for item in rows if item["close_date"].strftime("%Y-%m") == best_month]))
        for label, removed in scenarios:
            remaining = base_profit - sum(item["profit_abs"] for item in removed)
            stresses.append({
                "scenario": label,
                "removed_trades": len(removed),
                "remaining_profit_abs": remaining,
                "profit_retained_pct": remaining / base_profit * 100 if base_profit != 0 else None,
            })

    activity = build_activity_analysis(dict(strategy), timeframe, mode="calendar")
    activity_rows = []
    activity_matrix: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for period in activity.get("periods", []):
        start, end = _date(period["start"]), _date(period["end"])
        selected = [item for item in rows if start <= item["open_date"] < end]
        trend_counts: dict[str, int] = defaultdict(int)
        for item in selected:
            trend_counts[item["trend"]] += 1
            activity_matrix[period["classification"]][item["trend"]] += 1
        activity_rows.append({
            "start": period["start"],
            "end": period["end"],
            "classification": period["classification"],
            "trade_count": period["trade_count"],
            "expectancy_abs": period["expectancy_abs"],
            "dominant_btc_trend": max(trend_counts, key=trend_counts.get) if trend_counts else "no_data",
        })

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "complete",
        "coverage": coverage,
        "cost_coverage": cost_coverage,
        "methodology": {
            "trade_regime_date": "Trade open date (UTC)",
            "trend": "Bullish/bearish requires price above/below trailing 90-day EMA and 30-day return beyond +/-3%; otherwise ranging.",
            "volatility": "Trailing 30-day annualized volatility against expanding 25th/75th percentiles using only prior and current observations.",
            "cost": "Incremental round-trip basis points deducted once from each trade's gross entry notional (or stake when notional is unavailable); recorded Freqtrade costs remain included.",
            "activity": activity.get("thresholds", {}).get("explanation") if activity.get("thresholds") else None,
        },
        "summary": {
            "trade_count": len(rows),
            "base_profit_abs": base_profit if rows else None,
            "break_even_additional_round_trip_bps": cost_profit / total_notional * 10_000 if total_notional > 0 else None,
            "cost_base_coverage_pct": cost_coverage["coverage_pct"],
            "cost_profit_abs": cost_profit if costs else None,
            "activity_classifications": activity.get("summary", {}).get("classification_counts", {}),
        },
        "regime_performance": {
            "trend": _aggregate(rows, "trend"),
            "volatility": _aggregate(rows, "volatility"),
        },
        "cost_stress": cost_stress,
        "dependency_stress": stresses,
        "activity_periods": activity_rows,
        "activity_regime_matrix": {key: dict(value) for key, value in activity_matrix.items()},
        "warnings": [
            "Regimes are descriptive BTC context, not entry filters or proof that BTC caused strategy results.",
            "Cost stress adds hypothetical costs on top of costs already recorded by Freqtrade; it does not model missed fills, funding, or latency.",
            "All strategy values come from the existing stored backtest; no additional Freqtrade runs are performed.",
            *([f"Partial BTC entry coverage. {len(rows)} trades included."] if coverage["partial"] else []),
            *([f"Partial cost stress. {len(costs)} trades priced."] if cost_coverage["partial"] else []),
            *activity.get("warnings", []),
        ],
    }
