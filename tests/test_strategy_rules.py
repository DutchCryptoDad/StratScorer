"""Regression tests for deterministic archived strategy rule extraction."""

import json

import CONFIG
import database
from evidence_contract import _activity_evidence, build_evidence_packet
from strategy_rules import extract_strategy_rules


SOURCE = '''
from freqtrade.strategy import IStrategy, IntParameter
import pandas_ta as pta

class RuleFixture(IStrategy):
    timeframe = "1h"
    stoploss = -0.12
    minimal_roi = {"0": 0.20, "60": 0.05}
    length = IntParameter(10, 30, default=20, space="buy")

    def populate_indicators(self, dataframe, metadata):
        dataframe["ema"] = pta.ema(close=dataframe["close"], length=self.length.value)
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe.loc[(dataframe["close"] > dataframe["ema"]) & (dataframe["volume"] > 0), "enter_long"] = 1
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        dataframe.loc[dataframe["close"] < dataframe["ema"], "exit_long"] = 1
        return dataframe
'''


def test_extract_strategy_rules_without_executing_source(tmp_path):
    strategy = tmp_path / "RuleFixture.py"
    strategy.write_text(SOURCE, encoding="utf-8")
    result = tmp_path / "result.json"
    result.write_text(json.dumps({"strategy": {"RuleFixture": {
        "timeframe": "4h", "stoploss": -0.15, "minimal_roi": {"0": 0.3},
    }}}), encoding="utf-8")

    rules = extract_strategy_rules(str(strategy), strategy_name="RuleFixture",
                                   result_path=str(result))
    settings = {item["name"]: item for item in rules["settings"]}
    assert rules["status"] == "available"
    assert settings["timeframe"]["value"] == "4h"
    assert settings["stoploss"]["source"] == "freqtrade_backtest_result"
    assert rules["parameters"][0]["default"] == 20
    assert rules["indicators"][0]["indicator"] == "pta.ema"
    assert "enter_long" == rules["entry_rules"][0]["signal"]
    assert "dataframe['ema']" in rules["exit_rules"][0]["expression"]
    narrative = " ".join(
        paragraph
        for section in rules["narrative_sections"]
        for paragraph in section["paragraphs"]
    )
    assert "4h candles" in narrative
    assert "hard stop-loss is 15% below" in narrative
    assert "calculates EMA" in narrative
    assert "close value is above the ema value" in narrative
    assert "Exit rules" in {section["heading"] for section in rules["narrative_sections"]}


def test_narrative_uses_archived_trading_mode_without_guessing(tmp_path):
    strategy = tmp_path / "RuleFixture.py"
    strategy.write_text(SOURCE, encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "trading_mode": "futures", "margin_mode": "isolated", "stake_currency": "USDT",
    }), encoding="utf-8")

    rules = extract_strategy_rules(
        str(strategy), strategy_name="RuleFixture", config_path=str(config)
    )
    narrative = " ".join(
        paragraph
        for section in rules["narrative_sections"]
        for paragraph in section["paragraphs"]
    )
    assert "futures mode in isolated margin mode" in narrative
    assert "stake currency is USDT" in narrative
    assert "spot" not in narrative


def test_rule_evidence_uses_active_archive(client, test_db, monkeypatch, tmp_path):
    strategy_dir = tmp_path / "strategies"
    result_dir = tmp_path / "results"
    strategy_dir.mkdir()
    result_dir.mkdir()
    strategy = strategy_dir / "RuleFixture.py"
    strategy.write_text(SOURCE, encoding="utf-8")
    result = result_dir / "result.json"
    result.write_text(json.dumps({"strategy": {"RuleFixture": {
        "timeframe": "1h", "stoploss": -0.12, "minimal_roi": {"0": 0.2},
    }}}), encoding="utf-8")
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(strategy_dir))
    monkeypatch.setattr(CONFIG, "trade_data_jsons_dir", str(result_dir))
    result_id = database.insert_backtest_result({
        "strategy_name": "RuleFixture", "timeframe": "1h",
        "strategy_file_path": f"/old/install/{strategy.name}",
        "json_file_path": f"/old/install/{result.name}",
    })

    connection = database.get_db_connection()
    row = dict(connection.execute("SELECT * FROM backtests WHERE id = ?", (result_id,)).fetchone())
    connection.close()
    facts = {fact["id"]: fact for fact in build_evidence_packet(row, {})["facts"]}
    assert facts["strategy.setting.stoploss"]["value"] == -0.12
    assert "dataframe['ema']" in facts["strategy.entry_rule.1"]["value"]


def test_request_preview_is_exact_and_redacted(client, test_db, monkeypatch, tmp_path):
    strategy_dir = tmp_path / "strategies"
    strategy_dir.mkdir()
    strategy = strategy_dir / "strat.py"
    strategy.write_text(SOURCE.replace("RuleFixture", "TestStrategy"), encoding="utf-8")
    monkeypatch.setattr(CONFIG, "strategy_and_config_dir", str(strategy_dir))
    response = client.get("/api/analysis/backtest/1/request-preview")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["system_message"]
    assert "evidence_packet" in payload["user_message"]
    assert "untrusted_archived_strategy_source" not in payload["user_message"]
    assert payload["user_message"]["evidence_packet"]["facts"]
    assert all(fact["available"] for fact in payload["user_message"]["evidence_packet"]["facts"])
    assert not any(
        fact["id"].startswith("artifact.")
        for fact in payload["user_message"]["evidence_packet"]["facts"]
    )
    assert "OPENROUTER_API_KEY" not in json.dumps(payload)
    assert "api_key" not in json.dumps(payload).lower()


