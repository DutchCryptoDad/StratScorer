"""Public MCP status and rate-limit contract."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from mcp_contract import CallBudget, PublicError, availability


def test_atomic_limit_and_expiry():
    """Only one concurrent request can spend the final slot."""
    now = 5
    budget = CallBudget(lambda: now)
    for count in range(1, 60):
        assert budget.charge("first")["remaining"] == 60 - count

    def attempt(_):
        try:
            return budget.charge("first")["remaining"]
        except PublicError as error:
            assert error.payload["error_code"] == "rate_limited"
            assert error.payload["rate_limit"]["retry_after"] == 60
            assert "first" not in str(error.payload)
            return -1

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(attempt, range(8))) == [-1] * 7 + [0]
    now += 59.9
    assert budget.charge("second")["remaining"] == 59
    with pytest.raises(PublicError) as failure:
        budget.charge("first")
    assert failure.value.payload["rate_limit"]["retry_after"] == 1
    now = 65
    assert budget.charge("first")["remaining"] == 59
    assert budget.charge("second")["remaining"] == 58


@pytest.mark.parametrize("data,expected", [
    ({"results": []}, "empty"),
    ({"daily": {"items": []}, "coverage": {"partial": True}}, "empty"),
    ({"metadata": {"config_archive": "unavailable"}}, "partial"),
    ({"status": "unavailable"}, "unavailable"),
    ({"validation": {"status": "unavailable"}}, "unavailable"),
    ({"coverage": {"partial": True}}, "partial"),
    ({"metrics": {"profit": 0.0}}, "available"),
])
def test_availability(data, expected):
    """Keep emptiness, partial evidence and zero measurements distinct."""
    assert availability(data) == expected
