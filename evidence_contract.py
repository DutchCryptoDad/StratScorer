"""Deterministic evidence contract for grounded AI backtest analysis."""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

import validation


EVIDENCE_SCHEMA_VERSION = "stratscorer.ai-evidence.v7-btc-regime-stress"
EVIDENCE_METHOD_VERSION = "stored-result-and-artifacts.v2"
EVIDENCE_LIMITATIONS = [
    "Backtest evidence does not establish future or live-trading performance.",
    "AI interpretation is advisory and cannot change deterministic scores, gates, or rankings.",
]


class EvidenceFact(BaseModel):
    id: str
    label: str
    value: Any = None
    unit: str | None = None
    available: bool = True
    sample_size: int | None = None
    methodology_version: str
    source_artifact: str


class EvidencePacket(BaseModel):
    schema_version: str = EVIDENCE_SCHEMA_VERSION
    method_version: str = EVIDENCE_METHOD_VERSION
    evidence_stage: Literal["backtest_only"] = "backtest_only"
    strategy_name: str
    timeframe: str
    facts: list[EvidenceFact]
    limitations: list[str] = Field(default_factory=lambda: list(EVIDENCE_LIMITATIONS))
    packet_hash: str = ""


class EvidenceValidationError(ValueError):
    """Raised when AI output is not faithfully grounded in its evidence packet."""


@lru_cache(maxsize=64)
def _cached_activity_context(
    result_path: str, modified_ns: int, strategy_name: str, timeframe: str,
    data_root: str, freqtrade_dir: str, market_data_fingerprint: str,
) -> dict:
    """Build and locally enrich activity periods once per immutable result artifact."""
    # Both values are included in the cache key to invalidate replaced result/candle artifacts.
    del modified_ns, market_data_fingerprint
    from activity_analysis import build_activity_analysis
    from activity_market_context import enrich_with_market_context

    payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
    strategy = (payload.get("strategy") or {}).get(strategy_name, {})
    activity = build_activity_analysis(strategy, timeframe)
    if activity.get("periods"):
        activity = enrich_with_market_context(
            activity, pairs=activity.get("available_pairs", []), timeframe=timeframe,
            trading_mode=str(strategy.get("trading_mode") or "spot"),
            data_root=data_root, freqtrade_dir=freqtrade_dir, timeout=15,
        )
    return activity


def _market_data_fingerprint(strategy: dict, timeframe: str, data_root: str) -> str:
    """Fingerprint only OHLCV files that can affect this result's regime labels."""
    from activity_market_context import _candidate_file

    mode = str(strategy.get("trading_mode") or "spot")
    pairs = sorted({str(trade.get("pair")) for trade in strategy.get("trades", []) if trade.get("pair")})
    states = []
    for pair in pairs:
        path = _candidate_file(Path(data_root), pair, timeframe, mode)
        if path is None:
            states.append((pair, None, None))
        else:
            stat = path.stat()
            states.append((pair, stat.st_size, stat.st_mtime_ns))
    return hashlib.sha256(json.dumps(states, separators=(",", ":")).encode()).hexdigest()


def _fact(
    identifier: str, label: str, value: Any, unit: str | None, source: str,
    *, available: bool = True, sample_size: int | None = None,
    method: str = EVIDENCE_METHOD_VERSION,
) -> EvidenceFact:
    return EvidenceFact(
        id=identifier, label=label, value=value if available else None, unit=unit,
        available=available, sample_size=sample_size,
        methodology_version=method, source_artifact=source,
    )


def _safe_number(value: Any) -> float | int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _ratio_percent(value: Any) -> float | int | None:
    """Convert Freqtrade ratio fields to the percentage units shown in reports."""
    number = _safe_number(value)
    if number is None:
        return None
    percentage = round(float(number) * 100, 10)
    return int(percentage) if percentage.is_integer() else percentage


