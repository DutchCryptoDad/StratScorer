"""Experimental, read-only scorecard for one archived Freqtrade run."""

import math
from collections import defaultdict
from datetime import timedelta
from statistics import median

import numpy as np

from btc_benchmark import build_btc_benchmark
from portfolio_equity import _parse_datetime, _finite_number
from regime_stress import build_regime_stress
from scoring_v2 import calculate_expectancy_r
from validation import rolling_underwater, time_slicing


VERSION = "research.v3.1"
WEIGHTS = {"performance": 30, "robustness": 30, "risk": 25, "confidence": 15}


def overall(scores):
    """Shift by one point so a genuine zero cannot veto the other dimensions."""
    if any(scores.get(key) is None for key in WEIGHTS):
        return None
    return min(100., math.expm1(math.fsum(
        math.log1p(scores[key]) * weight / 100 for key, weight in WEIGHTS.items())))


def metric(label, value, unit, weight, low, high, method):
    """Map two declared endpoints to zero and one hundred, including inverse scales."""
    value = _finite_number(value)
    score = None
    if weight and value is not None:
        score = 100 * min(1, max(0, (value - low) / (high - low)))
    return dict(label=label, value=value, unit=unit, weight=weight, low=low, high=high,
                method=method, score=score, contribution=None if score is None else score * weight / 100)


def section(rows):
    """Only measured indicators earn points. Never redistribute missing weights."""
    if sum(row["weight"] for row in rows) != 100:
        raise ValueError("Invalid component weights")
    points = [row["contribution"] for row in rows if row["weight"]]
    return dict(score=math.fsum(p for p in points if p is not None), rows=rows)


def context(label, value, unit, method):
    return metric(label, value, unit, 0, None, None, method)


def _paths(returns):
    """Resample overlapping blocks on the complete calendar with bounded memory."""
    n = len(returns)
    length = min(10, n)
    rng = np.random.default_rng(1337)
    endings, worst = [], []
    for _ in range(20):
        starts = rng.integers(0, n - length + 1, (50, math.ceil(n / length)))
        indices = (starts[:, :, None] + np.arange(length)).reshape(50, -1)[:, :n]
        paths = np.cumprod(1 + returns[indices], axis=1)
        peaks = np.maximum.accumulate(np.maximum(1, paths), axis=1)
        worst.extend(np.max(1 - paths / peaks, axis=1))
        endings.extend(paths[:, -1])
    return np.asarray(endings), np.asarray(worst)


def _wallet_drawdown(stats, initial):
    """Use only the sampled wallet's relative decline, never the currency-loss ratio."""
    if not isinstance(stats, dict):
        return None
    start, low, high, end, loss = (_finite_number(stats.get(key)) for key in
                                  ("start_balance", "low_balance", "high_balance",
                                   "end_balance", "max_relative_drawdown"))
    if None in (start, low, high, end, loss) or not math.isclose(start, initial, rel_tol=1e-7):
        return None
    if not (0 <= low <= min(start, end) <= max(start, end) <= high and 0 <= loss <= 1):
        return None
    # The last sample may precede forced exits. Check bounds within the sampled series.
    if loss + 1e-8 < max(1 - low / start, 1 - end / high) or loss > 1 - low / high + 1e-8:
        return None
    return 100 * loss


