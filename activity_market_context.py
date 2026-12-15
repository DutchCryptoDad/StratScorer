"""Optional OHLCV market-regime enrichment executed with Freqtrade's Python."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import subprocess
from typing import Any


SAFE_TIMEFRAME = re.compile(r"^[1-9][0-9]*[mhdw]$")
SAFE_PAIR = re.compile(r"^[A-Za-z0-9._/-]+(?::[A-Za-z0-9._-]+)?$")


def _candidate_file(data_root: Path, pair: str, timeframe: str, trading_mode: str) -> Path | None:
    if not SAFE_PAIR.fullmatch(pair) or not SAFE_TIMEFRAME.fullmatch(timeframe):
        return None
    slug = pair.replace("/", "_").replace(":", "_")
    if trading_mode == "futures":
        candidate = data_root / "futures" / f"{slug}-{timeframe}-futures.feather"
    else:
        candidate = data_root / f"{slug}-{timeframe}.feather"
    resolved_root = data_root.resolve()
    resolved = candidate.resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        return None
    return resolved if resolved.is_file() else None


def enrich_with_market_context(
    analysis: dict[str, Any],
    *,
    pairs: list[str],
    timeframe: str,
    trading_mode: str,
    data_root: str,
    freqtrade_dir: str,
    timeout: int = 30,
) -> dict[str, Any]:
    """Run the Feather reader in Freqtrade's environment and merge its result."""
    root = Path(data_root)
    files = []
    missing = []
    for pair in pairs:
        path = _candidate_file(root, pair, timeframe, trading_mode)
        if path is None:
            missing.append(pair)
        else:
            files.append({"pair": pair, "path": str(path)})
    if not files:
        analysis["warnings"].append("OHLCV market context unavailable: no matching local candle files.")
        analysis["market_context"] = {"status": "unavailable", "missing_pairs": missing}
        return analysis

    python = Path(freqtrade_dir) / ".venv" / "bin" / "python"
    if not python.is_file():
        analysis["warnings"].append("OHLCV market context unavailable: Freqtrade Python was not found.")
        analysis["market_context"] = {"status": "unavailable", "missing_pairs": missing}
        return analysis
    request_payload = {
        "files": files,
        "timeframe": timeframe,
        "periods": [{"start": item["start"], "end": item["end"]} for item in analysis["periods"]],
    }
    try:
        completed = subprocess.run(
            [str(python), str(Path(__file__).resolve()), "--worker"],
            input=json.dumps(request_payload),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        analysis["warnings"].append(f"OHLCV market context unavailable: {type(exc).__name__}.")
        analysis["market_context"] = {"status": "unavailable", "missing_pairs": missing}
        return analysis
    if completed.returncode != 0:
        analysis["warnings"].append("OHLCV market context unavailable: local candle reader failed.")
        analysis["market_context"] = {"status": "unavailable", "missing_pairs": missing}
        return analysis
    try:
        market = json.loads(completed.stdout)
    except json.JSONDecodeError:
        analysis["warnings"].append("OHLCV market context unavailable: invalid candle-reader response.")
        analysis["market_context"] = {"status": "unavailable", "missing_pairs": missing}
        return analysis
    for period, context in zip(analysis["periods"], market.get("periods", [])):
        period["market_context"] = context
    analysis["market_context"] = {
        "status": "complete",
        "source": "local Freqtrade OHLCV Feather files",
        "loaded_pairs": [item["pair"] for item in files],
        "missing_pairs": missing,
        "method": "Equal-weight pair return; realized candle volatility; trend signal-to-noise threshold 0.75.",
    }
    if missing:
        analysis["warnings"].append(f"OHLCV files missing for {len(missing)} selected pair(s).")
    return analysis


def _timeframe_seconds(timeframe: str) -> int:
    amount = int(timeframe[:-1])
    return amount * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[timeframe[-1]]


def _percentile(values: list[float], percentile: float) -> float:
    values = sorted(values)
    if not values:
        return 0.0
    index = (len(values) - 1) * percentile
    lower, upper = math.floor(index), math.ceil(index)
    if lower == upper:
        return values[lower]
    return values[lower] * (upper - index) + values[upper] * (index - lower)


def _worker() -> int:
    import pandas as pd

    payload = json.load(__import__("sys").stdin)
    frames = []
    for item in payload["files"]:
        frame = pd.read_feather(item["path"], columns=["date", "close"])
        frame["date"] = pd.to_datetime(frame["date"], utc=True)
        frames.append((item["pair"], frame.sort_values("date")))
    seconds = _timeframe_seconds(payload["timeframe"])
    output = []
    for period in payload["periods"]:
        start = pd.Timestamp(period["start"])
        end = pd.Timestamp(period["end"])
        pair_metrics = []
        for pair, frame in frames:
            selected = frame[(frame["date"] >= start) & (frame["date"] < end)]
            if len(selected) < 2:
                continue
            returns = selected["close"].pct_change().dropna()
            realized_vol = float(returns.std(ddof=0) * math.sqrt(len(returns)) * 100)
            period_return = float((selected["close"].iloc[-1] / selected["close"].iloc[0] - 1.0) * 100)
            expected = max(1, int((end.timestamp() - start.timestamp()) / seconds))
            pair_metrics.append({
                "pair": pair,
                "return_pct": period_return,
                "realized_volatility_pct": realized_vol,
                "candle_count": int(len(selected)),
                "coverage": min(1.0, len(selected) / expected),
            })
        if not pair_metrics:
            output.append({"status": "no_data"})
            continue
        market_return = sum(item["return_pct"] for item in pair_metrics) / len(pair_metrics)
        volatility = sum(item["realized_volatility_pct"] for item in pair_metrics) / len(pair_metrics)
        signal = market_return / max(volatility, 1e-9)
        trend = "bullish" if signal >= 0.75 else "bearish" if signal <= -0.75 else "ranging"
        coverage = sum(item["coverage"] for item in pair_metrics) / len(pair_metrics)
        output.append({
            "status": "available" if coverage >= 0.8 else "partial",
            "market_return_pct": market_return,
            "realized_volatility_pct": volatility,
            "trend_regime": trend,
            "volatility_regime": "pending",
            "pair_count": len(pair_metrics),
            "candle_count": sum(item["candle_count"] for item in pair_metrics),
            "coverage": coverage,
        })
    volatilities = [
        item["realized_volatility_pct"] for item in output
        if item.get("status") in {"available", "partial"}
    ]
    low, high = _percentile(volatilities, 0.25), _percentile(volatilities, 0.75)
    for item in output:
        if item.get("status") not in {"available", "partial"}:
            continue
        value = item["realized_volatility_pct"]
        item["volatility_regime"] = "low" if value < low else "high" if value > high else "normal"
    print(json.dumps({"periods": output}))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    args = parser.parse_args()
    raise SystemExit(_worker() if args.worker else 2)
