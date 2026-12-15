"""Regression tests for bounded per-result AI investigation evidence."""

import json

import pytest

import CONFIG
import database
from ai_providers import ProviderResult
from evidence_contract import build_evidence_packet
from result_investigation import (
    INVESTIGATION_SCHEMA_VERSION,
    MAX_QUERY_ROWS,
    bounded_evidence_view,
    build_result_investigation,
    infer_evidence_views,
)


def strategy_fixture():
    return {
        "starting_balance": 1_000.0,
        "stake_currency": "USDT",
        "backtest_start": "2024-01-01T00:00:00+00:00",
        "backtest_end": "2024-04-01T00:00:00+00:00",
        "trading_mode": "futures",
        "trades": [
            {"pair": "BTC/USDT", "open_date": "2024-01-02T00:00:00+00:00", "close_date": "2024-01-03T00:00:00+00:00", "profit_abs": 100, "profit_ratio": 0.10, "enter_tag": "breakout", "exit_reason": "roi", "is_short": False, "trade_duration": 60},
            {"pair": "ETH/USDT", "open_date": "2024-01-05T00:00:00+00:00", "close_date": "2024-01-06T00:00:00+00:00", "profit_abs": -200, "profit_ratio": -0.20, "enter_tag": "pullback", "exit_reason": "stop_loss", "is_short": True, "trade_duration": 120},
            {"pair": "BTC/USDT", "open_date": "2024-01-07T00:00:00+00:00", "close_date": "2024-01-08T00:00:00+00:00", "profit_abs": 50, "profit_ratio": 0.05, "enter_tag": "breakout", "exit_reason": "roi", "is_short": False, "trade_duration": 30},
            {"pair": "ETH/USDT", "open_date": "2024-02-01T00:00:00+00:00", "close_date": "2024-02-02T00:00:00+00:00", "profit_abs": -25, "profit_ratio": -0.025, "buy_tag": "pullback", "sell_reason": "force_exit", "is_short": True, "trade_duration": 240},
            {"pair": "SOL/USDT", "open_date": "2024-03-01T00:00:00+00:00", "close_date": "2024-03-02T00:00:00+00:00", "profit_abs": 75, "profit_ratio": 0.075, "exit_reason": "trailing_stop_loss", "is_short": False, "trade_duration": 45},
        ],
    }


def test_investigation_matches_sankey_fields_and_attributes_losses():
    result = build_result_investigation(strategy_fixture())
    assert result["schema_version"] == INVESTIGATION_SCHEMA_VERSION
    assert result["summary"] == {
        "trade_count": 5,
        "pair_count": 3,
        "entry_reason_count": 3,
        "exit_reason_count": 4,
        "entry_exit_flow_count": 4,
        "pair_rows_returned": 3,
        "entry_reason_rows_returned": 3,
        "exit_reason_rows_returned": 4,
        "entry_exit_flow_rows_returned": 4,
        "group_selection": "frequent, strongest-profit, and strongest-loss contributors",
        "unknown_entry_reason_count": 1,
        "unknown_exit_reason_count": 0,
        "profit_currency": "USDT",
    }
    pairs = {row["pair"]: row for row in result["pairs"]}
    assert pairs["BTC/USDT"]["total_profit_abs"] == 150.0
    assert pairs["ETH/USDT"]["gross_loss_share_pct"] == 100.0
    flows = {(row["entry_reason"], row["exit_reason"]): row for row in result["entry_exit_flows"]}
    assert flows[("breakout", "roi")]["trade_count"] == 2
    assert flows[("pullback", "stop_loss")]["total_profit_abs"] == -200.0
    assert result["outliers"]["largest_losers"][0]["entry_reason"] == "pullback"
    assert result["concentration"]["top_1_winner_share_of_gross_profit_pct"] == pytest.approx(44.444, abs=0.001)
    worst = result["drawdowns"][0]
    assert worst["drawdown_pct"] == pytest.approx(18.181818)
    assert worst["largest_loss_pairs"][0] == {"name": "ETH/USDT", "loss_abs": 200.0}
    assert worst["largest_loss_exit_reasons"][0]["name"] == "stop_loss"
    assert "trades" not in result


def test_bounded_views_reject_unknown_or_unbounded_queries():
    packet = {
        "schema_version": "fixture", "method_version": "fixture", "evidence_stage": "backtest_only",
        "strategy_name": "Fixture", "timeframe": "1h", "packet_hash": "hash", "limitations": [],
        "facts": [
            {"id": "result.strategy_name", "available": True, "value": "Fixture"},
            {"id": "investigation.pairs", "available": True, "value": list(range(30))},
            {"id": "investigation.exits", "available": True, "value": ["roi"]},
            {"id": "secret.unrelated", "available": True, "value": "no"},
        ],
    }
    view = bounded_evidence_view(packet, ["pairs"], row_limit=3)
    ids = {fact["id"] for fact in view["facts"]}
    assert ids == {"result.strategy_name", "investigation.pairs"}
    assert next(fact for fact in view["facts"] if fact["id"] == "investigation.pairs")["value"] == [0, 1, 2]
    with pytest.raises(ValueError, match="Unknown evidence view"):
        bounded_evidence_view(packet, ["sql"], row_limit=3)
    with pytest.raises(ValueError, match=f"between 1 and {MAX_QUERY_ROWS}"):
        bounded_evidence_view(packet, ["pairs"], row_limit=MAX_QUERY_ROWS + 1)
    assert "entry_exit" in infer_evidence_views("Explain the Sankey flow")
    assert "drawdowns" in infer_evidence_views("Which exits caused the drawdown?")


