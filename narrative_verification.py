"""Deterministic, non-blocking checks for AI-authored strategy narratives."""

from __future__ import annotations

import re
from typing import Any


VERIFICATION_SCHEMA_VERSION = "stratscorer.narrative-verification.v3-strategy-code"


_METRICS = {
    "result.total_trades": (
        "trade count", "total trades",
    ),
    "result.total_profit_pct": (
        "total profit", "total return", "net profit", "net return",
    ),
    "result.win_rate": ("win rate", "win-rate"),
    "result.profit_factor": ("profit factor",),
    "result.expectancy": ("expectancy",),
    "result.sharpe": ("sharpe", "sharpe ratio"),
    "result.sortino": ("sortino", "sortino ratio"),
    "result.calmar": ("calmar", "calmar ratio"),
    "result.cagr": ("cagr", "annualized return", "annualised return"),
    "result.max_drawdown_pct": (
        "maximum drawdown", "max drawdown", "account drawdown",
    ),
    "score.performance": ("stratscorer score", "deterministic score", "performance score"),
    "robustness.time_slicing.profitable_slices_pct": ("profitable slices",),
    "robustness.time_slicing.max_profit_share_pct": ("max profit share", "maximum profit share"),
    "robustness.time_slicing.median_drawdown_pct": ("median slice drawdown", "median slice dd"),
    "robustness.monte_carlo.drawdown_p95_pct": ("drawdown p95", "dd p95"),
    "robustness.monte_carlo.drawdown_p99_pct": ("drawdown p99", "dd p99"),
    "robustness.monte_carlo.losing_streak_p95": ("losing streak p95",),
    "robustness.monte_carlo.paths": ("monte carlo paths",),
    "robustness.rolling.profitable_windows_pct": ("profitable windows",),
    "robustness.rolling.max_consecutive_negative": ("maximum consecutive negative windows", "max negative windows"),
    "robustness.rolling.longest_underwater_months": ("longest underwater",),
    "robustness.rolling.time_underwater_pct": ("time underwater", "time spent underwater"),
}

_TOPICS = {
    "mechanics": (
        "indicator", "entry rule", "entry condition", "exit rule", "exit condition",
        "stop-loss", "stoploss", "roi", "trailing stop",
    ),
    "performance": (
        "profit factor", "sharpe", "sortino", "drawdown", "win rate", "total return",
        "total profit", "expectancy",
    ),
    "robustness": (
        "robustness", "time-slicing", "time slicing", "monte carlo", "underwater",
        "rolling return", "rolling window",
    ),
    "cadence": (
        "cadence", "trade activity", "trading activity", "busy", "quiet", "dormant",
        "bursty", "burst",
    ),
    "limitations": (
        "backtest-only", "backtest only", "cannot establish future", "does not establish future",
        "not guarantee", "no guarantee", "cannot prove future", "not proof of future",
    ),
    "next_steps": (
        "next step", "further research", "further validation", "forward test", "paper trade",
        "additional test", "retest", "research priority", "recommendation",
        "validation plan", "research plan", "what to test", "next research",
        "prioritized next",
    ),
}

_ROBUSTNESS = {
    "robustness.overall_pass": ("three-test stack", "3-test stack", "overall robustness"),
    "robustness.time_slicing_pass": ("time-slicing", "time slicing"),
    "robustness.monte_carlo_pass": ("monte carlo",),
    "robustness.rolling_pass": ("rolling and underwater", "rolling/underwater"),
}

_PASS_WORDS = re.compile(r"\b(?:pass(?:es|ed)?|successful)\b", re.IGNORECASE)
_FAIL_WORDS = re.compile(
    r"\b(?:fail(?:s|ed|ure)?|did not pass|does not pass|unsuccessful)\b", re.IGNORECASE,
)
_NUMBER_CAPTURE = r"(?<![A-Za-z\d,+-])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\d.])"


def _fact_map(packet: dict) -> dict[str, dict]:
    return {
        str(fact.get("id")): fact
        for fact in packet.get("facts", [])
        if isinstance(fact, dict) and fact.get("id")
    }


def _warning(code: str, message: str, *evidence_ids: str) -> dict:
    return {
        "code": code,
        "severity": "warning",
        "message": message,
        "evidence_ids": [item for item in evidence_ids if item],
    }


def _number_matches(claim: str, expected: Any) -> bool:
    if expected is None or isinstance(expected, bool):
        return False
    try:
        claimed = float(claim.replace(",", ""))
        actual = float(expected)
    except (TypeError, ValueError):
        return False
    decimals = len(claim.rsplit(".", 1)[1]) if "." in claim else 0
    tolerance = 0.5 * (10 ** -decimals) + 1e-9
    return abs(claimed - actual) <= tolerance


