"""Bounded, deterministic investigation evidence for one Freqtrade result."""

from __future__ import annotations

import copy
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence


INVESTIGATION_SCHEMA_VERSION = "stratscorer.result-investigation.v1"
INVESTIGATION_METHOD_VERSION = "freqtrade-closed-trade-aggregates.v1"
DEFAULT_GROUP_LIMIT = 16
DEFAULT_FLOW_LIMIT = 24
DEFAULT_OUTLIER_LIMIT = 8
MAX_QUERY_ROWS = 25
MAX_QUERY_FACTS = 60

VIEW_PREFIXES = {
    "overview": ("result.", "score.", "investigation.summary", "investigation.limitations"),
    "pairs": ("investigation.pairs", "investigation.direction"),
    "entries": ("investigation.entries", "strategy.entry_rule", "strategy.indicator"),
    "exits": ("investigation.exits", "strategy.exit_rule", "strategy.setting"),
    "entry_exit": ("investigation.entry_exit", "investigation.entries", "investigation.exits"),
    "drawdowns": ("investigation.drawdowns", "investigation.outliers.losers", "robustness."),
    "outliers": ("investigation.outliers", "investigation.concentration"),
    "concentration": ("investigation.concentration", "investigation.pairs"),
    "activity": ("activity.",),
    "robustness": ("robustness.",),
    "rules": ("strategy.",),
    "btc_benchmark": ("btc_benchmark.",),
    "regime_stress": ("regime_stress.", "activity."),
}


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any, fallback: str = "unknown", *, maximum: int = 160) -> str:
    text = str(value).strip() if value not in (None, "") else fallback
    return text[:maximum]


def _datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value in (None, ""):
        return None
    else:
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _normalise_trades(strategy: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = strategy.get("trades")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    trades: list[dict[str, Any]] = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, Mapping):
            continue
        profit_abs = _finite(item.get("profit_abs"))
        profit_ratio = _finite(item.get("profit_ratio"))
        close_date = _datetime(item.get("close_date") or item.get("open_date"))
        trades.append({
            "trade_index": index,
            "pair": _text(item.get("pair")),
            "entry_reason": _text(item.get("enter_tag") or item.get("buy_tag")),
            "exit_reason": _text(item.get("exit_reason") or item.get("sell_reason")),
            "direction": "short" if item.get("is_short") is True else "long",
            "open_date": _datetime(item.get("open_date")),
            "close_date": close_date,
            "profit_abs": profit_abs,
            "profit_ratio": profit_ratio,
            "duration_minutes": _finite(item.get("trade_duration")),
        })
    return trades


def _round(value: float | None, digits: int = 6) -> float | None:
    return round(value, digits) if value is not None else None


