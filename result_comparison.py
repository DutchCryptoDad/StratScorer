"""Format and rank stored backtest metrics for the side-by-side results table."""

import math

from score_presentation import build_score_presentation, ratio_notes


# The last value is the favorable direction. Zero denotes a descriptive metric.
METRIC_GROUPS = (
    ("Run details", (
        ("timeframe", "Timeframe", "text", 0),
        ("timerange", "Test period", "text", 0),
        ("effective_market_type", "Market", "text", 0),
        ("run_date", "Run date", "text", 0),
        ("backtest_days", "Backtest days", "integer", 0),
        ("max_open_trades", "Maximum open trades", "integer", 0),
    )),
    ("Performance", (
        ("score", "StratScorer score", "score", 1),
        ("scoring_version", "Scoring version", "text", 0),
        ("profit_total_pct", "Total profit", "percent_points", 1),
        ("cagr", "Annualized return (CAGR)", "ratio_percent", 1),
        ("profit_factor", "Profit factor", "number", 1),
        ("profit_total_abs", "Absolute profit", "money", 1),
        ("starting_balance", "Starting balance", "money", 0),
        ("final_balance", "Final balance", "money", 1),
        ("daily_avg_profit", "Daily average profit (active days)", "money", 1),
        ("profit_mean", "Average trade return", "ratio_percent", 1),
        ("profit_median", "Median trade return", "ratio_percent", 1),
    )),
    ("Risk and adjusted return", (
        ("max_drawdown_account", "Maximum drawdown", "ratio_percent", -1),
        ("max_drawdown_abs", "Maximum drawdown (absolute)", "money", -1),
        ("drawdown_duration_s", "Drawdown duration", "duration", -1),
        ("sharpe", "Sharpe ratio", "number", 1),
        ("sortino", "Sortino ratio", "number", 1),
        ("calmar", "Calmar ratio", "number", 1),
        ("sqn", "System Quality Number (SQN)", "number", 1),
    )),
    ("Trade statistics", (
        ("total_trades", "Total trades", "integer", 0),
        ("trade_count_long", "Long trades", "integer", 0),
        ("trade_count_short", "Short trades", "integer", 0),
        ("trades_per_day", "Trades per backtest day", "number", 0),
        ("daily_avg_trades", "Daily average trades (active days)", "number", 0),
        ("winrate", "Win rate", "ratio_percent", 1),
        ("wins", "Wins", "integer", 0),
        ("draws", "Draws", "integer", 0),
        ("losses", "Losses", "integer", 0),
        ("holding_avg", "Average trade duration", "text", 0),
        ("winner_holding_avg", "Average duration of winners", "text", 0),
        ("loser_holding_avg", "Average duration of losers", "text", 0),
        ("avg_stake_amount", "Average stake amount", "money", 0),
        ("total_volume", "Total trade volume", "money", 0),
        ("max_consecutive_wins", "Maximum consecutive wins", "integer", 1),
        ("max_consecutive_losses", "Maximum consecutive losses", "integer", -1),
        ("expectancy", "Expectancy per trade", "money", 1),
        ("expectancy_ratio", "Expectancy ratio", "number", 1),
        ("score_expectancy_r", "Scoring expectancy (R/trade)", "number", 1),
    )),
    ("Best and worst outcomes", (
        ("best_pair", "Best pair", "pair", 1),
        ("worst_pair", "Worst pair", "pair", 1),
        ("best_trade", "Best trade", "ratio_percent", 1),
        ("worst_trade", "Worst trade", "ratio_percent", 1),
        ("backtest_best_day", "Best day", "ratio_percent", 1),
        ("backtest_worst_day", "Worst day", "ratio_percent", 1),
        ("winning_days", "Winning days", "integer", 0),
        ("draw_days", "Draw days", "integer", 0),
        ("losing_days", "Losing days", "integer", 0),
    )),
    ("Risk settings", (
        ("stoploss", "Stoploss", "ratio_percent", 0),
        ("trailing_stop", "Trailing stop", "boolean", 0),
    )),
)


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _trade_summary(trades):
    """Summarize the report fields not saved as aggregate scalars by Freqtrade."""
    if not isinstance(trades, list):
        return {}

    active_days = set()
    count = 0
    profit_count = 0
    profit = 0.0
    best = worst = None
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        close_date = trade.get("close_date")
        if isinstance(close_date, str) and len(close_date) >= 10:
            active_days.add(close_date[:10])
            count += 1
            absolute = _number(trade.get("profit_abs"))
            if absolute is not None:
                profit += absolute
                profit_count += 1
        ratio = _number(trade.get("profit_ratio"))
        if ratio is not None:
            best = ratio if best is None else max(best, ratio)
            worst = ratio if worst is None else min(worst, ratio)

    return {
        "best_trade": best,
        "worst_trade": worst,
        "daily_avg_trades": count / len(active_days) if active_days else None,
        "daily_avg_profit": profit / len(active_days) if active_days and profit_count == count else None,
    }


