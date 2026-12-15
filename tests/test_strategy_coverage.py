"""Tests for bounded strategy coverage aggregation and pagination."""

import strategy_coverage


def test_query_coverage_filters_sorts_and_paginates(monkeypatch):
    monkeypatch.setattr(
        strategy_coverage.database,
        "get_strategy_coverage_aggregates",
        lambda: (
            [
                {"strategy_name": "Alpha", "total_backtests": 2, "last_tested": "2026-01-02"},
                {"strategy_name": "Missing", "total_backtests": 1, "last_tested": "2026-01-01"},
            ],
            [
                {"strategy_name": "Beta", "pending_jobs": 0, "failed_jobs": 3},
                {"strategy_name": "Gamma", "pending_jobs": 1, "failed_jobs": 0},
            ],
        ),
    )
    inventory = [
        {"coverage_name": "Alpha", "filename": "Alpha.py"},
        {"coverage_name": "Alpha", "filename": "AlphaAlias.py"},
        {"coverage_name": "Beta", "filename": "Beta.py"},
        {"coverage_name": "Gamma", "filename": "Gamma.py"},
        {"coverage_name": "NeverRun", "filename": "NeverRun.py"},
    ]

    result = strategy_coverage.query_coverage(
        inventory, status="all", sort="name", page=2, per_page=2
    )

    assert result["coverage_summary"] == {
        "total_available": 5,
        "tested": 1,
        "failed": 1,
        "in_progress": 1,
        "not_tested": 1,
        "missing": 1,
    }
    assert result["pagination"] == {"page": 2, "per_page": 2, "total": 5, "total_pages": 3}
    assert [row["name"] for row in result["strategies"]] == ["Gamma", "Missing"]

    failed = strategy_coverage.query_coverage(inventory, status="failed")
    assert [row["name"] for row in failed["strategies"]] == ["Beta"]
    assert strategy_coverage.coverage_names(inventory, "not_tested") == ["NeverRun"]
