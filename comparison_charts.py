"""Build comparable chart series from archived Freqtrade results."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from portfolio_equity import build_portfolio_series


@dataclass(frozen=True)
class EquityHistory:
    """One run's realized closing balances and coverage by UTC calendar day."""

    start: date
    end: date
    starting_balance: float
    closes: dict[date, float]


def _archive_end(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp


def build_equity_history(strategy, *, allow_nonpositive=False):
    """Read the realized daily balance and the archive’s UTC coverage."""
    portfolio = build_portfolio_series(strategy)
    balance = portfolio.starting_balance
    start = portfolio.start_date
    end = _archive_end(strategy.get("backtest_end"))

    if not start or balance is None or balance <= 0:
        return None
    if not portfolio.available and not (allow_nonpositive and portfolio.observations) and (
            portfolio.observations or strategy.get("total_trades") != 0):
        return None

    closes = {obs.dt.date(): obs.equity_after for obs in portfolio.observations}
    if end:
        last_day = end.date()
        # Midnight is a boundary unless the archive records P&L on that day.
        if end.time() == time.min and last_day not in closes and last_day > start.date():
            last_day -= timedelta(days=1)
    else:
        last_day = max(closes, default=start.date())
    if (not end and not closes) or last_day < start.date():
        return None
    return EquityHistory(start.date(), last_day, balance, closes)


def _month_ends(start, end):
    month = start.replace(day=1)
    while month <= end:
        next_month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)
        last_day = next_month - timedelta(days=1)
        month_end = min(last_day, end)
        partial = month < start or last_day > end
        yield month.strftime("%Y-%m") + ("*" if partial else ""), month_end
        month = next_month


def _period_values(history, start, dates, months):
    prior_day = max((day for day in history.closes if day < start), default=None)
    balance = history.closes[prior_day] if prior_day is not None else history.starting_balance
    initial = peak = monthly_open = balance
    monthly = []
    equity = [100.0]
    drawdown = [0.0]
    month_end_dates = {day for _, day in months}
    for day in dates:
        balance = history.closes.get(day, balance)
        peak = max(peak, balance)
        equity.append(round(100 * balance / initial, 6))
        drawdown.append(round(100 * (balance / peak - 1), 6))
        if day in month_end_dates:
            monthly.append(round(100 * (balance / monthly_open - 1), 6))
            monthly_open = balance
    return equity, drawdown, monthly


def _trade_outcomes(strategy):
    counts = [strategy.get(key) for key in ("wins", "draws", "losses")]
    if all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in counts):
        return counts
    return None


def build_comparison_charts(results, strategies):
    """Align realized series within their shared coverage and retain full-run outcomes."""
    runs = []
    histories = []
    for result, strategy in zip(results, strategies):
        run = {
            "id": result["id"],
            "name": result["strategy_name"],
            "timeframe": result["timeframe"],
            "outcomes": _trade_outcomes(strategy),
        }
        runs.append(run)
        history = build_equity_history(strategy)
        if history:
            histories.append((run, history))

    if len(histories) < 2:
        return {"runs": runs, "message": "At least two runs need archived equity data to show time-series charts."}

    start = max(history.start for _, history in histories)
    end = min(history.end for _, history in histories)
    if start > end:
        return {"runs": runs, "message": "The available time series have no overlapping test period."}

    months = list(_month_ends(start, end))
    dates = sorted({
        start, end, *(day for _, day in months),
        *(day for _, history in histories for day in history.closes if start <= day <= end),
    })
    for run, history in histories:
        run["equity"], run["drawdown"], run["monthly"] = _period_values(history, start, dates, months)

    return {
        "runs": runs,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "dates": [
            f"{start.isoformat()}T00:00:00Z",
            *(f"{day.isoformat()}T23:59:59Z" for day in dates),
        ],
        "months": [label for label, _ in months],
    }