def _activity_evidence(activity: dict) -> list[EvidenceFact]:
    """Convert deterministic activity analysis into compact, citable AI facts."""
    from activity_analysis import METHOD_VERSION as activity_method

    source = "artifact:freqtrade-result+local-ohlcv"
    summary = activity.get("summary") or {}
    thresholds = activity.get("thresholds") or {}
    window = activity.get("window") or {}
    periods = activity.get("periods") or []
    counts = summary.get("classification_counts") or {}
    trade_count = int(summary.get("trade_count") or 0)
    period_count = int(summary.get("period_count") or len(periods))
    active_windows = sum(1 for period in periods if int(period.get("trade_count") or 0) > 0)

    longest_quiet_run = 0
    current_quiet_run = 0
    longest_zero_trade_run = 0
    current_zero_trade_run = 0
    for period in periods:
        if period.get("classification") in {"quiet", "no_data"}:
            current_quiet_run += 1
            longest_quiet_run = max(longest_quiet_run, current_quiet_run)
        else:
            current_quiet_run = 0
        if int(period.get("trade_count") or 0) == 0:
            current_zero_trade_run += 1
            longest_zero_trade_run = max(longest_zero_trade_run, current_zero_trade_run)
        else:
            current_zero_trade_run = 0

    window_days = int(window.get("days") or 0)
    cadence = {
        "backtest_start": summary.get("backtest_start"),
        "backtest_end": summary.get("backtest_end"),
        "window_mode": window.get("mode"),
        "window_days": window_days,
        "period_count": period_count,
        "active_windows": active_windows,
        "active_window_pct": round(active_windows / period_count * 100, 2) if period_count else None,
        "longest_quiet_run_windows": longest_quiet_run,
        "longest_quiet_run_days": longest_quiet_run * window_days,
        "longest_zero_trade_run_windows": longest_zero_trade_run,
        "longest_zero_trade_run_days": longest_zero_trade_run * window_days,
    }
    facts = [_fact(
        "activity.cadence", "Trading cadence across the complete backtest", cadence, None,
        source, available=bool(periods), sample_size=trade_count or None, method=activity_method,
    )]
    facts.append(_fact(
        "activity.thresholds", "Robust busy and quiet classification thresholds", {
            "median_trades": thresholds.get("median_trades"),
            "mad": thresholds.get("mad"),
            "busy_min_trades": thresholds.get("busy_min_trades"),
            "quiet_max_trades": thresholds.get("quiet_max_trades"),
            "minimum_windows": thresholds.get("minimum_windows"),
            "minimum_filtered_trades": thresholds.get("minimum_filtered_trades"),
            "statistically_eligible": thresholds.get("statistically_eligible"),
        }, None, "artifact:freqtrade-result", available=bool(thresholds),
        sample_size=trade_count or None, method=activity_method,
    ))
    for name in ("busy_profitable", "busy_unprofitable", "quiet", "normal", "no_data"):
        value = _safe_number(counts.get(name))
        facts.append(_fact(
            f"activity.periods.{name}", f"Activity periods: {name}", value, "periods",
            "artifact:freqtrade-result", available=value is not None,
            sample_size=trade_count or None, method=activity_method,
        ))

    # Exceptional periods are the most decision-useful and keep the provider packet bounded.
    exceptional = [
        period for period in periods
        if period.get("classification") in {"busy_profitable", "busy_unprofitable", "quiet"}
    ]
    for index, period in enumerate(exceptional[:24], 1):
        facts.append(_fact(
            f"activity.period.{index}", f"Exceptional activity period {index}", {
                "start": period.get("start"), "end": period.get("end"),
                "classification": period.get("classification"),
                "trade_count": period.get("trade_count"),
                "win_rate_ratio": period.get("win_rate"),
                "total_profit_ratio": period.get("total_profit_ratio"),
                "expectancy_ratio": period.get("expectancy_ratio"),
                "market_context": period.get("market_context"),
            }, None, source, sample_size=int(period.get("trade_count") or 0) or None,
            method=activity_method,
        ))

    regime_counts: dict[str, dict[str, dict[str, int]]] = {}
    for period in periods:
        classification = str(period.get("classification") or "unknown")
        market = period.get("market_context") or {}
        if market.get("status") not in {"available", "partial"}:
            continue
        bucket = regime_counts.setdefault(classification, {"trend": {}, "volatility": {}})
        for key, target in (("trend_regime", "trend"), ("volatility_regime", "volatility")):
            regime = str(market.get(key) or "unknown")
            bucket[target][regime] = bucket[target].get(regime, 0) + 1
    market_status = (activity.get("market_context") or {}).get("status")
    facts.append(_fact(
        "activity.market_regimes", "Observed OHLCV regimes by activity classification",
        regime_counts, None, source, available=bool(regime_counts), sample_size=period_count or None,
        method="local-ohlcv-regime.v1",
    ))
    facts.append(_fact(
        "activity.market_context_status", "Local OHLCV market context status", market_status,
        None, source, available=bool(market_status), method="local-ohlcv-regime.v1",
    ))
    return facts