def _risk(balance, initial, wallet):
    peaks = np.maximum.accumulate(np.maximum(initial, balance))
    amounts = peaks - balance
    dd = 100 * amounts / peaks
    tail = math.ceil(len(dd) * .05)
    lengths = []
    run = streak = longest = 0
    for loss, change in zip(dd, np.diff(balance, prepend=initial)):
        streak = streak + 1 if change < 0 else 0
        longest = max(longest, streak)
        if loss > 1e-10:
            run += 1
        elif run:
            lengths.append(run)
            run = 0
    maximum = max(max(dd), wallet or 0)
    result = section([
        metric("Maximum drawdown", maximum, "%", 30, 60, 0,
               "Larger of realized daily and available sampled wallet drawdowns. Each uses its own running peak."),
        context("Realized daily drawdown", max(dd), "%", "Closed trades aggregated at UTC day end."),
        context("Sampled wallet drawdown", wallet, "%", "Freqtrade wallet including open positions at sampled times. Moves between samples may be missed."),
        metric("Ulcer Index", np.sqrt(np.mean(dd ** 2)), "%", 20, 35, 0, "Root mean square of daily percentage drawdowns."),
        metric("CDaR 95", np.sort(dd)[-tail:].mean(), "%", 15, 55, 0, "Mean of the deepest 5% of daily drawdowns, rounded up to whole days."),
        metric("Longest underwater period", max([run, *lengths]), "days", 15, 730, 0, "Consecutive daily closes below peak, including an unfinished decline."),
        metric("Time deeper than 20%", 100 * np.mean(dd > 20), "%", 10, 50, 0, "Share of all calendar closes more than 20% below peak."),
        metric("Worst daily loss", max(0, -min(np.diff(balance, prepend=initial) / np.r_[initial, balance[:-1]])) * 100,
               "%", 10, 25, 0, "Largest negative close-to-close return as a positive loss."),
        context("Average drawdown", dd.mean(), "%", "Includes days at peak."),
        context("Maximum absolute loss", max(amounts), "stake currency", "Largest peak minus balance in currency units."),
        context("Recovery factor", (balance[-1] - initial) / max(amounts) if max(amounts) else None,
                "×", "Net profit divided by maximum absolute daily drawdown."),
        context("Median recovery", median(lengths) if lengths else None, "days", "Completed underwater spells only."),
        context("Open drawdown", dd[-1], "%", "Last daily close below peak."),
        context("Longest losing streak", longest, "days", "Consecutive negative calendar days. Flat days break a streak."),
    ])
    result["daily_drawdown_pct"] = max(dd)
    return result


def _diagnostics(strategy, btc):
    excess = regimes = coverage = None
    period = "Local BTC series unavailable."
    if btc and btc.is_file():
        try:
            comparison = build_btc_benchmark(strategy, btc)
            info = comparison["coverage"]
            excess = comparison["metrics"]["excess_total_return_pct"]
            period = f"Strategy minus BTC, {info['overlap_start']} through {info['overlap_end']} ({info['days']} shared days)."
            stress = build_regime_stress(strategy, strategy.get("timeframe"), btc)
            groups = stress["regime_performance"]["trend"]
            coverage = stress["summary"]["trade_count"] / len(strategy["trades"]) * 100
            if groups:
                regimes = sum(g["total_profit_abs"] > 0 for g in groups)
        except (KeyError, ValueError, OSError, TypeError, IndexError):
            pass
    return (context("Excess return vs BTC", excess, "pp", period),
            context("Profitable BTC regimes", regimes, "of 3", "Positive net P&L by BTC trend at entry. Unobserved regimes supply no evidence."),
            context("BTC regime coverage", coverage, "%", "Share of trades classified by BTC trend on entry."))


