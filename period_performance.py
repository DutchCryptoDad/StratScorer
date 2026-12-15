"""Calendar-year and Bitcoin-cycle performance from archived daily data."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from activity_market_context import _candidate_file, _timeframe_seconds
from btc_benchmark import daily_equity, load_btc_daily
from comparison_charts import build_equity_history


# UTC dates of Bitcoin blocks 210000, 420000, 630000 and 840000.
HALVINGS = tuple(date.fromisoformat(day) for day in ("2012-11-28", "2016-07-09", "2020-05-11", "2024-04-20"))
HALVING_SOURCE = "https://www.sec.gov/Archives/edgar/data/1640384/000119312525197208/d79633dars.pdf#page=6"
PERIOD_LABELS = {
    "years": "Calendar years",
    "bull_markets": "Bitcoin bull markets",
    "bear_markets": "Bitcoin bear markets",
    "halvings": "Bitcoin halving cycles",
}
METHODOLOGY = (
    "Chart lines are rebased to 0% at the first shared UTC daily close. Benchmark lines show prices across the full "
    "period where available. Strategy equity uses realized closed-trade P&L and only covers recorded backtest dates. "
    "Year and halving tables link from the previous shared close, starting at the first shared close. "
    "Missing price days are skipped. Bull and bear returns restart independently. Bull markets use the lowest BTC daily low and the highest later daily high "
    "within each halving cycle. Bear markets use the largest percentage decline from an earlier high to a later low "
    "within the cycle. Boundaries in the ongoing cycle are provisional."
)


def traded_pairs(strategy):
    """Return pairs with trades in the archived result."""
    return sorted({
        trade["pair"] for trade in strategy.get("trades") or []
        if isinstance(trade, dict) and isinstance(trade.get("pair"), str) and trade["pair"]
    })


def _finite_prices(series):
    numeric = pd.to_numeric(series, errors="coerce")
    valid = numeric[(numeric > 0) & (numeric < float("inf"))]
    return {day.date(): float(value) for day, value in valid.items()}


def _daily_prices(data_root, pair, market, timeframe):
    root = Path(data_root)
    for interval in dict.fromkeys(("1d", timeframe, "4h", "1h", "15m", "5m")):
        path = _candidate_file(root, pair, interval, market)
        if path is None:
            continue
        try:
            frame = pd.read_feather(path, columns=["date", "close"])
            timestamps = pd.to_datetime(frame["date"], utc=True, errors="coerce")
            if interval == "1d":
                frame["date"] = timestamps.dt.normalize()
            else:
                seconds = _timeframe_seconds(interval)
                if seconds >= 86400:
                    continue
                ends = timestamps + pd.Timedelta(seconds=seconds)
                midnight = ends.dt.normalize()
                frame["date"] = (midnight - pd.Timedelta(days=1)).where(ends == midnight)
            frame = frame.dropna(subset=["date"]).drop_duplicates("date", keep="last").set_index("date")
            prices = _finite_prices(frame["close"])
            if prices:
                return prices
        except (OSError, ValueError):
            continue
    return {}


def _window(label, start, end, *, provisional=False, bounds_partial=False):
    return {"label": label, "start": start, "end": end,
            "provisional": provisional, "bounds_partial": bounds_partial}


def _bear_window(bars):
    peak, peak_date = 0, None
    worst, window = 0, (None, None)
    for day, low, high in bars[["low", "high"]].itertuples():
        if peak and 0 < low < peak:
            drawdown = 1 - low / peak
            if drawdown > worst:
                worst, window = drawdown, (peak_date, day.date())
        if peak < high < float("inf"):
            peak, peak_date = high, day.date()
    return window


def _cycle_windows(btc, last_date, halvings):
    cycles, bull_markets, bear_markets = [], [], []
    for index, start in enumerate(halvings):
        provisional = index == len(halvings) - 1
        end = last_date if provisional else halvings[index + 1] - timedelta(days=1)
        if end < start:
            continue
        label = f"{start.year} halving"
        cycles.append(_window(label, start, end, provisional=provisional))
        bars = btc.loc[start.isoformat():end.isoformat(), ["low", "high"]]
        partial = (bars.empty or bars.index[0].date() > start or bars.index[-1].date() < end
                   or len(bars) != (end - start).days + 1 or bars.isna().any().any())
        lows = bars["low"][(bars["low"] > 0) & (bars["low"] < float("inf"))]
        bull_start = bull_end = None
        if not lows.empty:
            trough = lows.idxmin()
            later = bars.loc[bars.index > trough, "high"]
            later = later[(later > 0) & (later < float("inf"))]
            if not later.empty:
                bull_start, bull_end = trough.date(), later.idxmax().date()
        bear_start, bear_end = _bear_window(bars)
        bull_markets.append(_window(
            label, bull_start, bull_end, provisional=provisional, bounds_partial=bool(partial),
        ))
        bear_markets.append(_window(
            label, bear_start, bear_end, provisional=provisional, bounds_partial=bool(partial),
        ))
    return cycles, bull_markets, bear_markets


def _axis_value(day, start, calendar):
    if calendar:
        return (day.replace(year=2000) - date(2000, 1, 1)).days
    return (day - start).days


def _performance(window, equity, prices, *, calendar, latest_day, linked):
    start, end = window["start"], window["end"]
    result = {
        **window,
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "measured_start": None,
        "measured_end": None,
        "observations": 0,
        "coverage": "unavailable",
        "series": {},
        "chart_series": {},
    }
    if start is None or end is None:
        return result

    eligible = {day for day in equity if start <= day <= end}
    active = {name: values for name, values in prices.items() if values}
    shared = set(equity).intersection(*(values.keys() for values in active.values()))
    result["unavailable_series"] = [name for name in prices if name not in active]
    dates = sorted(eligible & shared)
    if not dates or (not linked and len(dates) < 2):
        return result

    base = max((day for day in shared if day < start), default=dates[0]) if linked else dates[0]
    result.update(base_date=base.isoformat(), linked=linked, excluded_days=len(eligible) - len(dates))
    missing_days = (end - start).days + 1 - len(dates)
    result.update({
        "measured_start": dates[0].isoformat(), "measured_end": dates[-1].isoformat(),
        "observations": len(dates),
        "coverage": "partial" if missing_days or window["bounds_partial"] or result["unavailable_series"] else "complete",
    })
    chart_end = min(end, latest_day) if calendar and window["provisional"] else end
    result.update({"chart_start": start.isoformat(), "chart_end": chart_end.isoformat()})
    for name, values in {"Strategy": equity, **active}.items():
        baseline = values[dates[0]]

        def points(days):
            if baseline <= 0:
                return []
            return [
                [day.isoformat(), _axis_value(day, start, calendar), round(100 * (values[day] / baseline - 1), 6)]
                for day in days
            ]

        shared_points = points(dates)
        full_dates = sorted(day for day in values if start <= day <= chart_end)
        opening = values[base]
        change = (values[dates[-1]] - opening) * 100 / opening if opening > 0 else None
        result["series"][name] = {"return_pct": change, "points": shared_points}
        result["chart_series"][name] = {"points": points(full_dates)}
    return result


def _overlapping_windows(history, years, cycles, bull_markets, bear_markets):
    if history is None:
        return {group: [] for group in PERIOD_LABELS}

    def overlaps(window):
        return window["start"] <= history.end and window["end"] >= history.start

    # Unknown trend dates are relevant only when their parent cycle overlaps.
    cycle_by_label = {window["label"]: window for window in cycles}
    return {
        "years": years,
        "bull_markets": [
            window for window in bull_markets
            if overlaps(window if window["start"] is not None else cycle_by_label[window["label"]])
        ],
        "bear_markets": [
            window for window in bear_markets
            if overlaps(window if window["start"] is not None else cycle_by_label[window["label"]])
        ],
        "halvings": [window for window in cycles if overlaps(window)],
    }


def build_period_performance(strategy, btc_path, data_root, selected_pairs=(), market="spot", *,
                             additional_halving_dates=()):
    """Build the shared web/export result with one aligned date set per period."""
    available_pairs = traded_pairs(strategy)
    selected = [pair for pair in dict.fromkeys(selected_pairs) if pair in available_pairs]
    history = build_equity_history(strategy, allow_nonpositive=True)
    equity = daily_equity(history) if history else {}
    prices = {"BTC": {}}
    warnings = []
    try:
        btc = load_btc_daily(btc_path)
        prices["BTC"] = _finite_prices(btc["close"])
    except (OSError, ValueError):
        btc = pd.DataFrame(columns=["low", "high"], index=pd.DatetimeIndex([], tz="UTC"))
        warnings.append("Daily BTC benchmark data is unavailable.")

    for pair in selected:
        prices[pair] = _daily_prices(data_root, pair, market, str(strategy.get("timeframe") or "1d"))
        if not prices[pair]:
            warnings.append(f"No local daily candles for {pair}.")
    if not equity:
        warnings.append("No realized strategy equity is available.")

    halvings = list(HALVINGS)
    for value in dict.fromkeys(additional_halving_dates):
        try:
            halving = date.fromisoformat(value)
        except (TypeError, ValueError):
            warnings.append(f"Ignored invalid additional BTC halving date: {value!r}.")
            continue
        if halving > max(HALVINGS):
            halvings.append(halving)
    halvings.sort()
    last_date = max(prices["BTC"], default=history.end if history else HALVINGS[-1])
    # A configured boundary beyond the available data still closes the prior
    # cycle at its real date; the new cycle appears once there is coverage.
    cycles, bull_markets, bear_markets = _cycle_windows(btc, last_date, halvings)
    today = datetime.now(timezone.utc).date()
    latest_day = min(max(last_date, history.end if history else last_date), today - timedelta(days=1))
    years = [
        _window(str(year), date(year, 1, 1), date(year, 12, 31), provisional=year == today.year)
        for year in range(history.start.year, history.end.year + 1)
    ] if history else []
    groups = _overlapping_windows(history, years, cycles, bull_markets, bear_markets)
    return {
        "available_pairs": available_pairs, "selected_pairs": selected,
        "backtest_coverage": (
            {"start": history.start.isoformat(), "end": history.end.isoformat()} if history else None
        ),
        "sources": {"btc": Path(btc_path).name, "halvings": HALVING_SOURCE},
        "methodology": METHODOLOGY, "warnings": warnings,
        "periods": {
            name: [
                _performance(window, equity, prices, calendar=name == "years",
                             latest_day=latest_day, linked=name in ("years", "halvings"))
                for window in windows
            ]
            for name, windows in groups.items()
        },
    }
