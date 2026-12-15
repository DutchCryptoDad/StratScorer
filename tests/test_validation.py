import datetime

import pytest

import validation


def _strategy(profits, *, start=10_000.0, first=datetime.datetime(2020, 1, 1), spacing_days=15):
    daily_profit = []
    trades = []
    for index, profit in enumerate(profits):
        close = first + datetime.timedelta(days=spacing_days * index)
        daily_profit.append([close.date().isoformat(), profit])
        trades.append(
            {
                "open_date": (close - datetime.timedelta(days=2)).isoformat(),
                "close_date": close.isoformat(),
                "profit_abs": profit,
                # Deliberately unrelated to wallet return: validation must ignore it.
                "profit_ratio": 0.25 if profit > 0 else -0.20,
                "stake_amount": 50 + index * 3,
            }
        )
    return {
        "starting_balance": start,
        "final_balance": start + sum(profits),
        "stake_currency": "USDT",
        "backtest_start": first.isoformat(),
        "daily_profit": daily_profit,
        "trades": trades,
        "max_relative_drawdown": 0.0,
    }


def test_validation_passes_on_balanced_portfolio_strategy():
    strategy = _strategy([100.0] * 120)
    result = validation.run_all(strategy, config={"mc_paths": 200})
    assert result["schema_version"] == validation.VALIDATION_SCHEMA_VERSION
    assert result["status"] == "complete"
    assert result["overall_pass"] is True
    assert result["time_slicing"]["pass"] is True
    assert result["monte_carlo"]["pass"] is True
    assert result["rolling_underwater"]["pass"] is True
    validation.validate_result_contract(result)


def test_variable_stakes_and_concurrent_trades_use_absolute_portfolio_pnl():
    strategy = _strategy([10.0, 20.0, -15.0], start=1_000.0, spacing_days=0)
    # Multiple trades can close on the same day; daily portfolio P&L is authoritative.
    strategy["daily_profit"] = [["2024-01-01", 15.0]]
    strategy["final_balance"] = 1_015.0
    result = validation.run_all(
        strategy,
        config={"mc_paths": 20, "slice_min_trades": 1, "rolling_min_trades": 1},
    )
    assert result["inputs"]["starting_balance"] == 1_000.0
    assert result["inputs"]["observation_count"] == 1
    # The old 25%, 25%, -20% trade compounding is not part of the output contract.
    assert "equity_paths" not in result["monte_carlo"]


def test_time_slicing_fails_on_portfolio_profit_concentration():
    profits = [20.0] * 120
    profits[50:62] = [1_500.0] * 12
    result = validation.time_slicing(_strategy(profits), config=None)
    assert result["pass"] is False
    assert "profit_concentration" in result["flags"]


def test_monte_carlo_flags_large_losing_daily_streaks():
    strategy = _strategy([-100.0] * 15 + [100.0] * 60, spacing_days=1)
    result = validation.monte_carlo_bootstrap(
        strategy, config={"mc_paths": 200, "mc_ls_tol": 3}, seed=42
    )
    assert result["pass"] is False
    assert any(
        flag in result["flags"]
        for flag in ("losing_streak_exceeded", "dd_mc_95_exceeded")
    )


def test_rolling_underwater_detects_long_underwater_periods():
    strategy = _strategy([-50.0] * 48 + [100.0] * 60, spacing_days=15)
    result = validation.rolling_underwater(strategy)
    assert result["pass"] is False
    assert "underwater_duration_exceeded" in result["flags"] or \
        "max_consecutive_negative_exceeded" in result["flags"]


def test_missing_or_non_positive_wallet_is_unavailable_not_a_false_failure():
    missing = validation.run_all({"trades": []}, config={"mc_paths": 10})
    assert missing["status"] == "unavailable"
    assert missing["overall_pass"] is None
    assert missing["time_slicing"]["pass"] is None
    assert missing["monte_carlo"]["pass"] is None
    assert missing["rolling_underwater"]["pass"] is None

    bankrupt = _strategy([-1_000.0, 10.0], start=1_000.0, spacing_days=1)
    unavailable = validation.run_all(bankrupt, config={"mc_paths": 10})
    assert unavailable["status"] == "unavailable"
    assert "zero or below" in " ".join(unavailable["warnings"])


def test_default_monte_carlo_payload_is_compact_and_raw_data_is_opt_in():
    strategy = _strategy([50.0, -20.0] * 30, spacing_days=1)
    compact = validation.monte_carlo_bootstrap(
        strategy, config={"mc_paths": 100}, seed=7
    )
    assert "equity_percentiles" in compact
    assert len(compact["equity_percentiles"]["steps"]) <= 200
    assert "dd_samples" not in compact
    assert "ls_samples" not in compact
    assert "equity_paths" not in compact
    assert all(float(center).is_integer() for center in compact["ls_histogram"]["centers"])
    assert sum(compact["ls_histogram"]["counts"]) == 100

    raw = validation.monte_carlo_bootstrap(
        strategy,
        config={"mc_paths": 20, "include_raw_distributions": True},
        seed=7,
    )
    assert len(raw["dd_samples"]) == 20
    assert len(raw["ls_samples"]) == 20


def test_contract_rejects_legacy_or_mismatched_schema():
    with pytest.raises(validation.ValidationContractError):
        validation.validate_result_contract(
            {
                "schema_version": "legacy",
                "status": "complete",
                "time_slicing": {},
                "monte_carlo": {},
                "rolling_underwater": {},
            }
        )


def test_contract_rejects_inconsistent_nullable_verdict():
    result = validation.run_all({"trades": []})
    result["overall_pass"] = False
    with pytest.raises(validation.ValidationContractError):
        validation.validate_result_contract(result)


def test_daily_robustness_positive_control_and_recovery():
    """Mixed wins and losses can pass all gates at default settings."""
    good = _strategy([20., 10., -4., 7., 0.] * 220, spacing_days=1)
    result = validation.run_all(good)
    assert result['overall_pass'] is True
    assert result['monte_carlo']['n_paths'] == 1000
    rolling = result['rolling_underwater']
    assert rolling['uw_count'] == 220
    assert rolling['uw_time_fraction'] == pytest.approx(220/1099)
    assert rolling['uw_max_duration_months'] == pytest.approx(1/30)


def test_underwater_elapsed_time_recovery_and_open_episode():
    """A recovery to exactly the old peak ends an episode, including sparse data."""
    data = _strategy([10., -2., 0., 2., -1., 0.], spacing_days=30)
    result = validation.rolling_underwater(data, {'rolling_min_trades': 1})
    assert result['uw_count'] == 2
    assert result['uw_time_fraction'] == pytest.approx(90/150)
    assert result['uw_max_duration_months'] == 2
