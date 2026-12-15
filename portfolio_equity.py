"""Versioned portfolio-equity and chart-data contract for Freqtrade results.

Freqtrade result JSON does not currently expose a mark-to-market wallet curve.
This module therefore reconstructs a *realized* daily equity series from the
engine-emitted daily absolute P&L and keeps Freqtrade's drawdown summary beside
that diagnostic curve.  Trade percentages are never treated as full-wallet
returns.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence


CHART_SCHEMA_VERSION = "stratscorer.chart.v2"
EQUITY_METHOD_VERSION = "freqtrade-realized-daily-pnl.v2"
DEFAULT_DRAWDOWN_TOLERANCE = 0.005  # 0.5 percentage points


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if value in (None, ""):
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except ValueError:
        for pattern in ("%d/%m/%Y", "%Y%m%d"):
            try:
                return datetime.strptime(text, pattern)
            except ValueError:
                continue
    return None


def _iso_date(value: datetime) -> str:
    return value.date().isoformat()


@dataclass(frozen=True)
class PortfolioObservation:
    """One realized portfolio P&L observation."""

    dt: datetime
    profit_abs: float
    trade_count: int
    equity_before: float
    equity_after: float
    return_ratio: float | None


@dataclass(frozen=True)
class PortfolioSeries:
    """Realized portfolio series plus engine summary and limitations."""

    available: bool
    starting_balance: float | None
    final_balance: float | None
    currency: str
    observations: tuple[PortfolioObservation, ...]
    start_date: datetime | None
    reconstructed_drawdown: float | None
    engine_drawdown: float | None
    engine_drawdown_field: str | None
    warnings: tuple[str, ...]
    limitations: tuple[str, ...]


def extract_strategy_result(payload: Mapping[str, Any], strategy_name: str | None = None) -> dict:
    """Return one strategy result from a Freqtrade result payload."""
    strategy_block = payload.get("strategy")
    if not isinstance(strategy_block, Mapping) or not strategy_block:
        raise ValueError("Freqtrade payload does not contain strategy results")
    if strategy_name is None:
        if len(strategy_block) != 1:
            raise ValueError("Select exactly one archived strategy")
        strategy_name = next(iter(strategy_block))
    result = strategy_block.get(strategy_name)
    if not isinstance(result, Mapping):
        raise ValueError("Freqtrade strategy result is not an object")
    return dict(result)


def _trade_counts(strategy: Mapping[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    trades = strategy.get("trades")
    if not isinstance(trades, Sequence) or isinstance(trades, (str, bytes)):
        return counts
    for trade in trades:
        if not isinstance(trade, Mapping):
            continue
        dt = _parse_datetime(trade.get("close_date") or trade.get("open_date"))
        if dt is not None:
            key = _iso_date(dt)
            counts[key] = counts.get(key, 0) + 1
    return counts


def _daily_profit_rows(strategy: Mapping[str, Any]) -> tuple[list[tuple[datetime, float]], str]:
    rows: dict[str, tuple[datetime, float]] = {}

    daily_profit = strategy.get("daily_profit")
    if isinstance(daily_profit, Sequence) and not isinstance(daily_profit, (str, bytes)):
        for item in daily_profit:
            if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) < 2:
                continue
            dt = _parse_datetime(item[0])
            pnl = _finite_number(item[1])
            if dt is None or pnl is None:
                continue
            key = _iso_date(dt)
            previous = rows.get(key)
            rows[key] = (dt, pnl + (previous[1] if previous else 0.0))
        if rows:
            return sorted(rows.values()), "daily_profit"

    periodic = strategy.get("periodic_breakdown")
    day_rows = periodic.get("day") if isinstance(periodic, Mapping) else None
    if isinstance(day_rows, Sequence) and not isinstance(day_rows, (str, bytes)):
        for item in day_rows:
            if not isinstance(item, Mapping):
                continue
            dt = _parse_datetime(item.get("date"))
            pnl = _finite_number(item.get("profit_abs"))
            if dt is None or pnl is None:
                continue
            key = _iso_date(dt)
            previous = rows.get(key)
            rows[key] = (dt, pnl + (previous[1] if previous else 0.0))
        if rows:
            return sorted(rows.values()), "periodic_breakdown.day"

    trades = strategy.get("trades")
    if isinstance(trades, Sequence) and not isinstance(trades, (str, bytes)):
        for trade in trades:
            if not isinstance(trade, Mapping):
                continue
            dt = _parse_datetime(trade.get("close_date"))
            pnl = _finite_number(trade.get("profit_abs"))
            if dt is None or pnl is None:
                continue
            key = _iso_date(dt)
            previous = rows.get(key)
            rows[key] = (dt, pnl + (previous[1] if previous else 0.0))
    return sorted(rows.values()), "trades.profit_abs_by_close_day"


def build_portfolio_series(
    strategy: Mapping[str, Any],
    *,
    drawdown_tolerance: float = DEFAULT_DRAWDOWN_TOLERANCE,
) -> PortfolioSeries:
    """Build a realized daily portfolio series without trade-return compounding."""
    warnings: list[str] = []
    limitations = [
        "Realized daily equity uses closed/forced-trade absolute P&L; the Freqtrade result does not expose a mark-to-market wallet series.",
        "Open-position drawdown requires mark-to-market equity and is unavailable here.",
    ]
    starting_balance = _finite_number(strategy.get("starting_balance"))
    if starting_balance is None or starting_balance <= 0:
        return PortfolioSeries(
            available=False,
            starting_balance=starting_balance,
            final_balance=None,
            currency=str(strategy.get("stake_currency") or ""),
            observations=(),
            start_date=_parse_datetime(strategy.get("backtest_start")),
            reconstructed_drawdown=None,
            engine_drawdown=None,
            engine_drawdown_field=None,
            warnings=("A positive Freqtrade starting_balance is required.",),
            limitations=tuple(limitations),
        )

    daily_rows, source = _daily_profit_rows(strategy)
    if not daily_rows:
        return PortfolioSeries(
            available=False,
            starting_balance=starting_balance,
            final_balance=starting_balance,
            currency=str(strategy.get("stake_currency") or ""),
            observations=(),
            start_date=_parse_datetime(strategy.get("backtest_start")),
            reconstructed_drawdown=0.0,
            engine_drawdown=None,
            engine_drawdown_field=None,
            warnings=("No usable daily or trade-close absolute P&L observations were found.",),
            limitations=tuple(limitations),
        )

    counts = _trade_counts(strategy)
    equity = starting_balance
    peak = starting_balance
    max_drawdown = 0.0
    observations: list[PortfolioObservation] = []
    non_positive = False
    for dt, profit_abs in daily_rows:
        before = equity
        after = before + profit_abs
        return_ratio = profit_abs / before if before > 0 else None
        if before <= 0 or after <= 0:
            non_positive = True
        equity = after
        peak = max(peak, equity)
        drawdown = (peak - equity) / peak if peak > 0 else 1.0
        max_drawdown = max(max_drawdown, drawdown)
        observations.append(
            PortfolioObservation(
                dt=dt,
                profit_abs=profit_abs,
                trade_count=counts.get(_iso_date(dt), 0),
                equity_before=before,
                equity_after=after,
                return_ratio=return_ratio,
            )
        )

    if non_positive:
        warnings.append("Realized equity reached zero or below; percentage-return validation is unavailable after that point.")

    reported_final = _finite_number(strategy.get("final_balance"))
    if reported_final is not None:
        final_tolerance = max(0.01, abs(reported_final) * 1e-8)
        if abs(reported_final - equity) > final_tolerance:
            warnings.append(
                f"Reconstructed final balance differs from Freqtrade by {abs(reported_final - equity):.8f}."
            )

    engine_drawdown = None
    engine_field = None
    # max_drawdown_account is the value shown in the StratScorer KPI. Prefer it
    # for parity; retain max_relative_drawdown as a fallback for older exports.
    for field in ("max_drawdown_account", "max_relative_drawdown"):
        value = _finite_number(strategy.get(field))
        if value is not None:
            engine_drawdown = abs(value)
            engine_field = field
            break
    if engine_drawdown is not None and abs(engine_drawdown - max_drawdown) > drawdown_tolerance:
        warnings.append(
            "Realized daily drawdown differs from Freqtrade engine drawdown by "
            f"{abs(engine_drawdown - max_drawdown) * 100:.2f} percentage points."
        )

    left_open = strategy.get("left_open_trades")
    if isinstance(left_open, Sequence) and not isinstance(left_open, (str, bytes)) and left_open:
        warnings.append(f"Freqtrade reports {len(left_open)} left-open trade(s); open exposure is unmeasured.")

    limitations.append(f"Realized P&L source: {source}.")
    return PortfolioSeries(
        available=not non_positive,
        starting_balance=starting_balance,
        final_balance=equity,
        currency=str(strategy.get("stake_currency") or ""),
        observations=tuple(observations),
        start_date=_parse_datetime(strategy.get("backtest_start")) or observations[0].dt,
        reconstructed_drawdown=max_drawdown,
        engine_drawdown=engine_drawdown,
        engine_drawdown_field=engine_field,
        warnings=tuple(warnings),
        limitations=tuple(limitations),
    )


def _drawdown_payload(points: list[dict[str, Any]]) -> dict[str, Any]:
    peak = -math.inf
    curve: list[dict[str, Any]] = []
    cycles: list[dict[str, Any]] = []
    active: dict[str, Any] | None = None
    for point in points:
        balance = float(point["balance"])
        if balance >= peak:
            if active and active.get("trough"):
                cycles.append(active["trough"])
            peak = balance
            active = None
        drawdown = ((peak - balance) / peak * 100.0) if peak > 0 else 100.0
        row = {"date": point["date"], "drawdown": drawdown, "peak": peak, "balance": balance}
        curve.append(row)
        if drawdown > 0:
            if active is None:
                active = {"trough": row}
            elif drawdown > active["trough"]["drawdown"]:
                active["trough"] = row
    if active and active.get("trough"):
        cycles.append(active["trough"])
    cycles.sort(key=lambda item: item["drawdown"], reverse=True)
    average = sum(item["drawdown"] for item in cycles) / len(cycles) if cycles else 0.0
    return {
        "curve": curve,
        "statistics": {
            "largest": cycles[0] if len(cycles) > 0 else None,
            "secondLargest": cycles[1] if len(cycles) > 1 else None,
            "thirdLargest": cycles[2] if len(cycles) > 2 else None,
            "average": average,
            "maxFromPeak": cycles[0]["drawdown"] if cycles else 0.0,
            "totalCycles": len(cycles),
        },
    }


def _drawdown_metrics(strategy, series):
    """Distinguish peak-to-trough amount and percentage on two realized paths."""
    initial = series.starting_balance
    start = series.start_date
    if not start or not initial or initial <= 0:
        return None

    def maxima(events):
        peak = initial
        peak_time = start
        absolute = relative = None
        for stamp, balance in events:
            if balance > peak:
                peak, peak_time = balance, stamp
            amount = peak - balance
            pct = amount * 100 / peak
            if absolute is None or amount > absolute["amount"] or pct > relative["pct"]:
                row = {"peak": peak, "trough": balance, "amount": amount, "pct": pct,
                       "peak_utc": peak_time.isoformat(), "trough_utc": stamp.isoformat()}
                if absolute is None or amount > absolute["amount"]:
                    absolute = row
                if relative is None or pct > relative["pct"]:
                    relative = row
        return absolute, relative

    trades = []
    for trade in strategy.get("trades") or []:
        stamp = _parse_datetime(trade.get("close_date"))
        change = _finite_number(trade.get("profit_abs"))
        if stamp is None or change is None:
            trades.clear()
            break
        trades.append((stamp, change))
    balance = initial
    balances = []
    for stamp, change in sorted(trades, key=lambda event: event[0]):
        balance += change
        balances.append((stamp, balance))
    absolute, relative = maxima(balances)
    _, daily = maxima((obs.dt, obs.equity_after) for obs in series.observations)
    end = _parse_datetime(strategy.get("backtest_end"))
    return {
        "start_utc": start.isoformat(), "end_utc": end.isoformat() if end else None,
        "currency": series.currency, "source": "Realized P&L, equal closes in archive order",
        "trade_absolute": absolute, "trade_relative": relative, "daily_relative": daily,
        "mark_to_market": None,
    }


def build_chart_data(strategy: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize the shared browser/Word realized-equity chart contract."""
    series = build_portfolio_series(strategy)
    if series.starting_balance is None:
        equity_points: list[dict[str, Any]] = []
    else:
        initial_date = series.start_date or (series.observations[0].dt if series.observations else None)
        equity_points = []
        if initial_date is not None:
            equity_points.append(
                {
                    "date": initial_date.isoformat(),
                    "balance": series.starting_balance,
                    "profit_abs": 0.0,
                    "profit_pct": 0.0,
                }
            )
        for observation in series.observations:
            equity_points.append(
                {
                    "date": observation.dt.isoformat(),
                    "balance": observation.equity_after,
                    "profit_abs": observation.profit_abs,
                    "profit_pct": (
                        (observation.equity_after / series.starting_balance - 1.0) * 100.0
                        if series.starting_balance > 0
                        else None
                    ),
                }
            )

    monthly: list[dict[str, Any]] = []
    by_month: dict[str, list[PortfolioObservation]] = {}
    for observation in series.observations:
        by_month.setdefault(observation.dt.strftime("%Y-%m"), []).append(observation)
    for month, observations in sorted(by_month.items()):
        start = observations[0].equity_before
        end = observations[-1].equity_after
        pnl = sum(item.profit_abs for item in observations)
        monthly.append(
            {
                "month": month,
                "profit_abs": pnl,
                "return_pct": (pnl / start * 100.0) if start > 0 else None,
                "starting_balance": start,
                "ending_balance": end,
                "trade_count": sum(item.trade_count for item in observations),
            }
        )

    # Only observed days with a defined opening balance. Never include the chart seed.
    returns = [obs.return_ratio for obs in series.observations] if series.available else []
    if None in returns:
        returns = []
    return {
        "best_day_ratio": max(returns, default=None),
        "worst_day_ratio": min(returns, default=None),
        "schema_version": CHART_SCHEMA_VERSION,
        "status": "complete" if series.available else "unavailable",
        "methodology": {
            "version": EQUITY_METHOD_VERSION,
            "label": "Realized daily portfolio equity",
            "currency": series.currency,
            "limitations": list(series.limitations),
        },
        "starting_balance": series.starting_balance,
        "final_balance": series.final_balance,
        "engine_final_balance": _finite_number(strategy.get("final_balance")),
        "equity_curve": equity_points,
        "drawdown_metrics": _drawdown_metrics(strategy, series),
        "drawdown": _drawdown_payload(equity_points),
        "monthly_returns": monthly,
        "engine_drawdown": {
            "value": series.engine_drawdown,
            "field": series.engine_drawdown_field,
            "reconstructed_realized": series.reconstructed_drawdown,
            "difference": (
                abs(series.engine_drawdown - series.reconstructed_drawdown)
                if series.engine_drawdown is not None and series.reconstructed_drawdown is not None
                else None
            ),
        },
        "warnings": list(series.warnings),
    }