def test_archived_callback_excerpt_and_helper_are_citable(tmp_path, monkeypatch):
    """Review the archived class and mask literals in the callback request."""
    from ai_config import AIAnalysisConfig
    from analysis_service import BacktestAnalyzer
    from narrative_verification import verify_narrative

    monkeypatch.setattr(AIAnalysisConfig, "INCLUDE_ARCHIVED_STRATEGY_EXCERPTS", True)
    strategy = tmp_path / "archived.py"
    strategy.write_text(SOURCE + '''
    def custom_stoploss(self, **kwargs):
        # comment that should never be sent
        token = "private-fixture-token"
        return self.risk_limit()

    def risk_limit(self):
        return -0.07
''', encoding="utf-8")
    backtest = {"strategy_name": "RuleFixture", "timeframe": "1h",
                "strategy_file_path": str(strategy)}
    packet, prompt, request = BacktestAnalyzer.build_grounded_messages(backtest, {})
    facts = {fact["id"]: fact["value"] for fact in json.loads(request)["evidence_packet"]["facts"]}
    callback = facts["strategy.code.custom_stoploss"]
    assert callback["start_line"] < callback["end_line"]
    assert "self.risk_limit()" in callback["python"]
    assert "return -0.07" in facts["strategy.code.risk_limit"]["python"]
    assert "private-fixture-token" not in request
    assert "comment that should never be sent" not in request
    assert "Prioritized experiments" in prompt
    result = verify_narrative("See strategy.code.custom_stoploss and strategy.code.made_up.", packet)
    assert "unknown_strategy_code_reference" in {note["code"] for note in result["warnings"]}

    backtest["strategy_name"] = "DifferentClass"
    _, _, request = BacktestAnalyzer.build_grounded_messages(backtest, {})
    assert "strategy.code.custom_stoploss" not in request
    facts = {fact["id"]: fact["value"] for fact in json.loads(request)["evidence_packet"]["facts"]}
    assert facts["strategy.code_review.status"]["status"] == "unavailable"
    assert "strategy.entry_rule.1" not in facts

    backtest["strategy_name"] = "RuleFixture"
    monkeypatch.setattr(AIAnalysisConfig, "INCLUDE_ARCHIVED_STRATEGY_EXCERPTS", False)
    _, _, request = BacktestAnalyzer.build_grounded_messages(backtest, {})
    facts = {fact["id"]: fact["value"] for fact in json.loads(request)["evidence_packet"]["facts"]}
    assert facts["strategy.code_review.status"]["status"] == "disabled"
    assert "strategy.code.custom_stoploss" not in facts
    assert "strategy.entry_rule.1" in facts


def test_activity_evidence_exposes_cadence_bursts_and_market_regimes():
    activity = {
        "summary": {
            "period_count": 4, "trade_count": 14,
            "backtest_start": "2024-01-01T00:00:00+00:00",
            "backtest_end": "2024-05-01T00:00:00+00:00",
            "classification_counts": {
                "busy_profitable": 1, "busy_unprofitable": 1,
                "quiet": 2, "normal": 0, "no_data": 0,
            },
        },
        "window": {"mode": "calendar", "days": 30},
        "thresholds": {
            "median_trades": 2, "mad": 2, "busy_min_trades": 5,
            "quiet_max_trades": 0, "minimum_windows": 8,
            "minimum_filtered_trades": 20, "statistically_eligible": False,
        },
        "market_context": {"status": "complete"},
        "periods": [
            {"start": "2024-01-01", "end": "2024-02-01", "trade_count": 7,
             "win_rate": 0.7, "total_profit_ratio": 0.2, "expectancy_ratio": 0.03,
             "classification": "busy_profitable", "market_context": {
                 "status": "available", "trend_regime": "bullish", "volatility_regime": "high"}},
            {"start": "2024-02-01", "end": "2024-03-01", "trade_count": 0,
             "win_rate": None, "total_profit_ratio": 0, "expectancy_ratio": None,
             "classification": "quiet", "market_context": {
                 "status": "available", "trend_regime": "ranging", "volatility_regime": "low"}},
            {"start": "2024-03-01", "end": "2024-04-01", "trade_count": 0,
             "win_rate": None, "total_profit_ratio": 0, "expectancy_ratio": None,
             "classification": "quiet", "market_context": {
                 "status": "available", "trend_regime": "ranging", "volatility_regime": "low"}},
            {"start": "2024-04-01", "end": "2024-05-01", "trade_count": 7,
             "win_rate": 0.3, "total_profit_ratio": -0.1, "expectancy_ratio": -0.02,
             "classification": "busy_unprofitable", "market_context": {
                 "status": "available", "trend_regime": "bearish", "volatility_regime": "high"}},
        ],
    }
    facts = {fact.id: fact for fact in _activity_evidence(activity)}
    assert facts["activity.cadence"].value["active_window_pct"] == 50.0
    assert facts["activity.cadence"].value["longest_quiet_run_days"] == 60
    assert facts["activity.cadence"].value["longest_zero_trade_run_days"] == 60
    assert facts["activity.market_regimes"].value["busy_profitable"]["trend"] == {"bullish": 1}
    assert facts["activity.period.4"].value["classification"] == "busy_unprofitable"