def _run_values(result, strategy):
    run = {**_trade_summary(strategy.get("trades")), **strategy}
    run.update({key: value for key, value in dict(result).items() if value is not None and value != ""})
    if run.get("profit_total_pct") is None:
        profit = _number(run.get("profit_total"))
        if profit is not None:
            run["profit_total_pct"] = profit * 100
    run["score"] = build_score_presentation(run)
    run["ratio_notes"] = ratio_notes(run)
    return run


def _metric_value(run, field, kind):
    """Return display text and the comparable value at the displayed precision."""
    if field in run.get("ratio_notes", {}):
        return "N/A", None
    value = run.get(field)
    if value is None or value == "":
        return "—", None
    if kind == "text":
        return str(value), None
    if kind == "boolean":
        return ("Yes" if value else "No"), None
    if kind == "score":
        return value["display_text"], value["score"]
    if kind == "pair":
        if not isinstance(value, dict):
            return "—", None
        name = value.get("key") or "—"
        profit = _number(value.get("profit_total_pct"))
        if profit is None:
            ratio = _number(value.get("profit_total"))
            profit = ratio * 100 if ratio is not None else None
        if profit is None:
            return str(name), None
        return f"{name} ({profit:,.2f}%)", round(profit, 2)

    number = _number(value)
    if number is None:
        return "—", None
    if kind == "integer":
        return f"{number:,.0f}", round(number)
    if kind == "duration":
        days, seconds = divmod(int(max(0, number)), 86400)
        hours, seconds = divmod(seconds, 3600)
        minutes = seconds // 60
        return f"{days}d {hours:02d}h {minutes:02d}m", int(number) // 60
    if kind == "ratio_percent":
        return f"{number:.2%}", round(number * 100, 2)
    if kind == "percent_points":
        return f"{number:,.2f}%", round(number, 2)
    currency = run.get("stake_currency") if kind == "money" else None
    if kind == "money":
        unit = currency or "stake currency"
        digits = 8 if str(unit).upper() in {"BTC", "ETH", "XBT"} or 0 < abs(number) < .01 else 2
        return f"{number:,.{digits}f} {unit}", round(number, digits)
    return f"{number:,.2f}", round(number, 2)


def _comparable(field, kind, runs):
    if kind == "money":
        currencies = [run.get("stake_currency") for run in runs]
        if not currencies[0] or len(set(currencies)) != 1:
            return False
    if field == "final_balance":
        balances = [_number(run.get("starting_balance")) for run in runs]
        return balances[0] is not None and len(set(balances)) == 1
    if kind == "score":
        versions = {run["score"]["version"] for run in runs}
        return len(versions) == 1 and "unknown" not in versions
    return True


def _ranked_cells(runs, field, kind, direction):
    values = [_metric_value(run, field, kind) for run in runs]
    numeric_runs = [run for run, (_, value) in zip(runs, values) if value is not None]
    ordered = []
    if direction and len(numeric_runs) > 1 and _comparable(field, kind, numeric_runs):
        ordered = sorted({value * direction for _, value in values if value is not None})
    ranks = {value: round(100 * index / (len(ordered) - 1))
             for index, value in enumerate(ordered)} if len(ordered) > 1 else {}

    return [
        (text, ranks.get(value * direction) if value is not None else None)
        for text, value in values
    ]


def build_comparison(results, archived_strategies):
    """Return display rows and relative ranks for saved and archived metrics."""
    runs = [_run_values(result, strategy) for result, strategy in zip(results, archived_strategies)]

    return [
        (group, [
            (label, _ranked_cells(runs, field, kind, direction))
            for field, label, kind, direction in fields
        ])
        for group, fields in METRIC_GROUPS
    ]
