"""Deterministic BTC buy-and-hold comparison for stored backtest results."""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping
import math

import numpy as np
import pandas as pd

from comparison_charts import build_equity_history


SCHEMA_VERSION = "stratscorer.btc-benchmark.v2"


def benchmark_path(configured, data_dir):
    """Use a verified local download in preference to the default checkout copy."""
    default = Path(__file__).resolve().parent / "btc-data" / "BTC_USDT-1d.feather"
    local = Path(data_dir) / default.name
    if Path(configured) == default and local.is_file():
        return local
    return Path(configured)


def load_btc_daily(path: str | Path) -> pd.DataFrame:
    """Load and validate the local daily BTC Feather file."""
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError("BTC benchmark Feather file was not found")
    payload = source.read_bytes()
    frame = pd.read_feather(BytesIO(payload), columns=["date", "open", "high", "low", "close", "volume"])
    frame["date"] = pd.to_datetime(frame["date"], utc=True, errors="coerce")
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if (frame.date.isna().any() or frame.date.duplicated().any()
            or not frame.date.equals(frame.date.dt.normalize())):
        raise ValueError("Expected unique UTC midnight candles")
    frame = frame.sort_values("date")
    frame = frame.set_index("date")
    if len(frame) < 2 or (frame["close"] <= 0).any() or not np.isfinite(frame["close"]).all():
        raise ValueError("BTC benchmark data needs at least two valid positive daily closes")
    last = frame.index[-1]
    lag = (pd.Timestamp.now(tz="UTC").normalize() - last).days - 1
    frame.attrs["dataset"] = {
        "last_date": last.date().isoformat(), "sha256": sha256(payload).hexdigest(),
        "lag_days": max(0, lag), "stale": lag > 0,
    }
    return frame


def benchmark_status(path):
    """Describe installed coverage without contacting the provider."""
    if not path.is_file():
        return "Benchmark not installed."
    try:
        dataset = load_btc_daily(path).attrs["dataset"]
    except (OSError, ValueError, KeyError):
        return "Benchmark file unreadable. Check the installed data."
    status = f"Installed through {dataset['last_date']} UTC."
    if dataset["stale"]:
        status += f" Warning — {dataset['lag_days']} completed days behind."
    return status


def daily_equity(history):
    """Carry realized balances across the archive’s UTC calendar."""
    day = history.start
    balance = history.starting_balance
    values = {}
    while day <= history.end:
        balance = history.closes.get(day, balance)
        values[day] = balance
        day += pd.Timedelta(days=1)
    return values


def _max_drawdown(values: pd.Series) -> float:
    peaks = values.cummax()
    return float((1.0 - values / peaks).max()) if len(values) else 0.0


def _max_underwater_days(values: pd.Series) -> int:
    below = values < values.cummax()
    longest = current = 0
    for item in below:
        current = current + 1 if item else 0
        longest = max(longest, current)
    return longest


def _metrics(values: pd.Series) -> dict[str, float | int | None]:
    returns = values.pct_change().dropna()
    days = max(1, int((values.index[-1] - values.index[0]).days))
    total = float(values.iloc[-1] / values.iloc[0] - 1.0)
    cagr = float((values.iloc[-1] / values.iloc[0]) ** (365.25 / days) - 1.0)
    volatility = float(returns.std(ddof=1) * math.sqrt(365.25)) if len(returns) > 1 else None
    drawdown = _max_drawdown(values)
    return {
        "total_return_pct": total * 100,
        "cagr_pct": cagr * 100,
        "max_drawdown_pct": drawdown * 100,
        "annualized_volatility_pct": volatility * 100 if volatility is not None else None,
        "return_drawdown_ratio": total / drawdown if drawdown > 0 else None,
        "longest_underwater_days": _max_underwater_days(values),
    }


def _series_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {"date": index.date().isoformat(), **{key: float(value) for key, value in row.items()}}
        for index, row in frame.iterrows()
    ]