def scorecard(strategy, btc=None):
    """Compute a preview from closed trades. Never mutate stored scores or engine results."""
    output = dict(version=VERSION, weights=WEIGHTS, status="Incomplete", sections={}, overall=None)
    trades = strategy.get("trades")
    if trades == [] and strategy.get("total_trades") == 0:
        return dict(output, status="No trades", trades=0, overall=0.0,
                    reason="No closed trades. No evidence earned points.")
    if not isinstance(trades, list) or not trades:
        return dict(output, reason="No closed trades in this archive.")
    start = _parse_datetime(strategy.get("backtest_start"))
    end = _parse_datetime(strategy.get("backtest_end"))
    initial = _finite_number(strategy.get("starting_balance"))
    final = _finite_number(strategy.get("final_balance"))
    if not start or not end or end <= start or not initial or initial < 0 or final is None:
        return dict(output, reason="Missing period or wallet balances.")
    if len(trades) != strategy.get("total_trades") or len(trades) > 100000:
        return dict(output, reason="Trade count mismatch or preview limit exceeded.")
    last = (end - timedelta(microseconds=1)).date()
    daily = defaultdict(float)
    pnl, costs = [], []
    for trade in trades:
        if not isinstance(trade, dict):
            return dict(output, reason="Invalid trade record.")
        close = _parse_datetime(trade.get("close_date"))
        change = _finite_number(trade.get("profit_abs"))
        if close is None or not start <= close <= end or change is None:
            return dict(output, reason="Invalid close date or trade amount.")
        last = max(last, close.date())
        daily[close.date()] += change
        pnl.append(change)
        notional = (_finite_number(trade.get("amount")) or 0) * (_finite_number(trade.get("open_rate")) or 0)
        if notional > 0:
            costs.append(notional)
    days = (last - start.date()).days + 1
    if days > 10000 or not math.isclose(initial + math.fsum(pnl), final, rel_tol=1e-7, abs_tol=1e-6):
        return dict(output, reason="Wallet does not reconcile or calendar exceeds 10,000 days.")
    dates = [start.date() + timedelta(days=i) for i in range(days)]
    changes = np.array([daily.get(day, 0.) for day in dates])
    balance = initial + changes.cumsum()
    if min(balance) <= 0 or strategy.get("lookahead_bias") is True:
        return dict(output, status="Invalid evidence", reason="Non-positive daily equity or confirmed lookahead bias.")
    span = (max(daily) - min(daily)).days + 1
    output.update(start=str(start.date()), end=str(last), days=days, trades=len(pnl),
                  active_days=len(daily), first_close=str(min(daily)), last_close=str(max(daily)),
                  close_span=span)
    returns = changes / np.r_[initial, balance[:-1]]
    gains = sorted((p for p in pnl if p > 0), reverse=True)
    losses = [-p for p in pnl if p < 0]
    net = math.fsum(pnl)
    gross = sum(gains)
    n = len(pnl)
    expectancy = calculate_expectancy_r(trades)
    btc_row, regimes, coverage = _diagnostics(strategy, btc)
    warnings = []
    if not losses:
        warnings.append("No losing trades observed. Open positions may still have lost value. Profit factor is undefined.")
    stats = strategy.get("wallet_stats")
    wallet = _wallet_drawdown(stats, initial)
    if wallet is None:
        reason = "Missing" if stats is None or stats == {} else "Inconsistent"
        warnings.append(reason + " wallet statistics. Risk uses realized daily balances only and can miss open losses.")
    risk = _risk(balance, initial, wallet)
    if round(risk["score"], 2) == 100:
        risk["score"] = None
        warnings.append("Risk withheld because measured declines are zero or too small to distinguish from zero at display precision.")
    output.update(warnings=warnings, no_losing_trades=not losses,
                  wallet_drawdown_pct=wallet, realized_daily_drawdown_pct=risk["daily_drawdown_pct"],
                  risk_basis="daily_and_wallet" if wallet is not None else "daily_only")

    def ratio(key):
        value = _finite_number(strategy.get(key))
        return value if value != -100 else None

    performance = section([
        metric("CAGR", 100 * ratio("cagr") if ratio("cagr") is not None else None, "%", 35, -20, 50,
               "Freqtrade compound annual growth, converted from a fraction."),
        metric("Profit factor", gross / sum(losses) if losses else None, "×", 25, .6, 2,
               "Gross profits divided by absolute gross losses. Undefined without losses."),
        metric("Expectancy", expectancy["value"] if expectancy["sample_size"] == n else None, "R/trade", 20, -.2, .4,
               "Mean trade return divided by its own initial stop distance. Requires every stop."),
        metric("Sharpe", ratio("sharpe"), "ratio", 10, -1, 2, "Engine Sharpe. The −100 sentinel is unavailable."),
        metric("Sortino", ratio("sortino"), "ratio", 10, -1, 3, "Engine Sortino. The −100 sentinel is unavailable."),
        context("Win rate", 100 * len(gains) / n, "%", "Positive closes divided by all trades, including break-even."),
        context("Payoff ratio", np.mean(gains) / np.mean(losses) if gains and losses else None, "×", "Mean win divided by mean absolute loss."),
        context("Capital efficiency", net / sum(costs) * 100 if len(costs) == n else None, "%", "Net profit per unit of total entry notional."),
        btc_row,
    ])
    # Validate the archived daily breakdown before relying on its period statistics.
    recorded = set()
    for entry in strategy.get("daily_profit") or []:
        if not isinstance(entry, (tuple, list)) or len(entry) < 2:
            return dict(output, reason="Malformed daily profit record.")
        day = _parse_datetime(entry[0])
        value = _finite_number(entry[1])
        if (day is None or value is None or day.date() in recorded or day.date() < start.date() or day.date() > last
                or not math.isclose(value, daily.get(day.date(), 0), abs_tol=1e-6, rel_tol=1e-7)):
            return dict(output, reason="Archived daily profit does not match trade closes.")
        recorded.add(day.date())
    if recorded and any(day not in recorded and abs(value) > 1e-6 for day, value in daily.items()):
        return dict(output, reason="Archived daily profit omits a realized change.")
    calendar = dict(strategy, daily_profit=[[d.isoformat(), daily.get(d, 0.)] for d in dates])
    slices = time_slicing(calendar)
    rolling = rolling_underwater(calendar)
    # Freeze the original confidence measure even if the preview uses thinner periods.
    strict_count = slices.get("sample_size", {}).get("slices", 0)
    period_minimum = 10
    thin = ("insufficient_slices" in slices["flags"] or "insufficient_windows" in rolling["flags"])
    if (n < 30 or thin) and n >= 10 and len(daily) >= 10 and span >= 365:
        candidate = time_slicing(calendar, {"slice_min_trades": 3})
        if candidate["sample_size"].get("slices", 0) >= 2:
            windows = rolling_underwater(calendar, {"rolling_min_trades": 3})
            if windows["status"] == "complete":
                slices, rolling = candidate, windows
                period_minimum = 3

    indicative = period_minimum == 3
    output.update(indicative=indicative, period_minimum=period_minimum,
                  eligible_half_years=slices["sample_size"].get("slices", 0),
                  eligible_windows=rolling["sample_size"].get("windows", 0))

    def fraction(result):
        return result["frac_profitable"] * 100 if result["status"] == "complete" else None

    endings, drawdowns = _paths(returns)
    robust = section([
        metric("Profitable half-years", fraction(slices), "%", 20, 0, 100, f"Calendar half-years with at least {period_minimum} closes, including partial periods."),
        metric("Profitable windows", fraction(rolling), "%", 20, 0, 100, f"Overlapping six-month windows with at least {period_minimum} closes across the full UTC calendar."),
        metric("Positive simulation paths", 100 * np.mean(endings > 1), "%", 25, 0, 100,
               "1,000 resampled paths above initial equity. Seed 1337, overlapping 10-day blocks, UTC calendar including flat days."),
        metric("Largest winner share", 100 * max(gains, default=0) / gross if gross else None, "%", 15, 60, 0,
               "Largest trade profit as a share of all positive trade profits."),
        metric("Cost headroom", 10000 * net / sum(costs) if len(costs) == n else None, "bps", 20, 0, 50,
               "Additional round-trip basis points per entry notional that exhaust net profit."),
        context("Without best trade", 100 * (net - sum(gains[:1])) / initial, "%", "Remove the largest profit without rerunning the engine."),
        context("Without top five", 100 * (net - sum(gains[:5])) / initial, "%", "Remove up to five winners at unchanged sizing."),
        context("Simulated drawdown p95", 100 * np.percentile(drawdowns, 95), "%", "Calendar bootstrap above. The legacy diagnostic below uses recorded observations only."),
        context("Simulated loss ≥ 90%", 100 * np.mean(drawdowns >= .9), "%", "Share of paths losing at least 90% from peak. Not a liquidation model."),
        regimes,
        context("Parameter sensitivity", None, "", "Requires matched parameter variants outside this single run."),
    ])
    confidence = section([
        metric("Closed trades", n, "trades", 35, 0, 300, "Sample size. Trades can share exposure."),
        metric("Close-to-close span", span, "days", 25, 0, 1095,
               f"First to last close inclusive, {min(daily)} through {max(daily)} UTC. Gaps within this span may include inactivity."),
        context("Days since final close", (last - max(daily)).days, "days",
                "Calendar days without further closes at the end of the run. The reason is unknown."),
        metric("Distinct close days", len(daily), "days", 25, 0, 180, "Multiple closes on one UTC day count once."),
        metric("Qualifying half-years", strict_count, "periods", 15, 0, 8,
               "Half-years meeting the ten-close minimum."),
        coverage,
        *[context(label, None, "", reason) for label, reason in (
            ("Out-of-sample", "Requires an untouched evaluation interval."),
            ("Walk-forward", "Requires linked training and evaluation runs."),
            ("Lookahead bias", "No independent lookahead test supplied."),
            ("Recursive analysis", "Requires separate startup-history tests."),
            ("Selection bias", "Independent trial count and family history unknown."),
        )],
    ])
    output["performance_coverage_pct"] = sum(row["weight"] for row in performance["rows"]
                                             if row["score"] is not None)
    output["sections"] = dict(performance=performance, robustness=robust, risk=risk, confidence=confidence)
    minimums = [(days, 180, "calendar days"), (n, 30, "trades"),
                (len(daily), 10, "close days"), (span, 180, "days between closes (inclusive)")]
    output["sample_gaps"] = [f"{value}/{limit} {label}" for value, limit, label in minimums
                             if value < limit]
    missing = [row["label"] for part in output["sections"].values() for row in part["rows"]
               if row["weight"] and row["score"] is None]
    if risk["score"] is None:
        missing.append("Risk (no measurable decline)")
    if missing:
        warnings.append("No points for unavailable inputs: " + ", ".join(missing) + ".")
    total = overall({k: v["score"] or 0.0 for k, v in output["sections"].items()})
    if output["sample_gaps"] and not indicative:
        return dict(output, status="Limited evidence", overall=total,
                    reason="Small sample or short history. Compare confidence before relying on this score.")
    return dict(output, status="Indicative" if indicative else "Experimental", overall=total)


