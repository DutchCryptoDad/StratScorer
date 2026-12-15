"""Small, read-only score and execution evidence for result detail requests."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

import CONFIG
import database
from scoring_preview import archive_preview
from scoring_service import DEFAULT_SCORING_VERSION, V2_VERSION, canonical_hash, indicator_weights
from scoring_v2 import calculate_score, calculate_continuous, continuous_anchors, load_config


def _archive(root, stored, digest, maximum):
    if not stored:
        return {}
    try:
        path = Path(root) / Path(stored).name
        if path.suffix != ".json" or path.is_symlink() or not path.is_file() or path.stat().st_size > maximum:
            return {}
        raw = path.read_bytes()
        if digest and sha256(raw).hexdigest() != digest:
            return {}
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def archived_strategy(row):
    """Use only the requested strategy inside this installation's result directory."""
    data = _archive(CONFIG.trade_data_jsons_dir, row.get("json_file_path"),
                    row.get("result_artifact_hash"), 128 * 1024 * 1024)
    strategies = data.get("strategy")
    strategy = strategies.get(row["strategy_name"]) if isinstance(strategies, dict) else None
    return strategy if isinstance(strategy, dict) else {}


def _number(value):
    return value if type(value) in (float, int) and -1e100 < value < 1e100 else None


def _utc(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo:
            stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
        return stamp.isoformat() + "Z"
    except (ValueError, OverflowError):
        return None


def _metadata(strategy, config):
    exchange = config.get("exchange")
    allowed = exchange.get("pair_whitelist") if isinstance(exchange, dict) else None
    selection = config.get("pair_selection")
    trades = strategy.get("trades")
    pairs = set()
    complete = isinstance(trades, list)
    if complete:
        for trade in trades:
            pair = trade.get("pair") if isinstance(trade, dict) else None
            if isinstance(pair, str) and re.fullmatch(r"[A-Z0-9]{1,20}/[A-Z0-9]{1,16}(:[A-Z0-9]{1,16})?", pair):
                pairs.add(pair)
            else:
                complete = False
    currency = strategy.get("stake_currency", config.get("stake_currency"))
    stake = strategy.get("stake_amount", config.get("stake_amount"))
    market = strategy.get("trading_mode", config.get("trading_mode"))
    return {
        "result_archive": "available" if strategy else "unavailable",
        "config_archive": "available" if config else "unavailable",
        "market": market if market in ("spot", "futures", "margin") else None,
        "start": _utc(strategy.get("backtest_start")), "end": _utc(strategy.get("backtest_end")),
        "starting_balance": _number(strategy.get("starting_balance")),
        "stake_currency": currency if isinstance(currency, str) and re.fullmatch(r"[A-Z0-9]{2,12}", currency) else None,
        "stake_amount": "unlimited" if stake == "unlimited" else _number(stake),
        "configured_fee_ratio": _number(config.get("fee")),
        "pair_selection": selection if selection in ("static", "dynamic", "filtered_or_unknown") else None,
        "configured_pair_count": (len(allowed) if isinstance(allowed, list) and allowed
                                  and not exchange.get("pair_whitelist_partial") else None),
        "traded_pair_count": len(pairs) if complete else None,
        "traded_pairs": sorted(pairs)[:50],
        "traded_pairs_partial": not complete or len(pairs) > 50,
    }


def score_details(row, strategy, config, version=DEFAULT_SCORING_VERSION):
    """Explain v2 using unrounded model values. Never activate a profile."""
    data = {**row, "trades": strategy.get("trades", [])}
    legacy = version == V2_VERSION
    calculator = calculate_score if legacy else calculate_continuous
    score = calculator(data, config=config, explain=True)
    anchors = config["anchors"] if legacy else continuous_anchors(config)
    raw = {"win_rate": row.get("winrate"), "max_drawdown": row.get("max_drawdown_account"),
           "profit_factor_ln": row.get("profit_factor"), "expectancy_r": score["expectancy_r"]}
    indicators = {}
    for key, weight in indicator_weights(config).items():
        value = _number(raw.get(key, row.get(key)))
        normalized = score.get("exact_normalized", {}).get(key)
        anchor = anchors[key]
        indicators[key] = {
            "raw": value, "normalized": normalized, "weight_pct": weight,
            "contribution": normalized * weight / 100 if normalized is not None else (None if legacy else 0.0),
            "scale": ("ln" if legacy else "log1p") if key in ("profit_factor_ln", "total_trades") else "linear",
            "inverse": bool(anchor.get("inverse")),
            "lower": anchor.get("L", anchor.get("min")), "upper": anchor.get("U", anchor.get("max")),
        }
    return {
        "status": score["status"], "total_score": score["total_score"], "grade": score["grade"],
        "config_hash": score["config_hash"], "data_hash": score["data_hash"],
        "indicators": indicators,
        "gates": {} if not legacy else {
            name: config["deal_breakers"][name] for name in ("min_total_trades", "min_profit_factor", "max_drawdown")
        },
        "expectancy_requirements": {} if not legacy else {
            name: config["metric_requirements"][name]
            for name in ("minimum_expectancy_trades", "minimum_expectancy_coverage")
        },
        "expectancy_sample_size": score["expectancy_sample_size"],
        "expectancy_coverage": score["metric_inputs"]["expectancy_r"]["coverage"],
        "reasons": score["deal_breakers"] or score["unavailable_reasons"],
        "unavailable_reasons": score["unavailable_reasons"],
    }


def _historical(row, strategy):
    """Claim historical evidence only after matching the stored inputs and decision."""
    def unavailable(reason):
        return {"source": "historical", "status": "unavailable", "reasons": [reason]}

    if row.get("scoring_version") not in (V2_VERSION, DEFAULT_SCORING_VERSION):
        return unavailable("unsupported_historical_model")
    if not strategy:
        return unavailable("missing_archive")
    if not row.get("scoring_config_hash") or not row.get("scoring_data_hash"):
        return unavailable("missing_provenance")
    config = load_config()
    digest = row["scoring_config_hash"]
    if canonical_hash(config) != digest:
        with closing(database.get_db_connection()) as db:
            profile = db.execute("SELECT config_json FROM scoring_profiles WHERE config_hash=?", (digest,)).fetchone()
        if not profile:
            return unavailable("missing_historical_profile")
        config = json.loads(profile[0])
        if canonical_hash(config) != digest:
            return unavailable("historical_profile_mismatch")
    evidence = score_details(row, strategy, config, row["scoring_version"])
    if (evidence["data_hash"] != row["scoring_data_hash"] or evidence["status"] != row["score_status"]
            or evidence["total_score"] != row["performance_score"] or evidence["grade"] != row["score_grade"]):
        return unavailable("historical_evidence_mismatch")
    return {"source": "historical", **evidence}


def result_evidence(row):
    """Return bounded metadata and historical scoring evidence without raw archives."""
    strategy = archived_strategy(row)
    config = _archive(CONFIG.strategy_and_config_dir, row.get("config_file_path"),
                      row.get("config_artifact_hash"), 2 * 1024 * 1024)
    result = {"metadata": _metadata(strategy, config), "score_evidence": _historical(row, strategy)}
    if strategy and strategy.get("timeframe") == row.get("timeframe"):
        result["score_preview"] = archive_preview(strategy)
    return result