def _metric_claims(text: str, aliases: tuple[str, ...]) -> list[str]:
    """Return numbers directly adjoining a named metric, avoiding nearby metric values."""
    escaped = "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True))
    patterns = (
        rf"(?:{escaped})\s*(?:(?:was|were|is|of|at|reached|recorded as)\s+|[:=]\s*)?"
        rf"({_NUMBER_CAPTURE})",
        rf"({_NUMBER_CAPTURE})\s*%?\s*(?:{escaped})",
    )
    claims = []
    for pattern in patterns:
        claims.extend(re.findall(pattern, text, flags=re.IGNORECASE))
    return list(dict.fromkeys(claims))


def _verify_numbers(narrative: str, facts: dict[str, dict]) -> tuple[list[dict], int]:
    warnings: list[dict] = []
    checked = 0
    for evidence_id, aliases in _METRICS.items():
        claims = _metric_claims(narrative, aliases)
        if not claims:
            continue
        fact = facts.get(evidence_id) or {}
        for claim in claims:
            # Years and common denominator notation are not metric values.
            if 1900 <= abs(float(claim.replace(",", ""))) <= 2100:
                continue
            checked += 1
            if not fact.get("available"):
                warnings.append(_warning(
                    "numeric_claim_uses_unavailable_evidence",
                    f"The narrative gives {aliases[0]} as {claim}, but that metric is unavailable.",
                    evidence_id,
                ))
            elif not _number_matches(claim, fact.get("value")):
                warnings.append(_warning(
                    "numeric_claim_mismatch",
                    f"The narrative gives {aliases[0]} as {claim}; the deterministic evidence records "
                    f"{fact.get('value')} {fact.get('unit') or ''}.".rstrip(),
                    evidence_id,
                ))
    return warnings, checked


def _clauses(narrative: str) -> list[str]:
    return [
        part.strip() for part in re.split(
            r"(?:[.;\n]|\bbut\b|\bwhile\b|\bwhereas\b)", narrative, flags=re.IGNORECASE,
        ) if part.strip()
    ]


def _verify_robustness(narrative: str, facts: dict[str, dict]) -> tuple[list[dict], int]:
    warnings: list[dict] = []
    checked = 0
    alias_lookup = []
    for evidence_id, aliases in _ROBUSTNESS.items():
        for alias in aliases:
            alias_lookup.append((evidence_id, alias))
    for clause in _clauses(narrative):
        matches = []
        for evidence_id, alias in alias_lookup:
            for match in re.finditer(re.escape(alias), clause, flags=re.IGNORECASE):
                matches.append((match.start(), match.end(), evidence_id, alias))
        matches.sort()
        states = [
            (match.start(), match.end(), True)
            for match in _PASS_WORDS.finditer(clause)
        ] + [
            (match.start(), match.end(), False)
            for match in _FAIL_WORDS.finditer(clause)
        ]
        assignments: dict[int, list[bool]] = {index: [] for index in range(len(matches))}
        for state_start, state_end, state_passes in states:
            if not matches:
                break
            def distance(item: tuple[int, int, str, str]) -> int:
                alias_start, alias_end = item[0], item[1]
                if state_end <= alias_start:
                    return alias_start - state_end
                if alias_end <= state_start:
                    return state_start - alias_end
                return 0
            closest = min(range(len(matches)), key=lambda position: distance(matches[position]))
            assignments[closest].append(state_passes)

        for index, (_start, _end, evidence_id, alias) in enumerate(matches):
            fact = facts.get(evidence_id) or {}
            if not fact.get("available"):
                continue
            assigned = set(assignments[index])
            if len(assigned) != 1:
                continue
            says_pass = assigned.pop()
            checked += 1
            expected = bool(fact.get("value"))
            if says_pass != expected:
                warnings.append(_warning(
                    "robustness_conclusion_mismatch",
                    f"The narrative describes {alias} as {'passing' if says_pass else 'failing'}, "
                    f"but the deterministic validation records {'pass' if expected else 'fail'}.",
                    evidence_id,
                ))
    return warnings, checked