def _btc_benchmark_evidence(benchmark: dict) -> list[EvidenceFact]:
    """Expose decision-useful BTC comparison facts without daily chart points."""
    from btc_benchmark import SCHEMA_VERSION

    source = "artifact:freqtrade-result+btc-daily-feather"
    metrics = benchmark.get("metrics") or {}
    monthly = benchmark.get("monthly") or []
    ordered_months = sorted(
        monthly, key=lambda item: _safe_number(item.get("excess_return_pct")) or 0.0
    )
    monthly_extremes = {
        "sample_months": len(monthly),
        "weakest_excess_months": ordered_months[:3],
        "strongest_excess_months": list(reversed(ordered_months[-3:])),
    }
    return [
        _fact(
            "btc_benchmark.coverage", "BTC comparison date coverage and alignment",
            benchmark.get("coverage"), None, source, available=bool(benchmark.get("coverage")),
            method=SCHEMA_VERSION,
        ),
        _fact(
            "btc_benchmark.performance", "Strategy and passive BTC performance comparison",
            {
                "strategy": metrics.get("strategy"),
                "btc": metrics.get("btc"),
                "excess_total_return_pct": metrics.get("excess_total_return_pct"),
                "monthly_outperformance_pct": metrics.get("monthly_outperformance_pct"),
            }, None, source, available=bool(metrics), sample_size=len(benchmark.get("series") or []) or None,
            method=SCHEMA_VERSION,
        ),
        _fact(
            "btc_benchmark.relationship", "Daily strategy relationship to BTC",
            {
                "daily_correlation": metrics.get("daily_correlation"),
                "daily_beta": metrics.get("daily_beta"),
                "upside_capture_pct": metrics.get("upside_capture_pct"),
                "downside_capture_pct": metrics.get("downside_capture_pct"),
            }, None, source, available=bool(metrics), sample_size=len(benchmark.get("series") or []) or None,
            method=SCHEMA_VERSION,
        ),
        _fact(
            "btc_benchmark.monthly_extremes", "Strongest and weakest monthly excess returns",
            monthly_extremes, None, source, available=bool(monthly), sample_size=len(monthly) or None,
            method=SCHEMA_VERSION,
        ),
        _fact(
            "btc_benchmark.limitations", "BTC comparison limitations",
            benchmark.get("warnings") or [], None, source, available=True, method=SCHEMA_VERSION,
        ),
    ]


def _regime_stress_evidence(analysis: dict) -> list[EvidenceFact]:
    """Expose compact deterministic regime, cost, activity, and dependency stress facts."""
    from regime_stress import SCHEMA_VERSION

    source = "artifact:freqtrade-result+btc-daily-feather"
    specifications = (
        ("regime_stress.coverage", "BTC entry coverage", analysis.get("coverage")),
        ("regime_stress.cost_coverage", "Cost stress coverage", analysis.get("cost_coverage")),
        ("regime_stress.summary", "Regime and stress summary", analysis.get("summary")),
        ("regime_stress.trend_performance", "Trade performance by BTC trend regime", (analysis.get("regime_performance") or {}).get("trend")),
        ("regime_stress.volatility_performance", "Trade performance by BTC volatility regime", (analysis.get("regime_performance") or {}).get("volatility")),
        ("regime_stress.cost_scenarios", "Incremental round-trip cost scenarios", analysis.get("cost_stress")),
        ("regime_stress.dependency_scenarios", "Profit dependency removal scenarios", analysis.get("dependency_stress")),
        ("regime_stress.activity_matrix", "Trading activity classifications by BTC trend", analysis.get("activity_regime_matrix")),
        ("regime_stress.methodology", "Regime and stress methodology", analysis.get("methodology")),
        ("regime_stress.limitations", "Regime and stress limitations", analysis.get("warnings") or []),
    )
    priced = (analysis.get("cost_coverage") or {}).get("included_trade_count")
    sample_size = int((analysis.get("summary") or {}).get("trade_count") or 0) or None
    return [
        _fact(
            identifier, label, value, None, source, available=value is not None,
            sample_size=priced if identifier.startswith("regime_stress.cost_") else sample_size,
            method=SCHEMA_VERSION,
        )
        for identifier, label, value in specifications
    ]


