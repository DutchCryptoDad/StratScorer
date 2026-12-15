"""Public response semantics shared by the local MCP transports."""

from collections import OrderedDict, deque
from math import ceil
from threading import Lock
from time import monotonic


class PublicError(ValueError):
    """Carry only reviewed, constant error details across the SDK boundary."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.payload = {"error_code": code, "message": message, **details}


class CallBudget:
    """Atomic rolling window per caller, with lazy eviction of inactive clients."""

    def __init__(self, clock=monotonic):
        self.clock = clock
        self.clients = OrderedDict()
        self.lock = Lock()

    def charge(self, client):
        """Count a validated, authorized dispatch even if its data lookup fails."""
        with self.lock:
            now = self.clock()
            while self.clients and next(iter(self.clients.values()))[-1] <= now - 60:
                self.clients.popitem(last=False)
            calls = self.clients.setdefault(client, deque())
            while calls and calls[0] <= now - 60:
                calls.popleft()
            if len(calls) < 60:
                calls.append(now)
                self.clients.move_to_end(client)
                allowed = True
            else:
                allowed = False
            remaining = 60 - len(calls)
            info = {"limit": 60, "window_seconds": 60, "remaining": remaining,
                    "retry_after": 0 if remaining else max(1, ceil(calls[0] + 60 - now))}
            if not allowed:
                raise PublicError("rate_limited", "Wait before retrying.", rate_limit=info)
            return info


def availability(result):
    """Report data availability separately from execution and numeric values."""
    if result.get("daily", {}).get("items") == []:
        return "empty"
    metadata = result.get("metadata") or {}
    if (metadata.get("result_archive") == "unavailable" or metadata.get("config_archive") == "unavailable"
            or result.get("score_evidence", {}).get("status") == "unavailable" and "metadata" in result):
        return "partial"
    coverage = result.get("coverage") or {}
    validation = result.get("validation") or {}
    if result.get("status") == "unavailable" or validation.get("status") == "unavailable":
        return "unavailable"
    if coverage.get("included_trade_count") == 0 and not result.get("cost_coverage", {}).get("included_trade_count"):
        return "unavailable"
    if result.get("partial") or coverage.get("partial") or (result.get("cost_coverage") or {}).get("partial"):
        return "partial"
    if "overlap_start" in coverage and (
        coverage.get("missing_days") or coverage["overlap_start"] != coverage.get("requested_start")
        or coverage.get("overlap_end") != coverage.get("requested_end")
    ):
        return "partial"
    if "periods" in result:
        years = result["periods"].get("years", [])
        if not any(row.get("observations") for row in years):
            return "unavailable"
        if any(row.get("coverage") != "complete" for row in years):
            return "partial"
    for field in ("items", "results", "strategies", "rankings"):
        if result.get(field) == []:
            return "empty"
    return "available"
