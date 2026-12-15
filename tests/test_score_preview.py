"""Experimental scorecards must not change the stored ranking."""

import json
import math
from datetime import date, timedelta

import numpy as np
import pytest

from scoring_preview import _paths, metric, overall, scorecard, section


def example(n=50):
    start = date(2024, 1, 1)
    trades = [
        dict(close_date=str(start + timedelta(days=index * 5)), profit_abs=pnl,
             profit_ratio=pnl / 100, initial_stop_loss_ratio=-.1, amount=1, open_rate=100)
        for index in range(n) for pnl in [3 if index % 2 == 0 else -2]
    ]
    return dict(trades=trades, total_trades=n, timeframe="1h", starting_balance=1000,
                final_balance=1000 + sum(t["profit_abs"] for t in trades),
                backtest_start="2024-01-01", backtest_end="2025-01-01",
                cagr=.025, sharpe=.5, sortino=.8)


def test_weighted_geometric_mean_and_zero():
    scores = dict(performance=70, robustness=44, risk=67, confidence=87)
    assert overall(scores) == pytest.approx(71**.3 * 45**.3 * 68**.25 * 88**.15 - 1)
    assert 0 < overall(dict(scores, risk=0)) < overall(scores)
    assert overall(dict(scores, risk=None)) is None
    assert metric("inverse", 5, "%", 100, 20, 0, "")["score"] == 75
    assert metric("clip", -1, "%", 100, 20, 0, "")["score"] == 100
    with pytest.raises(ValueError):
        section([metric("invalid", 5, "%", 99, 20, 0, "")])


def test_bootstrap_full_block_includes_initial_peak():
    endings, drawdowns = _paths(np.array([-.5, 1.] * 5))
    assert len(endings) == 1000
    assert set(endings) == {1}
    assert set(drawdowns) == {.5}


def test_calendar_risk_and_contributions():
    raw = example()
    before = json.dumps(raw)
    result = scorecard(raw)
    assert result == scorecard(raw)
    assert before == json.dumps(raw)
    assert result["days"] == 366 and result["active_days"] == 50
    assert result["status"] == "Experimental"
    for part in result["sections"].values():
        assert sum(r["weight"] for r in part["rows"]) == 100
        assert part["score"] == pytest.approx(sum(r["contribution"] or 0 for r in part["rows"]))
    values = {row["label"]: row["value"] for part in result["sections"].values() for row in part["rows"]}
    assert values["Profit factor"] == 1.5
    assert values["Expectancy"] == pytest.approx(.05)
    assert values["Maximum drawdown"] == pytest.approx(200 / 1003)
    assert values["Longest underwater period"] == 121
    assert values["Cost headroom"] == 50
    assert values["Excess return vs BTC"] is None
    assert math.isfinite(result["overall"])


@pytest.mark.parametrize("change", [
    {"trades": []}, {"final_balance": 0}, {"total_trades": 51},
    {"backtest_end": "invalid"}, {"daily_profit": [["2024-01-01", 1000]]},
    {"lookahead_bias": True},
])
def test_unusable_inputs_never_receive_an_overall_score(change):
    assert scorecard(dict(example(), **change))["overall"] is None


def test_small_sample_and_missing_stops():
    small = scorecard(example(3))
    assert small["status"] == "Limited evidence"
    assert "3/30 trades" in small["sample_gaps"]
    assert "3/10 close days" in small["sample_gaps"]
    assert small["sections"]["risk"]["score"] is not None
    assert small["overall"] > 0
    raw = example()
    raw["trades"][0].pop("initial_stop_loss_ratio")
    partial = scorecard(raw)
    assert partial["sections"]["performance"]["score"] < scorecard(example())["sections"]["performance"]["score"]
    assert partial["sections"]["risk"]["score"] is not None
    assert partial["overall"] > 0


