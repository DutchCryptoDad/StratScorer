"""Dependency-free field selection shared by Flask and the MCP adapter."""

from datetime import datetime

RESULT_FIELDS = (
    "id strategy_name timeframe timerange effective_market_type scoring_version run_date total_trades winrate "
    "profit_total profit_total_pct profit_factor max_drawdown_account sharpe sortino calmar cagr "
    "performance_score score_grade score_status ranking_score ranking_method overall_score overall_status evidence_count trial_count"
)


def daily_page(data, page, limit):
    """Select normalized observations with a base that crosses page boundaries."""
    rows = data["series"]
    start = (page - 1) * limit
    items = []
    for index in range(start, min(start + limit, len(rows))):
        row = rows[index]
        prior = rows[max(0, index - 1)]
        gap = (datetime.fromisoformat(row["date"]) - datetime.fromisoformat(prior["date"])).days
        item = {"date": row["date"], "base_date": prior["date"], "gap_days": max(0, gap - 1),
                "filled": False}
        for key in ("btc", "strategy"):
            item[key] = row[key]
            item[key + "_return_pct"] = (row[key] / prior[key] - 1) * 100 if prior[key] > 0 else None
        items.append(item)
    return {"page": page, "per_page": limit, "total": len(rows),
            "total_pages": max(1, (len(rows) + limit - 1) // limit),
            "dataset_sha256": data["coverage"].get("dataset", {}).get("sha256"), "items": items}
