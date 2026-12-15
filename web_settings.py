"""Small data-only schema shared by web, worker and service startup."""

from datetime import datetime
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


LEGACY_FIELDS = {"bt_tf", "bt_tr", "use_timeframe_detail", "timeframe_detail"}

FIELDS = LEGACY_FIELDS | {"data_download_timerange"}


def validate(values):
    """Reject unknown fields and invalid Freqtrade dates and intervals."""
    if not isinstance(values, dict) or set(values) not in (FIELDS, LEGACY_FIELDS):
        raise ValueError("Supply only the supported backtest settings.")
    intervals = values["bt_tf"]
    if not isinstance(intervals, list) or not 1 <= len(intervals) <= 32:
        raise ValueError("Choose 1 to 32 timeframes.")
    for value in [*intervals, values["timeframe_detail"]]:
        if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,3}[smhdwM]", value):
            raise ValueError("Use timeframes such as 5m, 1h or 1d.")
    if len(set(intervals)) != len(intervals) or type(values["use_timeframe_detail"]) is not bool:
        raise ValueError("Check duplicate timeframes and the detail switch.")
    validate_range(values["bt_tr"])
    if "data_download_timerange" in values:
        validate_range(values["data_download_timerange"])
    return values


def validate_range(dates):
    """Require a start and an optional later exclusive end."""
    if not isinstance(dates, str) or not re.fullmatch(r"[0-9]{8}-(?:[0-9]{8})?", dates):
        raise ValueError("Use YYYYMMDD-YYYYMMDD or YYYYMMDD-.")
    start, end = dates.split("-")
    try:
        first = datetime.strptime(start, "%Y%m%d")
        if end and datetime.strptime(end, "%Y%m%d") <= first:
            raise ValueError
    except ValueError:
        raise ValueError("Check dates and their order.") from None


def current(config):
    """Read one complete revision, including the fallback for older settings files."""
    values = {key: getattr(config, key) for key in FIELDS}
    try:
        saved = config.settings_file.read_text()
    except FileNotFoundError:
        return values
    return {**values, **validate(json.loads(saved))}


def save(path, values):
    """Publish a validated settings document atomically."""
    content = json.dumps(validate(values), sort_keys=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as handle:
        handle.write(content)
    Path(handle.name).replace(path)