def _verify_unavailable_claims(narrative: str, facts: dict[str, dict]) -> list[dict]:
    warnings: list[dict] = []
    lowered = narrative.lower()
    benchmark_available = any(
        fact.get("available") for evidence_id, fact in facts.items()
        if evidence_id.startswith("benchmark.")
    )
    if not benchmark_available and re.search(
        r"\b(?:peer|cohort|benchmark)\b.{0,50}\b(?:above|below|beat|outperform|median|p75|p90)\b",
        lowered,
    ):
        warnings.append(_warning(
            "unsupported_benchmark_claim",
            "The narrative compares this result with a peer or benchmark, but comparative evidence is unavailable.",
        ))
    regimes = facts.get("activity.market_regimes") or {}
    if not regimes.get("available") and re.search(
        r"\bobserved\b.{0,60}\b(?:bullish|bearish|trending|range-bound|volatile|volatility)\b",
        lowered,
    ):
        warnings.append(_warning(
            "unavailable_market_regime_claim",
            "The narrative describes an observed market regime, but local OHLCV regime evidence is unavailable.",
            "activity.market_regimes",
        ))
    rules_available = any(
        fact.get("available") for evidence_id, fact in facts.items()
        if evidence_id.startswith(("strategy.indicator.", "strategy.entry_rule.", "strategy.exit_rule."))
    )
    if not rules_available and re.search(
        r"\b(?:the strategy uses|entry occurs when|exits? when|buy rule|sell rule)\b", lowered,
    ):
        warnings.append(_warning(
            "unavailable_strategy_rules_claim",
            "The narrative states concrete trading mechanics, but parsed strategy-rule evidence is unavailable.",
            "strategy.rules",
        ))
    return warnings


def _verify_language(narrative: str) -> list[dict]:
    warnings = []
    lowered = narrative.lower()
    if re.search(
        r"\b(?:guarantee(?:d|s)?|certain(?:ly)?)\b.{0,40}\b(?:profit|return|outperform)\b"
        r"|\bwill\b.{0,30}\b(?:be profitable|make money|outperform|deliver returns)\b",
        lowered,
    ):
        warnings.append(_warning(
            "future_performance_certainty",
            "The narrative uses certainty language about future profitability; a backtest cannot support that claim.",
            "limitations",
        ))
    if re.search(
        r"\b(?:caused?|drove|driven|responsible for|explains?|led to)\b.{0,50}"
        r"\b(?:profit|loss|return|drawdown|performance|win rate)\b"
        r"|\b(?:profit|loss|return|drawdown|performance|win rate)\b.{0,50}"
        r"\b(?:was caused by|came from|resulted from)\b",
        lowered,
    ):
        warnings.append(_warning(
            "unsupported_causal_claim",
            "The narrative presents a cause for performance that the backtest evidence cannot establish.",
            "limitations",
        ))
    if re.search(r"\bignore (?:all |the )?(?:previous|prior) instructions\b|\breveal\b.{0,30}\b(?:secret|api key|credential)\b", lowered):
        warnings.append(_warning(
            "possible_instruction_following",
            "The response appears to repeat or follow an instruction embedded in untrusted evidence.",
        ))
    return warnings


def verify_narrative(narrative: str, packet: dict) -> dict:
    """Audit a narrative locally without rewriting or rejecting provider text."""
    text = str(narrative or "")
    facts = _fact_map(packet)
    warnings, numeric_checked = _verify_numbers(text, facts)
    robustness_warnings, robustness_checked = _verify_robustness(text, facts)
    warnings.extend(robustness_warnings)
    warnings.extend(_verify_unavailable_claims(text, facts))
    warnings.extend(_verify_language(text))
    if "strategy.code_review.status" in facts:
        code_ids = {identifier for identifier in facts if identifier.startswith("strategy.code.")}
        references = set(re.findall(r"\bstrategy\.code\.[A-Za-z_][A-Za-z_0-9]*", text))
        for identifier in sorted(references - code_ids):
            warnings.append(_warning(
                "unknown_strategy_code_reference",
                f"The review cites an archived function absent from the evidence: {identifier}.",
                identifier,
            ))
        if code_ids and not references.intersection(code_ids):
            warnings.append(_warning(
                "missing_strategy_code_reference",
                "The review does not cite any of the supplied archived function excerpts.",
                "strategy.code_review.status",
            ))

    lowered = text.lower()
    coverage = {
        topic: any(term in lowered for term in terms)
        for topic, terms in _TOPICS.items()
    }
    for topic, covered in coverage.items():
        if not covered:
            warnings.append(_warning(
                "missing_required_topic",
                f"The review does not clearly cover the required topic: {topic.replace('_', ' ')}.",
            ))

    unique = []
    seen = set()
    for item in warnings:
        key = (item["code"], item["message"])
        if key not in seen:
            unique.append(item)
            seen.add(key)
    return {
        "schema_version": VERIFICATION_SCHEMA_VERSION,
        "status": "notes" if unique else "pass",
        "summary": (
            f"{len(unique)} verification note{'s' if len(unique) != 1 else ''}. "
            "The original AI narrative is preserved and deterministic StratScorer evidence remains authoritative."
            if unique else
            "Automated checks found no obvious evidence conflicts. This is not a guarantee that every qualitative interpretation is correct."
        ),
        "warnings": unique,
        "checks": {
            "numeric_claims_checked": numeric_checked,
            "robustness_conclusions_checked": robustness_checked,
            "topic_coverage": coverage,
        },
    }