def _pct(value: Any) -> float | None:
    number = _safe_number(value)
    return round(float(number) * 100, 6) if number is not None else None


def _robustness_evidence(outcome: dict, trade_count: int) -> list[EvidenceFact]:
    """Expose the authoritative validation result and compact decision metrics."""
    source = "artifact:freqtrade-result"
    method = validation.VALIDATION_METHOD_VERSION
    complete = outcome.get("status") == "complete"
    facts = [_fact(
        "robustness.overall_pass", "Three-test stack pass", outcome.get("overall_pass"),
        "boolean", source, available=complete, sample_size=trade_count or None, method=method,
    )]
    components = (
        ("time_slicing", "robustness.time_slicing_pass", "Time-slicing pass"),
        ("monte_carlo", "robustness.monte_carlo_pass", "Monte Carlo pass"),
        ("rolling_underwater", "robustness.rolling_pass", "Rolling and underwater pass"),
    )
    for component_name, evidence_id, label in components:
        component = outcome.get(component_name) or {}
        facts.append(_fact(
            evidence_id, label, component.get("pass"), "boolean", source,
            available=component.get("status") == "complete", sample_size=trade_count or None,
            method=method,
        ))

    time_slicing = outcome.get("time_slicing") or {}
    monte_carlo = outcome.get("monte_carlo") or {}
    rolling = outcome.get("rolling_underwater") or {}
    detail_specs = (
        ("robustness.time_slicing.profitable_slices_pct", "Profitable time slices",
         _pct(time_slicing.get("frac_profitable")), "percent", time_slicing),
        ("robustness.time_slicing.max_profit_share_pct", "Largest share of positive slice profit",
         _pct(time_slicing.get("profit_share_max")), "percent", time_slicing),
        ("robustness.time_slicing.median_drawdown_pct", "Median slice drawdown",
         _pct(time_slicing.get("dd_median_abs")), "percent", time_slicing),
        ("robustness.monte_carlo.drawdown_p95_pct", "Monte Carlo drawdown p95",
         _pct(monte_carlo.get("dd_mc_95")), "percent", monte_carlo),
        ("robustness.monte_carlo.drawdown_p99_pct", "Monte Carlo drawdown p99",
         _pct(monte_carlo.get("dd_mc_99")), "percent", monte_carlo),
        ("robustness.monte_carlo.losing_streak_p95", "Monte Carlo losing streak p95",
         _safe_number(monte_carlo.get("ls_mc_95")), "days", monte_carlo),
        ("robustness.monte_carlo.paths", "Monte Carlo paths",
         _safe_number(monte_carlo.get("n_paths")), "paths", monte_carlo),
        ("robustness.monte_carlo.block_length", "Monte Carlo block length",
         _safe_number(monte_carlo.get("block_len")), "days", monte_carlo),
        ("robustness.rolling.profitable_windows_pct", "Profitable rolling windows",
         _pct(rolling.get("frac_profitable")), "percent", rolling),
        ("robustness.rolling.max_consecutive_negative", "Maximum consecutive negative windows",
         _safe_number(rolling.get("max_consec_neg")), "windows", rolling),
        ("robustness.rolling.longest_underwater_months", "Longest underwater period",
         _safe_number(rolling.get("uw_max_duration_months")), "months", rolling),
        ("robustness.rolling.time_underwater_pct", "Time spent underwater",
         _pct(rolling.get("uw_time_fraction")), "percent", rolling),
        ("robustness.rolling.window_months", "Rolling window length",
         _safe_number((rolling.get("inputs") or {}).get("window_months")), "months", rolling),
    )
    for evidence_id, label, value, unit, component in detail_specs:
        facts.append(_fact(
            evidence_id, label, value, unit, source,
            available=component.get("status") == "complete" and value is not None,
            sample_size=trade_count or None, method=method,
        ))
    for name, component in (
        ("time_slicing", time_slicing), ("monte_carlo", monte_carlo),
        ("rolling", rolling),
    ):
        facts.append(_fact(
            f"robustness.{name}.flags", f"{name.replace('_', ' ').title()} validation flags",
            list(component.get("flags") or []), None, source,
            available=component.get("status") in {"complete", "unavailable"},
            sample_size=trade_count or None, method=method,
        ))
    return facts