def test_preview_is_read_only_scoped_and_invalidated(client, test_db, monkeypatch, tmp_path):
    import CONFIG
    import database

    folder = tmp_path / "archives"
    folder.mkdir()
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(folder))
    path = folder / "result.json"
    url = "/api/result/1/score-preview"
    assert client.get("/api/result/9999999/score-preview").status_code == 404
    assert client.get(url).status_code == 404
    with database.get_db_connection() as conn:
        conn.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(path),))
    original = client.get("/api/league").json
    path.write_text(json.dumps({"strategy": {"Other": {}, "TestStrategy": example()}}))
    data = client.get(url).json
    assert data["overall"] == scorecard(example())["overall"]
    summary = client.get(url + "?view=summary").json
    assert summary["overall"] == data["overall"]
    assert summary["sections"]["risk"] == {"score": data["sections"]["risk"]["score"]}
    assert client.get("/api/league").json == original
    path.write_text(json.dumps({"strategy": {"TestStrategy": dict(example(), timeframe="4h")}}))
    assert client.get(url).status_code == 422
    path.write_text("invalid")
    assert client.get(url).status_code == 422
    path.unlink()
    path.symlink_to(tmp_path / "private")
    (tmp_path / "private").write_text("private marker")
    response = client.get(url)
    assert response.status_code == 404 and b"private marker" not in response.data


def test_inactive_tail_does_not_inflate_evidence():
    """A long requested timerange can conceal a short period of actual trading."""
    raw = example()
    for index, trade in enumerate(raw["trades"]):
        trade["close_date"] = str(date(2024, 1, 1) + timedelta(days=index))
    result = scorecard(raw)
    assert result["days"] == 366
    assert result["close_span"] == 50
    assert result["last_close"] == "2024-02-19"
    assert result["overall"] > 0
    assert result["status"] == "Limited evidence"
    assert result["sections"]["confidence"]["rows"][1]["value"] == 50


def test_daily_changes_must_reconcile():
    """Duplicate UTC days and omitted nonzero changes must never be scored."""
    raw = example()
    for rows in ([["2024-01-01", 3]], [["2024-01-01", 3]] * 2, [[]]):
        result = scorecard(dict(raw, daily_profit=rows))
        assert not result["sections"] and result["overall"] is None


def test_published_score_reference_matches_all_weighted_rows_and_example():
    """Detect stale scoring tables and worked values in the public report guide."""
    from pathlib import Path

    from scoring_preview import VERSION, WEIGHTS

    docs = Path(__file__).resolve().parents[1] / "docs"
    guide = (docs / "14_RESEARCH_EVIDENCE_AND_RANKINGS.md").read_text(encoding="utf-8")
    assert VERSION in guide
    card = scorecard(example())
    scores = []
    for key, weight in WEIGHTS.items():
        assert f"| {key.title()} | {weight}% |" in guide
        part = card["sections"][key]
        scores.append(part["score"])
        for row in part["rows"]:
            if row["weight"]:
                prefix = "| {label} | {unit} | {low} | {high} | {weight} |".format(**row)
                assert prefix in guide, prefix
            else:
                assert row["label"] in guide
    scores.append(card["overall"])
    assert "| " + " | ".join(f"{score:.2f}" for score in scores) + " |" in guide


def test_published_v2_endpoints_match_shipped_anchors():
    """Check the direction and precision of every stored score scale."""
    from pathlib import Path

    from scoring_v2 import continuous_anchors, load_config

    guide = (Path(__file__).resolve().parents[1] / "docs" / "08_SCORING_V2.md").read_text(
        encoding="utf-8"
    )
    for key, anchor in continuous_anchors(load_config()).items():
        zero, full = anchor["L"], anchor["U"]
        if anchor.get("inverse"):
            zero, full = full, zero
        assert f"| {key} | {zero} | {full} |" in guide


