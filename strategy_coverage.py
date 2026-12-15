"""Bounded strategy coverage summaries for the Backtests workspace."""

from __future__ import annotations

from math import ceil
from typing import Iterable

import database


SORT_KEYS = {
    "name",
    "filename",
    "status",
    "total_backtests",
    "failed_jobs",
    "pending_jobs",
    "last_tested",
}
STATUS_ORDER = {"succeeded": 1, "in_progress": 2, "failed": 3, "not_tested": 4}


def build_coverage_rows(
    inventory: Iterable[dict[str, object]],
) -> tuple[list[dict[str, object]], dict[str, int]]:
    """Merge available files with SQL-aggregated result and job history."""
    backtests, jobs = database.get_strategy_coverage_aggregates()
    stats: dict[str, dict[str, object]] = {}

    def entry_for(name: str) -> dict[str, object]:
        if name not in stats:
            stats[name] = {
                "name": name,
                "file_exists": False,
                "filename": None,
                "total_backtests": 0,
                "failed_jobs": 0,
                "pending_jobs": 0,
                "last_tested": None,
                "selectable": True,
                "availability_status": "available",
                "availability_reason": None,
            }
        return stats[name]

    available_names = set()
    total_available = 0
    for item in inventory:
        total_available += 1
        name = str(item["coverage_name"])
        available_names.add(name)
        entry = entry_for(name)
        entry["file_exists"] = True
        entry["filename"] = item["filename"]
        entry["selectable"] = bool(item.get("selectable", True))
        entry["availability_status"] = item.get("availability_status", "available")
        entry["availability_reason"] = item.get("availability_reason")

    for row in backtests:
        entry = entry_for(str(row["strategy_name"]))
        entry["total_backtests"] = int(row["total_backtests"] or 0)
        entry["last_tested"] = row["last_tested"]

    for row in jobs:
        entry = entry_for(str(row["strategy_name"]))
        entry["pending_jobs"] = int(row["pending_jobs"] or 0)
        entry["failed_jobs"] = int(row["failed_jobs"] or 0)

    rows = []
    for entry in stats.values():
        if entry["total_backtests"] > 0:
            status = "succeeded"
        elif entry["pending_jobs"] > 0:
            status = "in_progress"
        elif entry["failed_jobs"] > 0:
            status = "failed"
        else:
            status = "not_tested"
        entry["status"] = status
        rows.append(entry)

    summary = {
        "total_available": total_available,
        "tested": sum(
            row["name"] in available_names and row["status"] == "succeeded" for row in rows
        ),
        "failed": sum(
            row["name"] in available_names and row["status"] == "failed" for row in rows
        ),
        "in_progress": sum(
            row["name"] in available_names and row["status"] == "in_progress" for row in rows
        ),
        "not_tested": sum(
            row["name"] in available_names and row["status"] == "not_tested" for row in rows
        ),
        "missing": sum(not row["file_exists"] for row in rows),
    }
    return rows, summary


def query_coverage(
    inventory: Iterable[dict[str, object]],
    *,
    query: str = "",
    status: str = "all",
    sort: str = "name",
    direction: str = "asc",
    page: int = 1,
    per_page: int = 50,
) -> dict[str, object]:
    """Filter, sort, and paginate coverage while retaining global summary counts."""
    rows, summary = build_coverage_rows(inventory)
    normalized_query = query.strip().lower()
    if normalized_query:
        rows = [
            row
            for row in rows
            if normalized_query in str(row["name"]).lower()
            or normalized_query in str(row.get("filename") or "").lower()
        ]
    if status == "missing":
        rows = [row for row in rows if not row["file_exists"]]
    elif status != "all":
        rows = [row for row in rows if row["status"] == status]

    sort = sort if sort in SORT_KEYS else "name"
    reverse = direction == "desc"

    def sort_value(row: dict[str, object]):
        value = row.get(sort)
        if sort == "status":
            return STATUS_ORDER.get(str(value), 99)
        if sort in {"total_backtests", "failed_jobs", "pending_jobs"}:
            return int(value or 0)
        return str(value or "").lower()

    rows.sort(key=lambda row: (sort_value(row), str(row["name"]).lower()), reverse=reverse)
    total = len(rows)
    total_pages = max(1, ceil(total / per_page))
    page = min(max(1, page), total_pages)
    start = (page - 1) * per_page
    return {
        "coverage_summary": summary,
        "strategies": rows[start:start + per_page],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        },
    }


def coverage_names(
    inventory: Iterable[dict[str, object]], status: str
) -> list[str]:
    """Return available names for one explicit operator bulk-selection action."""
    rows, _summary = build_coverage_rows(inventory)
    return sorted(
        (
            str(row["name"])
            for row in rows
            if row["file_exists"] and row["selectable"] and row["status"] == status
        ),
        key=str.lower,
    )
