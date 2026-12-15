import json

import pandas as pd

import CONFIG
from analysis_service import (
    AI_CACHE_NAMESPACE,
    AI_PROMPT_VERSION,
    AI_TOOL_VERSION,
    BacktestAnalyzer,
)
from evidence_contract import EVIDENCE_SCHEMA_VERSION, build_evidence_packet
from result_investigation import bounded_evidence_view, infer_evidence_views


def _write_fixture(tmp_path):
    result_dir = tmp_path / "results"
    result_dir.mkdir()
    dates = pd.date_range("2023-01-01", periods=500, freq="D", tz="UTC")
    close = [100.0 * (1.001 ** index) for index in range(len(dates))]
    btc_path = tmp_path / "BTC_USDT-1d.feather"
    pd.DataFrame({
        "date": dates, "open": close, "high": close,
        "low": close, "close": close, "volume": 1000.0,
    }).to_feather(btc_path)
    trades = []
    for index in range(30):
        opened = dates[100 + index * 5]
        profit = 20.0 if index % 3 else -10.0
        trades.append({
            "open_date": opened.isoformat(),
            "close_date": (opened + pd.Timedelta(days=1)).isoformat(),
            "pair": "ETH/USDT" if index % 2 else "SOL/USDT",
            "amount": 1.0, "open_rate": 1000.0, "stake_amount": 1000.0,
            "profit_abs": profit, "profit_ratio": profit / 1000.0,
        })
    strategy = {
        "backtest_start": dates[90].isoformat(),
        "backtest_end": dates[400].isoformat(),
        "starting_balance": 10_000.0,
        "stake_currency": "USDT",
        "trades": trades,
    }
    result_path = result_dir / "fixture.json"
    result_path.write_text(json.dumps({"strategy": {"Fixture": strategy}}), encoding="utf-8")
    return result_dir, result_path, btc_path


def test_ai_packet_contains_compact_btc_and_stress_evidence(monkeypatch, tmp_path):
    result_dir, result_path, btc_path = _write_fixture(tmp_path)
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(result_dir))
    monkeypatch.setattr(CONFIG, "btc_benchmark_file", str(btc_path))
    monkeypatch.setattr(CONFIG, "data_dir", str(tmp_path / "missing-market-data"))

    backtest = {
        "id": 7, "strategy_name": "Fixture", "timeframe": "4h",
        "total_trades": 30, "json_file_path": str(result_path),
    }
    packet = build_evidence_packet(backtest, {})
    facts = {fact["id"]: fact for fact in packet["facts"]}

    assert facts["btc_benchmark.performance"]["available"] is True
    assert facts["btc_benchmark.performance"]["value"]["btc"]["total_return_pct"] > 0
    assert facts["regime_stress.cost_scenarios"]["available"] is True
    assert len(facts["regime_stress.cost_scenarios"]["value"]) == 5
    assert facts["regime_stress.dependency_scenarios"]["available"] is True
    assert "series" not in json.dumps(facts["btc_benchmark.performance"])
    assert len(json.dumps(packet)) < 150_000

    full_packet, system, provider_user = BacktestAnalyzer.build_grounded_messages(backtest, {})
    provider = json.loads(provider_user)["evidence_packet"]
    provider_ids = {fact["id"] for fact in provider["facts"]}
    assert full_packet["packet_hash"] == packet["packet_hash"]
    assert "btc_benchmark.performance" in provider_ids
    assert "regime_stress.cost_scenarios" in provider_ids
    assert "passive BTC" in system


def test_benchmark_questions_select_only_bounded_relevant_evidence():
    views = infer_evidence_views("Did it outperform BTC after higher fees and cost stress?")
    assert "btc_benchmark" in views
    assert "regime_stress" in views
    packet = {
        "schema_version": "fixture", "method_version": "fixture",
        "evidence_stage": "backtest_only", "strategy_name": "Fixture",
        "timeframe": "4h", "packet_hash": "hash", "limitations": [],
        "facts": [
            {"id": "result.strategy_name", "available": True, "value": "Fixture"},
            {"id": "btc_benchmark.performance", "available": True, "value": {"excess": 5}},
            {"id": "regime_stress.cost_scenarios", "available": True, "value": [{"bps": 10}]},
            {"id": "strategy.entry_rule.1", "available": True, "value": "unrelated"},
        ],
    }
    selected = bounded_evidence_view(packet, views)
    identifiers = {fact["id"] for fact in selected["facts"]}
    assert "btc_benchmark.performance" in identifiers
    assert "regime_stress.cost_scenarios" in identifiers
    assert "strategy.entry_rule.1" not in identifiers


def test_ai_versions_invalidate_pre_benchmark_cache():
    assert "btc-regime-stress" in EVIDENCE_SCHEMA_VERSION
    assert "btc-regime-stress" in AI_CACHE_NAMESPACE
    assert "btc-regime-stress" in AI_PROMPT_VERSION
    assert "btc-regime-stress" in AI_TOOL_VERSION