def preview_summary(card):
    """Share the same compact research scores and limitations across output channels."""
    return dict(card, sections={key: {"score": value["score"]}
                                for key, value in card["sections"].items()})


def archive_preview(strategy):
    """Keep an optional preview failure separate from the primary report."""
    try:
        return preview_summary(scorecard(strategy))
    except (ValueError, LookupError, TypeError, ArithmeticError, AttributeError):
        return {"version": VERSION, "status": "Unavailable", "sections": {},
                "reason": "Unable to verify this archived result."}


def preview_lines(strategy):
    """Format identical, archive-independent labels for Word and Markdown."""
    card = archive_preview(strategy)

    def number(value):
        return "N/A" if value is None else f"{value:.2f}"

    yield f"{VERSION} · {card['status']}"
    if card["sections"]:
        scores = [f"{key.title()} {number(part['score'])}" for key, part in card["sections"].items()]
        yield " · ".join(scores + ["Overall " + number(card["overall"])])
        yield f"Performance input coverage {card['performance_coverage_pct']}%. Weights are fixed."
        yield (f"Drawdown (%) · realized daily {number(card['realized_daily_drawdown_pct'])}"
               f" · sampled wallet {number(card['wallet_drawdown_pct'])}. "
               "Only maximum drawdown uses the larger available decline. Other risk measures use realized daily balances.")
    yield from card.get("warnings", [])
    if card.get("reason"):
        yield card["reason"]