def sparse_example(n=12, span=540):
    """Distribute closes over a known span independent of the candle interval."""
    data = example(n)
    start = date(2022, 1, 1)
    data.update(backtest_start=str(start), backtest_end="2025-01-01", timeframe="1d")
    for i, t in enumerate(data["trades"]):
        t["close_date"] = str(start + timedelta(days=i * (span - 1) // (n - 1)))
    return data


@pytest.mark.parametrize("n,span,allowed", [
    (9, 540, False), (10, 364, False), (10, 365, True), (29, 600, True),
    (30, 900, True),
])
def test_sparse_estimate_limits(n, span, allowed):
    """Keep the age, activity and period gates independent of profit and timeframe."""
    raw = sparse_example(n, span)
    result = scorecard(raw)
    assert result["overall"] > 0
    assert result["indicative"] is allowed
    assert result == scorecard(dict(raw, timeframe="5m"))
    if allowed:
        assert result["status"] == "Indicative"
        assert result["period_minimum"] == 3
        assert result["eligible_half_years"] >= 2


def test_sparse_periods_keep_original_confidence_and_validation():
    """Require two periods and never count thin half-years toward confidence."""
    from validation import rolling_underwater, time_slicing

    raw = sparse_example(12, 672)
    result = scorecard(raw)
    assert result["eligible_half_years"] == 4
    rows = {r["label"]: r for r in result["sections"]["confidence"]["rows"]}
    assert rows["Qualifying half-years"]["value"] == 0
    assert time_slicing(raw)["status"] != "complete"
    assert rolling_underwater(raw)["status"] != "complete"
    raw["trades"][0].pop("initial_stop_loss_ratio")
    assert scorecard(raw)["overall"] > 0
    raw = sparse_example(10, 365)
    raw["trades"][1]["close_date"] = raw["trades"][0]["close_date"]
    assert scorecard(raw)["overall"] > 0
    raw = sparse_example(10, 365)
    for i, t in enumerate(raw["trades"][:-1]):
        t["close_date"] = str(date(2022, 1, i + 1))
    assert scorecard(raw)["overall"] > 0


def test_sparse_preview_api_and_warnings(client, test_db, monkeypatch, tmp_path):
    """Expose the same visible evidence label in report and ranking payloads."""
    import CONFIG
    import database

    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(tmp_path))
    path = tmp_path / "sparse.json"
    path.write_text(json.dumps({"strategy": {"TestStrategy": dict(sparse_example(), timeframe="1h")}}))
    with database.get_db_connection() as conn:
        conn.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(path),))
    for suffix in ("", "?view=summary"):
        result = client.get("/api/result/1/score-preview" + suffix).get_json()
        assert result["status"] == "Indicative"
        assert result["period_minimum"] == 3
        assert result["overall"] is not None
    for route in ("/league", "/report/1"):
        page = client.get(route)
        assert page.status_code == 200
        assert b"approve live trading" in page.data


def test_standard_periods_keep_priority_and_indicative_losses_are_real():
    """Never select a period rule using profitability or inflate the strict score."""
    standard = scorecard(sparse_example(60, 900))
    assert standard["status"] == "Experimental"
    assert not standard["indicative"] and standard["period_minimum"] == 10
    raw = sparse_example(12, 672)
    for t in raw["trades"]:
        t.update(profit_abs=-t["profit_abs"], profit_ratio=-t["profit_ratio"])
    raw.update(final_balance=994, cagr=-0.006)
    loss = scorecard(raw)
    assert loss["status"] == "Indicative"
    assert loss["sections"]["robustness"]["rows"][0]["value"] == 50
    assert loss["sections"]["robustness"]["rows"][4]["score"] == 0


def test_wallet_risk_without_losing_trades(client, test_db, monkeypatch, tmp_path):
    """Keep weights fixed across API, MCP evidence and export text."""
    import CONFIG
    import database
    from scoring_preview import preview_lines

    raw = example()
    for trade in raw["trades"]:
        trade.update(profit_abs=1, profit_ratio=.01)
    raw.update(final_balance=1050, sortino=-100)
    flat = scorecard(raw)
    assert flat["sections"]["risk"]["score"] is None
    assert flat["no_losing_trades"]
    assert flat["performance_coverage_pct"] == 65
    raw["wallet_stats"] = dict(start_balance=1000, low_balance=800, high_balance=1050,
                               end_balance=1050, max_relative_drawdown=.2)
    card = scorecard(raw)
    assert card["sections"]["risk"]["score"] == pytest.approx(90)
    assert card["sections"]["performance"]["score"] > 0 and card["overall"] > 0
    assert card["wallet_drawdown_pct"] == 20
    assert card["realized_daily_drawdown_pct"] == 0
    assert "No losing trades observed" in " ".join(preview_lines(raw))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(tmp_path))
    path = tmp_path / "wallet.json"
    path.write_text(json.dumps({"strategy": {"TestStrategy": raw}}))
    with database.get_db_connection() as conn:
        conn.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(path),))
    report = client.get("/api/result/1/score-preview?view=summary").get_json()
    detail = client.get("/api/result/1?mcp_detail=1").get_json()["score_preview"]
    for key in ("sections", "warnings", "wallet_drawdown_pct", "risk_basis", "performance_coverage_pct"):
        assert report[key] == detail[key]
    assert detail["sections"]["risk"]["score"] == 90


