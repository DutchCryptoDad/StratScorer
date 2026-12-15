"""Canonical presentation contract for stored StratScorer research scores."""

from __future__ import annotations

import json
import math
from typing import Any, Mapping


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return []
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def build_score_presentation(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return one JSON-safe score display model for UI and export consumers."""
    score = _finite_number(row.get("performance_score"))
    raw_grade = row.get("score_grade")
    grade = str(raw_grade).strip() if raw_grade is not None else ""
    deal_breakers = _string_list(
        row.get("score_deal_breakers", row.get("score_deal_breakers_json"))
    )
    unavailable_reasons = _string_list(
        row.get(
            "score_unavailable_reasons",
            row.get("score_unavailable_reasons_json"),
        )
    )
    version = str(row.get("scoring_version") or "unknown")

    available = score is not None and bool(grade)
    if available:
        value_text = f"{score:.2f}/100"
        display_text = f"{grade} {value_text}"
        status = str(row.get("score_status") or ("rejected" if grade == "F*" else "complete"))
        if deal_breakers:
            reason = "Deal-breaker(s): " + "; ".join(deal_breakers)
        else:
            reason = str(row.get("score_recommendation") or "Research ranking only")
    else:
        score = None
        grade = None
        value_text = "N/A"
        display_text = "N/A"
        status = "unavailable"
        reason = (
            "Unavailable: " + "; ".join(unavailable_reasons)
            if unavailable_reasons
            else "Unavailable: no usable stored score or grade"
        )

    export_text = f"{display_text} ({version}) — {reason}"
    return {
        "available": available,
        "status": status,
        "score": score,
        "grade": grade,
        "version": version,
        "value_text": value_text,
        "display_text": display_text,
        "reason": reason,
        "deal_breakers": deal_breakers,
        "unavailable_reasons": unavailable_reasons,
        "export_text": export_text,
    }


def needs_ratio_check(row):
    """Limit trade lookups to possible Freqtrade placeholders."""
    return row.get("profit_factor") == 0 or row.get("expectancy_ratio") == 100 or any(
        row.get(key) == -100 for key in ("sortino", "calmar", "sharpe")
    )


def ratio_notes(row, evidence=None):
    """Explain placeholders only when the closed trades confirm the denominator."""
    total = row.get("total_trades")
    if total == 0 and not row.get("trades"):
        notes = {key: "No closed trades. This ratio cannot be calculated reliably."
                for key in ("profit_factor", "sortino", "calmar", "sharpe")
                if row.get(key) in (0, -100)}
        if row.get("expectancy_ratio") == 100:
            notes["expectancy_ratio"] = "No closed trades. This ratio cannot be calculated reliably."
        return notes
    if not needs_ratio_check(row):
        return {}
    if evidence is None:
        trades = row.get("trades")
        if not isinstance(trades, list) or not trades or len(trades) != total:
            return {}
        profits = [_finite_number(t.get("profit_abs")) for t in trades if isinstance(t, dict)]
        if len(profits) != total or None in profits:
            return {}
        losses = [p for p in profits if p < 0]
        low, high = min(profits), max(profits)
        worst, best_loss = min(losses, default=None), max(losses, default=None)
    else:
        count, valid, low, high, worst, best_loss = evidence
        if not count or count != total or valid != count:
            return {}
    notes = {}
    no_losses = "No losing trades observed. This ratio cannot be calculated reliably."
    if low >= 0 and row.get("profit_factor") == 0:
        notes["profit_factor"] = no_losses + " Profit Factor divides gross profit by gross loss."
    if low >= 0 and row.get("expectancy_ratio") == 100:
        notes["expectancy_ratio"] = no_losses + " Expectancy Ratio requires an average loss."
    if row.get("sortino") == -100 and worst == best_loss:
        notes["sortino"] = (no_losses if low >= 0 else
                            "Losing trades show no variation. Sortino requires downside deviation.")
    if row.get("calmar") == -100 and low >= 0 and row.get("max_drawdown_account", 0) == 0:
        notes["calmar"] = no_losses + " Closed trades show no drawdown. Open positions can still lose value."
    if row.get("sharpe") == -100 and low == high:
        notes["sharpe"] = "Trade profits show no variation. Sharpe requires nonzero volatility."
    return notes