def build_btc_benchmark(strategy: Mapping[str, Any], btc_path: str | Path) -> dict[str, Any]:
    """Compare realized daily strategy equity with BTC buy-and-hold and cash."""
    btc = load_btc_daily(btc_path)
    history = build_equity_history(strategy)
    if not history:
        raise ValueError("A realized strategy equity series is unavailable for this result")
    equity = daily_equity(history)
    requested_start = pd.Timestamp(history.start, tz="UTC")
    requested_end = pd.Timestamp(history.end, tz="UTC")
    btc_close = btc.loc[requested_start:requested_end, "close"]
    if len(btc_close) < 2:
        raise ValueError("BTC data does not overlap this backtest")
    start, end = btc_close.index[0], btc_close.index[-1]
    strategy_equity = pd.Series([equity[day.date()] for day in btc_close.index], index=btc_close.index)
    if strategy_equity.iloc[0] <= 0:
        raise ValueError("A positive initial shared balance is required")
    missing = (end - start).days + 1 - len(btc_close)
    normalized = pd.DataFrame({
        "strategy": strategy_equity / strategy_equity.iloc[0] * 100,
        "btc": btc_close / btc_close.iloc[0] * 100,
        "cash": 100.0,
    })
    strategy_returns = normalized["strategy"].pct_change().iloc[1:]
    btc_returns = normalized["btc"].pct_change().iloc[1:]
    variance = float(btc_returns.var(ddof=1))
    correlation = (float(strategy_returns.corr(btc_returns))
                   if variance > 0 and strategy_returns.var(ddof=1) > 0 else None)
    beta = float(strategy_returns.cov(btc_returns) / variance) if variance > 0 else None
    upside = btc_returns > 0
    downside = btc_returns < 0
    upside_capture = (
        float(strategy_returns[upside].mean() / btc_returns[upside].mean() * 100)
        if upside.any() and btc_returns[upside].mean() != 0 else None
    )
    downside_capture = (
        float(strategy_returns[downside].mean() / btc_returns[downside].mean() * 100)
        if downside.any() and btc_returns[downside].mean() != 0 else None
    )
    monthly = normalized.resample("ME").last().pct_change().dropna() * 100
    monthly_rows = [
        {
            "month": date.strftime("%Y-%m"),
            "strategy_return_pct": float(row["strategy"]),
            "btc_return_pct": float(row["btc"]),
            "excess_return_pct": float(row["strategy"] - row["btc"]),
        }
        for date, row in monthly.iterrows()
    ]
    rolling = (strategy_returns - btc_returns).rolling(90, min_periods=30).sum() * 100
    relative = normalized["strategy"] / normalized["btc"]
    drawdowns = pd.DataFrame({
        "strategy": (normalized["strategy"] / normalized["strategy"].cummax() - 1.0) * 100,
        "btc": (normalized["btc"] / normalized["btc"].cummax() - 1.0) * 100,
    })
    series = normalized.copy()
    series["relative_wealth"] = relative
    series["rolling_90d_excess_pct"] = rolling
    series["strategy_drawdown_pct"] = drawdowns["strategy"]
    series["btc_drawdown_pct"] = drawdowns["btc"]
    series = series.replace([np.inf, -np.inf], np.nan).fillna(0.0)

    strategy_metrics = _metrics(normalized["strategy"])
    btc_metrics = _metrics(normalized["btc"])
    warnings = [
        "Strategy equity is a realized daily closed-trade curve, not mark-to-market equity.",
        "BTC is a passive close-to-close buy-and-hold benchmark; fees, slippage, and funding are not added.",
        "Correlation and beta use daily observations and are descriptive, not evidence of causation.",
    ]
    dataset = btc.attrs["dataset"]
    if dataset["stale"]:
        warnings.append(f"BTC data ends {dataset['last_date']} UTC, {dataset['lag_days']} completed days behind.")
    if missing:
        warnings.append(f"{missing} missing BTC days excluded. Changes span gaps between observed closes.")
    if start > requested_start or end < requested_end or missing:
        warnings.append("BTC coverage is partial; metrics use only the overlapping date range.")
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "complete",
        "coverage": {
            "requested_start": requested_start.date().isoformat(),
            "requested_end": requested_end.date().isoformat(),
            "overlap_start": start.date().isoformat(),
            "overlap_end": end.date().isoformat(),
            "days": len(normalized), "missing_days": missing, "dataset": dataset,
            "btc_source": str(Path(btc_path)),
            "alignment": "UTC daily; strategy P&L grouped by close day and no-trade days carried forward",
        },
        "metrics": {
            "strategy": strategy_metrics,
            "btc": btc_metrics,
            "excess_total_return_pct": strategy_metrics["total_return_pct"] - btc_metrics["total_return_pct"],
            "daily_correlation": correlation,
            "daily_beta": beta,
            "upside_capture_pct": upside_capture,
            "downside_capture_pct": downside_capture,
            "monthly_outperformance_pct": (
                float((monthly["strategy"] > monthly["btc"]).mean() * 100) if len(monthly) else None
            ),
        },
        "series": _series_records(series),
        "monthly": monthly_rows,
        "warnings": warnings,
    }
