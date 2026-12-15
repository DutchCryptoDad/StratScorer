"""Robust trade-activity period analysis for stored Freqtrade results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import statistics
from typing import Any, Iterable


SCHEMA_VERSION = "stratscorer.activity.v1"
METHOD_VERSION = "robust-count-mad-percentile-v1"
MIN_WINDOWS = 8
MIN_TRADES = 20


@dataclass(frozen=True)
class ActivityFilters:
    pair: str = "all"
    direction: str = "all"
    outcome: str = "all"


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value) / 1000 if float(value) > 10_000_000_000 else float(value)
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    text = str(value).strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _percentile(values: Iterable[float], percentile: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def timeframe_minutes(timeframe: str) -> int:
    """Convert a Freqtrade timeframe to minutes, rejecting unknown units."""
    text = str(timeframe or "").strip().lower()
    if len(text) < 2 or not text[:-1].isdigit():
        raise ValueError("Unsupported timeframe")
    amount = int(text[:-1])
    if amount <= 0:
        raise ValueError("Unsupported timeframe")
    multipliers = {"m": 1, "h": 60, "d": 1440, "w": 10080}
    if text[-1] not in multipliers:
        raise ValueError("Unsupported timeframe")
    return amount * multipliers[text[-1]]


def default_window_days(timeframe: str) -> int:
    """Select a readable activity window appropriate to candle granularity."""
    minutes = timeframe_minutes(timeframe)
    if minutes <= 15:
        return 7
    if minutes <= 60:
        return 14
    if minutes <= 240:
        return 30
    if minutes <= 720:
        return 60
    return 90


def window_choices(timeframe: str) -> list[int]:
    default = default_window_days(timeframe)
    candidates = {max(1, default // 2), default, default * 2, default * 4}
    return sorted(min(730, candidate) for candidate in candidates)


def _matches_filters(trade: dict[str, Any], filters: ActivityFilters) -> bool:
    if filters.pair != "all" and str(trade.get("pair")) != filters.pair:
        return False
    is_short = bool(trade.get("is_short", False))
    if filters.direction == "long" and is_short:
        return False
    if filters.direction == "short" and not is_short:
        return False
    profit = _float(trade.get("profit_abs"), None)
    if profit is None:
        return filters.outcome == "all"
    if filters.outcome == "breakeven":
        return profit == 0
    if filters.outcome == "profitable" and profit <= 0:
        return False
    if filters.outcome == "losing" and profit >= 0:
        return False
    return True


def _period_bounds(start: datetime, end: datetime, days: int, mode: str):
    width = timedelta(days=days)
    step = width if mode == "calendar" else timedelta(days=max(1, days // 4))
    cursor = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while cursor < end:
        period_end = min(cursor + width, end)
        yield cursor, period_end
        cursor += step


def _no_data_response(timeframe: str, filters: ActivityFilters, warning: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "method_version": METHOD_VERSION,
        "status": "no_data",
        "timeframe": timeframe,
        "filters": filters.__dict__,
        "available_pairs": [],
        "periods": [],
        "summary": {"period_count": 0, "trade_count": 0},
        "thresholds": None,
        "warnings": [warning],
    }


def build_activity_analysis(
    strategy_result: dict[str, Any],
    timeframe: str,
    *,
    pair: str = "all",
    direction: str = "all",
    outcome: str = "all",
    mode: str = "calendar",
    window_days: int | None = None,
) -> dict[str, Any]:
    """Build activity periods and robust relative frequency classifications."""
    if direction not in {"all", "long", "short"}:
        raise ValueError("direction must be all, long, or short")
    if outcome not in {"all", "profitable", "losing", "breakeven"}:
        raise ValueError("outcome must be all, profitable, losing or breakeven")
    if mode not in {"calendar", "rolling"}:
        raise ValueError("mode must be calendar or rolling")
    filters = ActivityFilters(pair=pair or "all", direction=direction, outcome=outcome)
    timeframe_minutes(timeframe)
    days = default_window_days(timeframe) if window_days is None else int(window_days)
    if days < 1 or days > 730:
        raise ValueError("window_days must be between 1 and 730")

    raw_trades = strategy_result.get("trades") or []
    available_pairs = sorted({str(item.get("pair")) for item in raw_trades if item.get("pair")})
    if filters.pair != "all" and filters.pair not in available_pairs:
        raise ValueError("pair is not present in this result")

    start = _parse_datetime(strategy_result.get("backtest_start"))
    end = _parse_datetime(strategy_result.get("backtest_end"))
    parsed_trades: list[tuple[datetime, dict[str, Any]]] = []
    ignored_dates = 0
    for trade in raw_trades:
        opened = _parse_datetime(trade.get("open_date")) or _parse_datetime(trade.get("open_timestamp"))
        if opened is None:
            ignored_dates += 1
            continue
        parsed_trades.append((opened, trade))
    if start is None and parsed_trades:
        start = min(item[0] for item in parsed_trades)
    if end is None and parsed_trades:
        end = max(item[0] for item in parsed_trades) + timedelta(days=1)
    if start is None or end is None or end <= start:
        return _no_data_response(timeframe, filters, "Backtest boundaries and usable trade dates are unavailable.")

    selected = [(opened, trade) for opened, trade in parsed_trades if _matches_filters(trade, filters)]
    periods: list[dict[str, Any]] = []
    for period_start, period_end in _period_bounds(start, end, days, mode):
        members = [trade for opened, trade in selected if period_start <= opened < period_end]
        profits_ratio = [_float(trade.get("profit_ratio")) for trade in members]
        profits_abs = [_float(trade.get("profit_abs")) for trade in members]
        known = [value for trade in members if (value := _float(trade.get("profit_abs"), None)) is not None]
        wins = sum(value > 0 for value in known)
        trade_count = len(members)
        periods.append({
            "start": period_start.isoformat(),
            "end": period_end.isoformat(),
            "trade_count": trade_count,
            "wins": wins,
            "losses": sum(value < 0 for value in known),
            "draws": known.count(0),
            "unknown_outcomes": trade_count - len(known),
            "win_rate": wins / len(known) if known else None,
            "total_profit_abs": sum(profits_abs),
            "total_profit_ratio": sum(profits_ratio),
            "expectancy_abs": statistics.fmean(profits_abs) if profits_abs else None,
            "expectancy_ratio": statistics.fmean(profits_ratio) if profits_ratio else None,
            "classification": "normal",
            "market_context": {"status": "not_requested"},
        })

    if not periods:
        return _no_data_response(timeframe, filters, "The backtest range produced no analysis windows.")

    counts = [period["trade_count"] for period in periods]
    median = statistics.median(counts)
    mad = statistics.median(abs(value - median) for value in counts)
    robust_sigma = 1.4826 * mad
    q25 = _percentile(counts, 0.25)
    q75 = _percentile(counts, 0.75)
    q10 = _percentile(counts, 0.10)
    q90 = _percentile(counts, 0.90)
    if mad == 0 and len(set(counts)) > 1:
        # Sparse strategies commonly have a zero median/MAD. In that case the
        # 10th/90th percentiles distinguish genuine bursts from any non-zero bin.
        busy_threshold = max(median + 1.0, q90)
        quiet_threshold = min(median - 1.0, q10)
    else:
        busy_threshold = max(median + 1.0, q75, median + 1.5 * robust_sigma)
        quiet_threshold = min(median - 1.0, q25, median - 1.5 * robust_sigma)
    busy_count = max(1, math.ceil(busy_threshold))
    quiet_count = max(0, math.floor(quiet_threshold))
    sufficient = len(periods) >= MIN_WINDOWS and len(selected) >= MIN_TRADES

    classification_counts = {
        "busy_profitable": 0,
        "busy_unprofitable": 0,
        "quiet": 0,
        "normal": 0,
        "no_data": 0,
    }
    for period in periods:
        count = period["trade_count"]
        if count >= busy_count:
            classification = (
                "busy_profitable"
                if (period["expectancy_ratio"] or 0.0) > 0
                else "busy_unprofitable"
            )
        elif count <= quiet_count:
            classification = "quiet"
        else:
            classification = "normal"
        period["classification"] = classification
        classification_counts[classification] += 1

    warnings = []
    if not sufficient:
        warnings.append(
            f"Descriptive only: robust interpretation requires at least {MIN_WINDOWS} windows and "
            f"{MIN_TRADES} filtered trades; this selection has {len(periods)} windows and {len(selected)} trades."
        )
    if ignored_dates:
        warnings.append(f"Ignored {ignored_dates} trade(s) with an invalid or missing open date.")
    if mode == "rolling":
        warnings.append("Rolling windows overlap; period totals must not be added together.")

    return {
        "schema_version": SCHEMA_VERSION,
        "method_version": METHOD_VERSION,
        "status": "complete" if sufficient else "descriptive_only",
        "timeframe": timeframe,
        "stake_currency": str(strategy_result.get("stake_currency") or "").strip() or None,
        "window": {
            "mode": mode,
            "days": days,
            "step_days": days if mode == "calendar" else max(1, days // 4),
            "alignment": "UTC midnight at the backtest start date",
            "default_days": default_window_days(timeframe),
            "choices": window_choices(timeframe),
        },
        "filters": filters.__dict__,
        "available_pairs": available_pairs,
        "periods": periods,
        "summary": {
            "period_count": len(periods),
            "trade_count": len(selected),
            "classification_counts": classification_counts,
            "backtest_start": start.isoformat(),
            "backtest_end": end.isoformat(),
        },
        "thresholds": {
            "median_trades": median,
            "mad": mad,
            "robust_sigma": robust_sigma,
            "q25": q25,
            "q75": q75,
            "q10": q10,
            "q90": q90,
            "busy_min_trades": busy_count,
            "quiet_max_trades": quiet_count,
            "minimum_windows": MIN_WINDOWS,
            "minimum_filtered_trades": MIN_TRADES,
            "statistically_eligible": sufficient,
            "explanation": (
                "Busy begins at the stricter of the 75th percentile or median plus 1.5 robust standard "
                "deviations (MAD scaled by 1.4826), and always above the median. If MAD is zero, the "
                "10th/90th percentiles are used instead. Quiet uses the matching lower rule. Busy "
                "profitability is determined by mean realized profit ratio per trade."
            ),
        },
        "warnings": warnings,
    }