def _aggregate(
    trades: Sequence[dict[str, Any]], key_names: tuple[str, ...],
    *, currency: str, total_count: int, gross_profit: float, gross_loss: float,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        grouped[tuple(str(trade[name]) for name in key_names)].append(trade)
    rows: list[dict[str, Any]] = []
    for keys, members in grouped.items():
        absolute = [item["profit_abs"] for item in members if item["profit_abs"] is not None]
        ratios = [item["profit_ratio"] for item in members if item["profit_ratio"] is not None]
        wins = sum(value > 0 for value in ratios)
        losses = sum(value < 0 for value in ratios)
        row = {name: value for name, value in zip(key_names, keys)}
        row.update({
            "trade_count": len(members),
            "trade_share_pct": _round(len(members) / total_count * 100, 3) if total_count else None,
            "wins": wins,
            "losses": losses,
            "breakeven": len(ratios) - wins - losses,
            "win_rate_pct": _round(wins / len(ratios) * 100, 3) if ratios else None,
            "total_profit_abs": _round(sum(absolute)) if absolute else None,
            "profit_currency": currency or None,
            "expectancy_trade_return_pct": _round(statistics.fmean(ratios) * 100) if ratios else None,
            "median_trade_return_pct": _round(statistics.median(ratios) * 100) if ratios else None,
            "gross_profit_share_pct": _round(
                sum(max(value, 0.0) for value in absolute) / gross_profit * 100, 3
            ) if gross_profit > 0 else None,
            "gross_loss_share_pct": _round(
                abs(sum(min(value, 0.0) for value in absolute)) / gross_loss * 100, 3
            ) if gross_loss > 0 else None,
        })
        rows.append(row)
    return rows


def _ranked_groups(rows: Sequence[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Keep frequent, most profitable, and most damaging groups within one bound."""
    rankings = (
        sorted(rows, key=lambda row: (-row["trade_count"], str(row))),
        sorted(rows, key=lambda row: (-(row.get("total_profit_abs") or 0.0), str(row))),
        sorted(rows, key=lambda row: ((row.get("total_profit_abs") or 0.0), str(row))),
    )
    selected: list[dict[str, Any]] = []
    identities: set[tuple[tuple[str, str], ...]] = set()
    depth = max(1, math.ceil(limit / len(rankings)))
    for ranking in rankings:
        for row in ranking[:depth]:
            identity = tuple(sorted(
                (key, str(value)) for key, value in row.items()
                if key in {"pair", "entry_reason", "exit_reason", "direction"}
            ))
            if identity not in identities:
                selected.append(row)
                identities.add(identity)
    if len(selected) < limit:
        for row in rankings[0]:
            identity = tuple(sorted(
                (key, str(value)) for key, value in row.items()
                if key in {"pair", "entry_reason", "exit_reason", "direction"}
            ))
            if identity not in identities:
                selected.append(row)
                identities.add(identity)
            if len(selected) >= limit:
                break
    return selected[:limit]


def _outlier(trade: dict[str, Any]) -> dict[str, Any]:
    return {
        "trade_index": trade["trade_index"],
        "pair": trade["pair"],
        "direction": trade["direction"],
        "entry_reason": trade["entry_reason"],
        "exit_reason": trade["exit_reason"],
        "open_date": _iso(trade["open_date"]),
        "close_date": _iso(trade["close_date"]),
        "profit_abs": _round(trade["profit_abs"]),
        "profit_pct": _round(trade["profit_ratio"] * 100) if trade["profit_ratio"] is not None else None,
        "duration_minutes": _round(trade["duration_minutes"]),
    }


def _hhi(shares: Iterable[float]) -> float | None:
    values = [value for value in shares if value > 0]
    total = sum(values)
    return _round(sum((value / total) ** 2 for value in values), 6) if total else None


def _concentration(
    trades: Sequence[dict[str, Any]], pair_rows: Sequence[dict[str, Any]],
    gross_profit: float, gross_loss: float,
) -> dict[str, Any]:
    winners = sorted(
        (item["profit_abs"] for item in trades if (item["profit_abs"] or 0) > 0), reverse=True
    )
    losers = sorted(
        (abs(item["profit_abs"]) for item in trades if (item["profit_abs"] or 0) < 0), reverse=True
    )
    def share(values: Sequence[float], count: int, total: float) -> float | None:
        return _round(sum(values[:count]) / total * 100, 3) if total > 0 else None

    pair_positive = [max(row.get("total_profit_abs") or 0.0, 0.0) for row in pair_rows]
    pair_negative = [abs(min(row.get("total_profit_abs") or 0.0, 0.0)) for row in pair_rows]
    return {
        "gross_profit_abs": _round(gross_profit),
        "gross_loss_abs": _round(gross_loss),
        "net_closed_trade_profit_abs": _round(gross_profit - gross_loss),
        "top_1_winner_share_of_gross_profit_pct": share(winners, 1, gross_profit),
        "top_5_winners_share_of_gross_profit_pct": share(winners, 5, gross_profit),
        "top_10_winners_share_of_gross_profit_pct": share(winners, 10, gross_profit),
        "top_1_loser_share_of_gross_loss_pct": share(losers, 1, gross_loss),
        "top_5_losers_share_of_gross_loss_pct": share(losers, 5, gross_loss),
        "pair_trade_hhi": _hhi(row["trade_count"] for row in pair_rows),
        "pair_gross_profit_hhi": _hhi(pair_positive),
        "pair_gross_loss_hhi": _hhi(pair_negative),
        "interpretation_note": (
            "HHI approaches 1 when activity or profit/loss is concentrated in fewer pairs; "
            "gross-profit and gross-loss shares avoid dividing by a small net result."
        ),
    }


def _drawdown_episodes(
    strategy: Mapping[str, Any], trades: Sequence[dict[str, Any]], *, limit: int = 5,
) -> tuple[list[dict[str, Any]], bool]:
    starting_balance = _finite(strategy.get("starting_balance"))
    closed = sorted(
        (trade for trade in trades if trade["close_date"] and trade["profit_abs"] is not None),
        key=lambda trade: (trade["close_date"], trade["trade_index"]),
    )
    if starting_balance is None or starting_balance <= 0 or not closed:
        return [], False

    equity = peak = starting_balance
    peak_date = _datetime(strategy.get("backtest_start")) or closed[0]["close_date"]
    active: dict[str, Any] | None = None
    episodes: list[dict[str, Any]] = []
    for trade in closed:
        equity += trade["profit_abs"]
        if equity >= peak:
            if active is not None:
                active["recovery_date"] = _iso(trade["close_date"])
                episodes.append(active)
                active = None
            peak = equity
            peak_date = trade["close_date"]
            continue
        drawdown_abs = peak - equity
        drawdown_pct = drawdown_abs / peak * 100 if peak > 0 else 100.0
        if active is None:
            active = {
                "peak_date": _iso(peak_date), "peak_balance": _round(peak),
                "trough_date": _iso(trade["close_date"]),
                "trough_balance": _round(equity), "drawdown_abs": _round(drawdown_abs),
                "drawdown_pct": _round(drawdown_pct), "recovery_date": None,
                "path_trades": [],
            }
        active["path_trades"].append(trade)
        if drawdown_pct >= active["drawdown_pct"]:
            active["trough_date"] = _iso(trade["close_date"])
            active["trough_balance"] = _round(equity)
            active["drawdown_abs"] = _round(drawdown_abs)
            active["drawdown_pct"] = _round(drawdown_pct)
            active["trough_trade_count"] = len(active["path_trades"])
            contributing = list(active["path_trades"])
            active["trough_contributors"] = contributing
    if active is not None:
        episodes.append(active)

    output: list[dict[str, Any]] = []
    for episode in sorted(episodes, key=lambda item: item["drawdown_pct"], reverse=True)[:limit]:
        contributors = episode.pop("trough_contributors", episode.get("path_trades", []))
        episode.pop("path_trades", None)
        losses = [trade for trade in contributors if (trade["profit_abs"] or 0) < 0]
        by_pair: dict[str, float] = defaultdict(float)
        by_entry: dict[str, float] = defaultdict(float)
        by_exit: dict[str, float] = defaultdict(float)
        for trade in losses:
            loss = abs(trade["profit_abs"])
            by_pair[trade["pair"]] += loss
            by_entry[trade["entry_reason"]] += loss
            by_exit[trade["exit_reason"]] += loss
        def ranked(mapping: Mapping[str, float]) -> list[dict[str, Any]]:
            return [
                {"name": name, "loss_abs": _round(value)}
                for name, value in sorted(mapping.items(), key=lambda item: (-item[1], item[0]))[:5]
            ]
        episode.update({
            "loss_trade_count_to_trough": len(losses),
            "largest_loss_pairs": ranked(by_pair),
            "largest_loss_entry_reasons": ranked(by_entry),
            "largest_loss_exit_reasons": ranked(by_exit),
            "largest_losing_trades": [
                _outlier(trade) for trade in sorted(
                    losses, key=lambda item: item["profit_abs"]
                )[:5]
            ],
        })
        output.append(episode)
    return output, True


def build_result_investigation(strategy: Mapping[str, Any]) -> dict[str, Any]:
    """Return compact investigation summaries; never return the unbounded trade list."""
    trades = _normalise_trades(strategy)
    currency = _text(strategy.get("stake_currency"), "", maximum=20)
    absolute = [trade["profit_abs"] for trade in trades if trade["profit_abs"] is not None]
    gross_profit = sum(max(value, 0.0) for value in absolute)
    gross_loss = abs(sum(min(value, 0.0) for value in absolute))
    common = {
        "currency": currency, "total_count": len(trades),
        "gross_profit": gross_profit, "gross_loss": gross_loss,
    }
    pair_rows = _aggregate(trades, ("pair",), **common)
    entry_rows = _aggregate(trades, ("entry_reason",), **common)
    exit_rows = _aggregate(trades, ("exit_reason",), **common)
    flow_rows = _aggregate(trades, ("entry_reason", "exit_reason"), **common)
    direction_rows = _aggregate(trades, ("direction",), **common)
    winners = sorted(
        (trade for trade in trades if (trade["profit_abs"] or 0) > 0),
        key=lambda trade: trade["profit_abs"], reverse=True,
    )
    losers = sorted(
        (trade for trade in trades if (trade["profit_abs"] or 0) < 0),
        key=lambda trade: trade["profit_abs"],
    )
    drawdowns, drawdowns_available = _drawdown_episodes(strategy, trades)
    unknown_entries = sum(trade["entry_reason"] == "unknown" for trade in trades)
    unknown_exits = sum(trade["exit_reason"] == "unknown" for trade in trades)
    selected_pairs = _ranked_groups(pair_rows, DEFAULT_GROUP_LIMIT)
    selected_entries = _ranked_groups(entry_rows, DEFAULT_GROUP_LIMIT)
    selected_exits = _ranked_groups(exit_rows, DEFAULT_GROUP_LIMIT)
    selected_flows = _ranked_groups(flow_rows, DEFAULT_FLOW_LIMIT)
    return {
        "schema_version": INVESTIGATION_SCHEMA_VERSION,
        "method_version": INVESTIGATION_METHOD_VERSION,
        "available": bool(trades),
        "summary": {
            "trade_count": len(trades), "pair_count": len(pair_rows),
            "entry_reason_count": len(entry_rows), "exit_reason_count": len(exit_rows),
            "entry_exit_flow_count": len(flow_rows),
            "pair_rows_returned": len(selected_pairs),
            "entry_reason_rows_returned": len(selected_entries),
            "exit_reason_rows_returned": len(selected_exits),
            "entry_exit_flow_rows_returned": len(selected_flows),
            "group_selection": "frequent, strongest-profit, and strongest-loss contributors",
            "unknown_entry_reason_count": unknown_entries,
            "unknown_exit_reason_count": unknown_exits,
            "profit_currency": currency or None,
        },
        "pairs": selected_pairs,
        "entries": selected_entries,
        "exits": selected_exits,
        "entry_exit_flows": selected_flows,
        "directions": _ranked_groups(direction_rows, 4),
        "outliers": {
            "largest_winners": [_outlier(trade) for trade in winners[:DEFAULT_OUTLIER_LIMIT]],
            "largest_losers": [_outlier(trade) for trade in losers[:DEFAULT_OUTLIER_LIMIT]],
        },
        "concentration": _concentration(trades, pair_rows, gross_profit, gross_loss),
        "drawdowns": drawdowns,
        "drawdowns_available": drawdowns_available,
        "limitations": [
            "Aggregates describe this one immutable backtest result and must not be generalized to other runs.",
            "Profit contribution uses closed-trade absolute P&L; summed trade-return percentages are not portfolio returns.",
            "Drawdown attribution reconstructs realized closed-trade equity. Freqtrade's engine drawdown remains authoritative for intratrade and open-position drawdown.",
            "Entry reasons use Freqtrade enter_tag/buy_tag. Unknown means the result did not record a tag; source rules are not substituted.",
            "Associations between pairs, reasons, periods, and losses do not establish market causation.",
        ],
    }


def infer_evidence_views(question: str) -> list[str]:
    """Map a question to allow-listed evidence views; no arbitrary query language."""
    text = str(question or "").lower()
    mapping = (
        ("pairs", ("pair", "symbol", "market")),
        ("entries", ("entry", "enter", "buy", "signal", "indicator")),
        ("exits", ("exit", "sell", "roi", "stoploss", "stop loss")),
        ("entry_exit", ("sankey", "flow", "entry/exit", "entry and exit")),
        ("drawdowns", ("drawdown", "underwater", "losing period", "loss period")),
        ("outliers", ("outlier", "largest trade", "best trade", "worst trade")),
        ("concentration", ("concentrat", "depend", "few trades", "few pairs")),
        ("activity", ("activity", "busy", "quiet", "dormant", "burst", "cadence")),
        ("robustness", ("robust", "monte carlo", "rolling", "time slicing")),
        ("rules", ("rule", "mechanic", "parameter", "indicator", "source code")),
        ("btc_benchmark", ("bitcoin", "btc", "benchmark", "buy and hold", "outperform", "beta", "correlation", "capture")),
        ("regime_stress", ("regime", "stress", "cost", "fee", "slippage", "dependency", "break even")),
    )
    selected = [view for view, words in mapping if any(word in text for word in words)]
    return selected or ["overview", "pairs", "entry_exit", "drawdowns", "concentration", "activity", "robustness", "btc_benchmark", "regime_stress"]


def bounded_evidence_view(
    packet: Mapping[str, Any], views: Sequence[str], *, row_limit: int = 12,
) -> dict[str, Any]:
    """Return only allow-listed, row-limited facts for grounded follow-up chat."""
    if isinstance(row_limit, bool) or not isinstance(row_limit, int) or not 1 <= row_limit <= MAX_QUERY_ROWS:
        raise ValueError(f"row_limit must be between 1 and {MAX_QUERY_ROWS}")
    unknown = sorted(set(views) - set(VIEW_PREFIXES))
    if unknown:
        raise ValueError("Unknown evidence view: " + ", ".join(unknown))
    prefixes = {"evidence_stage", "limitations", "result.strategy_name", "result.timeframe"}
    for view in views:
        prefixes.update(VIEW_PREFIXES[view])
    selected = []
    for fact in packet.get("facts", []):
        identifier = str(fact.get("id") or "")
        if not fact.get("available") or not any(identifier == prefix or identifier.startswith(prefix) for prefix in prefixes):
            continue
        item = copy.deepcopy(fact)
        if isinstance(item.get("value"), list):
            item["value"] = item["value"][:row_limit]
        selected.append(item)
        if len(selected) >= MAX_QUERY_FACTS:
            break
    return {
        "schema_version": packet.get("schema_version"),
        "method_version": packet.get("method_version"),
        "evidence_stage": packet.get("evidence_stage"),
        "strategy_name": packet.get("strategy_name"),
        "timeframe": packet.get("timeframe"),
        "requested_views": list(views),
        "row_limit": row_limit,
        "facts": selected,
        "limitations": list(packet.get("limitations") or []),
        "packet_hash": packet.get("packet_hash"),
    }