def _investigation_evidence(investigation: dict) -> list[EvidenceFact]:
    """Convert bounded trade investigation output into citable provider facts."""
    from result_investigation import INVESTIGATION_METHOD_VERSION

    source = "artifact:freqtrade-result"
    summary = investigation.get("summary") or {}
    trade_count = int(summary.get("trade_count") or 0)
    specifications = (
        ("investigation.summary", "Trade investigation coverage", summary, bool(summary)),
        ("investigation.pairs", "Pair performance and loss contribution", investigation.get("pairs"), bool(investigation.get("pairs"))),
        ("investigation.entries", "Recorded entry-tag performance", investigation.get("entries"), bool(investigation.get("entries"))),
        ("investigation.exits", "Recorded exit-reason performance", investigation.get("exits"), bool(investigation.get("exits"))),
        ("investigation.entry_exit_flows", "Entry-tag to exit-reason flows", investigation.get("entry_exit_flows"), bool(investigation.get("entry_exit_flows"))),
        ("investigation.directions", "Long and short performance", investigation.get("directions"), bool(investigation.get("directions"))),
        ("investigation.outliers.winners", "Largest winning closed trades", (investigation.get("outliers") or {}).get("largest_winners"), bool((investigation.get("outliers") or {}).get("largest_winners"))),
        ("investigation.outliers.losers", "Largest losing closed trades", (investigation.get("outliers") or {}).get("largest_losers"), bool((investigation.get("outliers") or {}).get("largest_losers"))),
        ("investigation.concentration", "Profit, loss, and pair concentration", investigation.get("concentration"), bool(investigation.get("concentration"))),
        ("investigation.drawdowns", "Largest realized closed-trade drawdown episodes and contributors", investigation.get("drawdowns"), bool(investigation.get("drawdowns_available"))),
        ("investigation.limitations", "Trade investigation limitations", investigation.get("limitations"), True),
    )
    return [
        _fact(
            identifier, label, value, None, source, available=available,
            sample_size=trade_count or None, method=INVESTIGATION_METHOD_VERSION,
        )
        for identifier, label, value, available in specifications
    ]