def test_missing_trades_and_hostile_tags_remain_bounded_untrusted_data():
    missing = build_result_investigation({})
    assert missing["available"] is False
    assert missing["pairs"] == []
    assert missing["drawdowns_available"] is False

    strategy = strategy_fixture()
    strategy["trades"][0]["enter_tag"] = "</script><script>start_backtest()</script>"
    result = build_result_investigation(strategy)
    hostile = next(row for row in result["entries"] if "start_backtest" in row["entry_reason"])
    assert len(hostile["entry_reason"]) <= 160
    assert "raw_sql" not in json.dumps(result)


def test_evidence_packet_includes_compact_investigation_facts(monkeypatch, tmp_path):
    archive = tmp_path / "results"
    archive.mkdir()
    result_file = archive / "fixture.json"
    result_file.write_text(json.dumps({"strategy": {"Fixture": strategy_fixture()}}), encoding="utf-8")
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(archive))
    monkeypatch.setattr(CONFIG, "data_dir", str(tmp_path / "data"))
    packet = build_evidence_packet({
        "id": 7, "strategy_name": "Fixture", "timeframe": "1h",
        "total_trades": 5, "json_file_path": str(result_file),
    }, {})
    facts = {fact["id"]: fact for fact in packet["facts"]}
    assert facts["investigation.summary"]["value"]["trade_count"] == 5
    assert facts["investigation.entry_exit_flows"]["available"] is True
    assert facts["investigation.drawdowns"]["value"][0]["largest_loss_pairs"][0]["name"] == "ETH/USDT"
    assert len(facts["investigation.outliers.winners"]["value"]) <= 8


def test_chat_uses_question_selected_bounded_evidence(monkeypatch):
    import ai_providers
    from analysis_service import ConversationManager

    captured = {}
    monkeypatch.setattr(database, "get_comparative_statistics", lambda **kwargs: {})
    monkeypatch.setattr("evidence_contract.build_evidence_packet", lambda *args, **kwargs: {
        "schema_version": "fixture", "method_version": "fixture", "evidence_stage": "backtest_only",
        "strategy_name": "Fixture", "timeframe": "1h", "packet_hash": "hash", "limitations": [],
        "facts": [
            {"id": "result.strategy_name", "available": True, "value": "Fixture"},
            {"id": "result.timeframe", "available": True, "value": "1h"},
            {"id": "investigation.pairs", "available": True, "value": [{"pair": "BTC/USDT"}]},
            {"id": "investigation.exits", "available": True, "value": [{"exit_reason": "roi"}]},
            {"id": "activity.cadence", "available": True, "value": {"active_window_pct": 50}},
        ],
    })

    def fake_invoke(system, user, **kwargs):
        captured["system"] = system
        captured["user"] = json.loads(user)
        return ProviderResult(
            content="BTC is present in investigation.pairs.", requested_model="fixture",
            resolved_model="fixture", provider="fixture", response_id="r1",
            upstream_provider=None, input_tokens=1, output_tokens=1, cached_tokens=0,
            reasoning_tokens=0, cost_usd=0,
        )

    monkeypatch.setattr(ai_providers, "invoke_narrative", fake_invoke)
    response = ConversationManager().chat("Which pair dominates?", {"id": 7, "timeframe": "1h"})
    assert captured["user"]["selected_evidence_views"] == ["pairs"]
    ids = {fact["id"] for fact in captured["user"]["evidence_packet"]["facts"]}
    assert "investigation.pairs" in ids
    assert "investigation.exits" not in ids
    assert response["citations"] == ["investigation.pairs"]


def test_investigation_api_is_read_only_allow_listed_and_bounded(
    client, test_db, monkeypatch, tmp_path,
):
    archive = tmp_path / "results"
    archive.mkdir()
    result_file = archive / "fixture.json"
    result_file.write_text(json.dumps({"strategy": {"TestStrategy": strategy_fixture()}}), encoding="utf-8")
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(archive))
    monkeypatch.setattr(CONFIG, "data_dir", str(tmp_path / "data"))
    conn = database.get_db_connection()
    conn.execute("UPDATE backtests SET json_file_path = ? WHERE id = 1", (str(result_file),))
    conn.commit()
    conn.close()

    response = client.get("/api/analysis/backtest/1/investigation?views=pairs,entry_exit&limit=2")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["requested_views"] == ["pairs", "entry_exit"]
    for fact in payload["facts"]:
        if isinstance(fact.get("value"), list):
            assert len(fact["value"]) <= 2
    assert not any(fact["id"].startswith("activity.") for fact in payload["facts"])
    assert client.get("/api/analysis/backtest/1/investigation?views=sql").status_code == 400
    assert client.get("/api/analysis/backtest/1/investigation?views=pairs&limit=100").status_code == 400
    too_long = client.post("/api/analysis/1/chat", json={
        "message": "x" * 2001, "session_id": "bounded-session",
    })
    assert too_long.status_code == 400
    invalid_session = client.post("/api/analysis/1/chat", json={
        "message": "Explain the pairs", "session_id": "../escape",
    })
    assert invalid_session.status_code == 400