@pytest.mark.parametrize("bad", [True, -1, 2, float("nan"), None, .8])
def test_bad_wallet_summary_is_flagged(bad):
    """Reject impossible drawdowns and keep older realized metrics available."""
    raw = example()
    stats = dict(start_balance=1000, low_balance=950, high_balance=1050,
                 end_balance=1025, max_relative_drawdown=bad)
    result = scorecard(dict(raw, wallet_stats=stats))
    assert result["risk_basis"] == "daily_only"
    assert result["overall"] == scorecard(raw)["overall"]
    assert "Inconsistent" in result["warnings"][0]


def test_daily_drawdown_cannot_be_erased_by_wallet_sampling():
    """Sampled gains alone cannot hide a larger realized drawdown."""
    raw = example()
    stats = dict(start_balance=1000, low_balance=1000, high_balance=1025,
                 end_balance=1025, max_relative_drawdown=0)
    result = scorecard(dict(raw, wallet_stats=stats))
    assert result["risk_basis"] == "daily_and_wallet"
    assert result["overall"] == scorecard(raw)["overall"]
    assert not result["warnings"]


def test_league_uses_overall_across_archives_and_preserves_history(client, test_db, monkeypatch, tmp_path):
    """A later high stored score cannot displace a better Overall on another timeframe."""
    import database
    import CONFIG
    from scoring_service import calculate_score

    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(tmp_path))
    ids = []
    for timeframe, quality in (("1d", 0), ("5m", 1)):
        raw = dict(example(), timeframe=timeframe)
        if timeframe == "5m":
            raw.update(cagr=-.2, sharpe=-1, sortino=-1)
        path = tmp_path / (timeframe + ".json")
        path.write_text(json.dumps({"strategy": {"LeagueExample": raw}}))
        data = dict(raw, strategy_name="LeagueExample", json_file_path=str(path),
                    profit_factor=1.5, max_drawdown_account=.8 if not quality else .02,
                    winrate=quality, sqn=quality * 10, calmar=quality * 100)
        rid = database.insert_backtest_result(data)
        ids.append(rid)
        database.update_backtest_score(rid, calculate_score(data, version="v2.0"))
    previous = database.get_backtest_score_history(ids[0])
    database.calculate_and_update_scores()
    assert database.get_backtest_score_history(ids[0])[1:] == previous
    assert database.get_backtest(ids[0])["performance_score"] < database.get_backtest(ids[1])["performance_score"]
    rows = client.get("/api/league").json
    winner = next(r for r in rows if r["strategy_name"] == "LeagueExample")
    assert winner["id"] == ids[0] and winner["ranking_method"] == "overall"
    assert winner["ranking_score"] == scorecard(example())["overall"]
    for direction, order in (("desc", ids), ("asc", ids[::-1])):
        all_runs = client.get(f"/api/results?sort=overall&direction={direction}").json["results"]
        assert [r["id"] for r in all_runs[:2]] == order
        assert all_runs[2:] and all(r["overall_score"] is None for r in all_runs[2:])
        for page, expected in enumerate(order, 1):
            response = client.get(f"/api/results?q=LeagueExample&sort=overall&direction={direction}&per_page=1&page={page}")
            row = response.json["results"][0]
            assert row["id"] == expected
            if expected == winner["id"]:
                assert row["overall_score"] == winner["ranking_score"]
                assert row["overall_status"] == winner["overall_status"]
    assert client.get("/api/league?mcp_page=1").json["items"][0]["id"] == ids[0]
    assert f'| 1 | LeagueExample | 1d | {winner["ranking_score"]:.2f} |' in client.get(
        "/api/league/export/markdown").get_data(as_text=True)


def test_partial_indicators_are_visible_without_a_veto():
    """Missing ratios earn no points while the remaining evidence still counts."""
    raw = example()
    for change in ({"sortino": -100}, {"sharpe": float("nan")}):
        partial = scorecard(dict(raw, **change))
        assert 0 < partial["overall"] < scorecard(raw)["overall"]
        assert partial["performance_coverage_pct"] == 90
    assert scorecard(dict(raw, trades=[], total_trades=0, final_balance=1000))["overall"] == 0