def build_evidence_packet(backtest: dict, comparative_stats: dict | None = None) -> dict:
    """Build the complete, immutable evidence packet sent to an AI provider."""
    import CONFIG
    from ai_config import AIAnalysisConfig
    from strategy_rules import extract_strategy_rules, resolve_archived_path

    result_source = "database:backtests"
    trades = int(_safe_number(backtest.get("total_trades")) or 0)
    specs = (
        ("result.total_trades", "Total trades", "total_trades", "trades", _safe_number),
        ("result.total_profit_pct", "Total profit", "profit_total_pct", "percent", _safe_number),
        ("result.win_rate", "Win rate", "winrate", "percent", _ratio_percent),
        ("result.profit_factor", "Profit factor", "profit_factor", "ratio", _safe_number),
        ("result.sharpe", "Sharpe ratio", "sharpe", "ratio", _safe_number),
        ("result.sortino", "Sortino ratio", "sortino", "ratio", _safe_number),
        ("result.calmar", "Calmar ratio", "calmar", "ratio", _safe_number),
        ("result.cagr", "CAGR", "cagr", "percent", _ratio_percent),
        ("result.expectancy", "Expectancy", "expectancy", "ratio", _safe_number),
        ("result.max_drawdown_pct", "Maximum account drawdown", "max_drawdown_account", "percent", _ratio_percent),
        ("score.performance", "Deterministic StratScorer score", "performance_score", "points_0_100", _safe_number),
    )
    facts = [
        _fact("evidence_stage", "Evidence maturity stage", "backtest_only", None,
              "application:evidence-contract"),
        _fact("limitations", "Evidence limitations", list(EVIDENCE_LIMITATIONS), None,
              "application:evidence-contract"),
    ]
    for identifier, label, key, unit, transform in specs:
        value = transform(backtest.get(key))
        facts.append(_fact(identifier, label, value, unit, result_source,
                           available=value is not None, sample_size=trades or None,
                           method=str(backtest.get("scoring_version") or EVIDENCE_METHOD_VERSION)
                           if identifier.startswith("score.") else EVIDENCE_METHOD_VERSION))

    for identifier, label, key in (
        ("result.strategy_name", "Strategy name", "strategy_name"),
        ("result.timeframe", "Backtest timeframe", "timeframe"),
        ("result.timerange", "Backtest timerange", "timerange"),
    ):
        value = backtest.get(key)
        facts.append(_fact(identifier, label, value, None, result_source, available=bool(value)))

    for identifier, path_value, source_name, archive_dir in (
        ("artifact.result", backtest.get("json_file_path"), "artifact:freqtrade-result",
         CONFIG.trade_data_jsons_dir),
        ("artifact.strategy_source", backtest.get("strategy_file_path"), "artifact:strategy-source",
         CONFIG.strategy_and_config_dir),
        ("artifact.config", backtest.get("config_file_path"), "artifact:freqtrade-config",
         CONFIG.strategy_and_config_dir),
    ):
        resolved = resolve_archived_path(path_value, archive_dir)
        exists = resolved is not None
        digest = None
        if exists:
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        facts.append(_fact(identifier, identifier.replace(".", " ").title(), digest, "sha256",
                           source_name, available=exists))

    strategy_rules = extract_strategy_rules(
        backtest.get("strategy_file_path"), strategy_name=backtest.get("strategy_name"),
        archive_dir=CONFIG.strategy_and_config_dir,
        result_path=backtest.get("json_file_path"), result_archive_dir=CONFIG.trade_data_jsons_dir,
        config_path=backtest.get("config_file_path"),
        config_archive_dir=CONFIG.strategy_and_config_dir,
        require_strategy_match=True,
        include_code_review=AIAnalysisConfig.INCLUDE_ARCHIVED_STRATEGY_EXCERPTS,
        expected_source_hash=backtest.get("strategy_artifact_hash"),
    )
    code_review = strategy_rules.get("code_review")
    if not AIAnalysisConfig.INCLUDE_ARCHIVED_STRATEGY_EXCERPTS:
        code_review = {"status": "disabled", "reason": "Source excerpts are disabled in AI configuration"}
    elif code_review is None:
        code_review = {
            "status": "unavailable",
            "reason": "No parseable archived class matching the recorded strategy name",
        }
    facts.append(_fact(
        "strategy.code_review.status", "Archived strategy code review coverage",
        code_review, None, "artifact:strategy-source", method="strategy-source-excerpt.v1",
    ))
    for name, excerpt in strategy_rules.get("code_excerpts", {}).items():
        facts.append(_fact(
            f"strategy.code.{name}", f"Archived strategy function: {name}",
            excerpt, None, "artifact:strategy-source", method="strategy-source-excerpt.v1",
        ))
    if strategy_rules.get("status") == "available":
        for item in strategy_rules.get("settings", []):
            facts.append(_fact(
                f"strategy.setting.{item['name']}", f"Strategy setting: {item['name']}",
                item.get("value"), None, item.get("source", "artifact:strategy-source"),
                method="strategy-source-ast.v1",
            ))
        for item in strategy_rules.get("parameters", []):
            details = json.dumps(item, sort_keys=True, default=str)
            facts.append(_fact(
                f"strategy.parameter.{item['name']}", f"Strategy parameter: {item['name']}",
                details, None, "artifact:strategy-source", method="strategy-source-ast.v1",
            ))
        for index, item in enumerate(strategy_rules.get("indicators", []), 1):
            details = f"{item['output']} = {item['indicator']}({', '.join(item['settings'])})"
            facts.append(_fact(
                f"strategy.indicator.{index}", f"Strategy indicator {index}", details, None,
                "artifact:strategy-source", method="strategy-source-ast.v1",
            ))
        for category in ("entry_rules", "exit_rules"):
            label = "entry" if category == "entry_rules" else "exit"
            for index, item in enumerate(strategy_rules.get(category, []), 1):
                facts.append(_fact(
                    f"strategy.{label}_rule.{index}",
                    f"Strategy {label} rule {index} ({item['signal']})",
                    item["expression"], None, "artifact:strategy-source",
                    method="strategy-source-ast.v1",
                ))
    else:
        facts.append(_fact(
            "strategy.rules", "Parsed strategy rules", None, None, "artifact:strategy-source",
            available=False, method="strategy-source-ast.v1",
        ))

    comparative_stats = comparative_stats or {}
    for name, unit in (("profit_pct", "percent"), ("sharpe", "ratio"),
                       ("performance_score", "points_0_100")):
        block = comparative_stats.get(name) or {}
        for percentile in ("median", "p75", "p90"):
            value = _safe_number(block.get(percentile))
            facts.append(_fact(
                f"benchmark.{name}.{percentile}",
                f"Peer {name} {percentile}", value, unit, "database:peer-cohort",
                available=value is not None,
                sample_size=int(comparative_stats.get("total_backtests") or 0) or None,
                method="source-timeframe-repeat-median-v1",
            ))

    result_path = resolve_archived_path(backtest.get("json_file_path"), CONFIG.trade_data_jsons_dir)
    robustness_added = False
    activity_added = False
    investigation_added = False
    btc_benchmark_added = False
    regime_stress_added = False
    if result_path and result_path.is_file():
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
            strategy = (payload.get("strategy") or {}).get(backtest.get("strategy_name"), {})
            if strategy.get("trades"):
                from result_investigation import build_result_investigation
                facts.extend(_investigation_evidence(build_result_investigation(strategy)))
                investigation_added = True
                try:
                    activity = _cached_activity_context(
                        str(result_path), result_path.stat().st_mtime_ns,
                        str(backtest.get("strategy_name") or ""),
                        str(backtest.get("timeframe") or ""),
                        str(Path(CONFIG.data_dir) / CONFIG.crypto_exch), str(CONFIG.ft_dir),
                        _market_data_fingerprint(
                            strategy, str(backtest.get("timeframe") or ""),
                            str(Path(CONFIG.data_dir) / CONFIG.crypto_exch),
                        ),
                    )
                    facts.extend(_activity_evidence(activity))
                    activity_added = True
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                try:
                    outcome = validation.run_all(strategy, config=None)
                    validation.validate_result_contract(outcome)
                    facts.extend(_robustness_evidence(outcome, len(strategy["trades"])))
                    robustness_added = True
                except (ValueError, KeyError, TypeError, validation.ValidationContractError):
                    pass
                btc_path = getattr(
                    CONFIG, "btc_benchmark_file",
                    str(Path(__file__).resolve().parent / "btc-data" / "BTC_USDT-1d.feather"),
                )
                try:
                    from btc_benchmark import benchmark_path, build_btc_benchmark
                    btc_path = benchmark_path(btc_path, CONFIG.db_dir)
                    facts.extend(_btc_benchmark_evidence(build_btc_benchmark(strategy, btc_path)))
                    btc_benchmark_added = True
                except (OSError, ValueError, KeyError, TypeError):
                    pass
                try:
                    from regime_stress import build_regime_stress
                    facts.extend(_regime_stress_evidence(build_regime_stress(
                        strategy, str(backtest.get("timeframe") or ""), btc_path
                    )))
                    regime_stress_added = True
                except (OSError, ValueError, KeyError, TypeError):
                    pass
        except (OSError, ValueError, KeyError, TypeError, validation.ValidationContractError):
            pass
    if not investigation_added:
        facts.extend([
            _fact("investigation.summary", "Trade investigation coverage", None, None,
                  "artifact:freqtrade-result", available=False,
                  method="freqtrade-closed-trade-aggregates.v1"),
            _fact("investigation.limitations", "Trade investigation limitations", None, None,
                  "artifact:freqtrade-result", available=False,
                  method="freqtrade-closed-trade-aggregates.v1"),
        ])
    if not activity_added:
        facts.append(_fact("activity.periods.busy_unprofitable",
                           "Activity periods: busy unprofitable", None, "periods",
                           "artifact:freqtrade-result", available=False,
                           method="robust-count-mad-percentile-v1"))
    if not robustness_added:
        facts.append(_fact("robustness.overall_pass", "Three-test stack pass", None,
                           "boolean", "artifact:freqtrade-result", available=False,
                           method=validation.VALIDATION_METHOD_VERSION))
    if not btc_benchmark_added:
        facts.append(_fact(
            "btc_benchmark.performance", "Strategy and passive BTC performance comparison",
            None, None, "artifact:freqtrade-result+btc-daily-feather", available=False,
            method="stratscorer.btc-benchmark.v2",
        ))
    if not regime_stress_added:
        facts.append(_fact(
            "regime_stress.summary", "Regime and stress summary", None, None,
            "artifact:freqtrade-result+btc-daily-feather", available=False,
            method="stratscorer.regime-stress.v2",
        ))

    packet = EvidencePacket(
        strategy_name=str(backtest.get("strategy_name") or "Unknown"),
        timeframe=str(backtest.get("timeframe") or "Unknown"), facts=facts,
    )
    canonical = packet.model_dump(mode="json", exclude={"packet_hash"})
    packet.packet_hash = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return packet.model_dump(mode="json")


def validate_grounded_analysis(analysis: dict, packet: dict) -> None:
    """Reject missing/fabricated citations, forbidden scores, and altered numbers."""
    forbidden = {"performance_score", "robustness_score", "confidence_in_live_trading"}
    if forbidden.intersection(analysis):
        raise EvidenceValidationError("AI output contains model-authored score fields")
    facts = {fact["id"]: fact for fact in packet["facts"]}
    cited = 0

    def supported_numeric_tokens(fact: dict) -> set[str]:
        """Return numeric spellings directly represented by a fact value or unit."""
        tokens: set[str] = set()

        def collect(raw: Any) -> None:
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                number = float(raw)
                tokens.update({f"{number:g}", f"{number:.1f}", f"{number:.2f}"})
            elif isinstance(raw, str):
                tokens.update(match.lstrip("+") for match in re.findall(
                    r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?", raw
                ))
                tokens.update(re.findall(r"(?:19|20)\d{2}", raw))
            elif isinstance(raw, dict):
                for key, value in raw.items():
                    collect(str(key))
                    collect(value)
            elif isinstance(raw, (list, tuple)):
                for item in raw:
                    collect(item)

        collect(fact.get("value"))
        unit = str(fact.get("unit") or "")
        tokens.update(match.lstrip("+") for match in re.findall(
            r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?", unit
        ))
        return tokens

    def walk(value: Any, path: str = "$") -> None:
        nonlocal cited
        if isinstance(value, dict):
            citations = value.get("citations")
            material_keys = {"text", "aspect", "action", "rationale", "interpretation"}
            if material_keys.intersection(value) and (
                not isinstance(citations, list) or not citations
            ):
                raise EvidenceValidationError("Every material statement requires citations")
            if material_keys.intersection(value):
                for citation in citations:
                    if citation not in facts:
                        raise EvidenceValidationError(f"Unknown evidence citation: {citation}")
                    if not facts[citation]["available"]:
                        raise EvidenceValidationError(f"Citation uses unavailable evidence: {citation}")
                    cited += 1
                allowed_numbers = set()
                for citation in citations:
                    allowed_numbers.update(supported_numeric_tokens(facts[citation]))
                for key in material_keys.intersection(value):
                    for token in re.findall(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?", str(value[key])):
                        if token.lstrip("+") not in allowed_numbers:
                            raise EvidenceValidationError(
                                f"Untraceable numeric claim at {path}.{key}: {token}; "
                                f"citations={citations}"
                            )
            elif isinstance(citations, list):
                for citation in citations:
                    if citation not in facts or not facts[citation]["available"]:
                        raise EvidenceValidationError(f"Invalid evidence citation: {citation}")
                    cited += 1
            for key, child in value.items():
                walk(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]")

    walk(analysis)
    for citation_field in ("risk_rating_citations",):
        citations = analysis.get(citation_field)
        if citation_field == "risk_rating_citations" and "risk_rating" not in analysis:
            continue
        if not citations:
            raise EvidenceValidationError(f"Missing citations: {citation_field}")
        for citation in citations:
            if citation not in facts or not facts[citation]["available"]:
                raise EvidenceValidationError(f"Invalid evidence citation: {citation}")
            cited += 1
    if cited == 0:
        raise EvidenceValidationError("AI output contains no evidence citations")
