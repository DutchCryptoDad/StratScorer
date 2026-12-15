"""Grounded contract, evaluation, provider routing, and admin API regressions."""

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

import ai_config
import ai_providers
import database
from ai_providers import AIBudgetExceeded, AIProviderError, ProviderResult
from evidence_contract import EvidenceValidationError, build_evidence_packet, validate_grounded_analysis


def test_openrouter_default_is_consistent_across_runtime_example_and_docs():
    default_model = "anthropic/claude-opus-5.5"
    root = Path(__file__).parents[1]
    assert f'os.getenv("OPENROUTER_MODEL", "{default_model}")' in (
        root / "ai_config.py"
    ).read_text(encoding="utf-8")
    assert f"OPENROUTER_MODEL={default_model}" in (
        root / ".env.example"
    ).read_text(encoding="utf-8")
    assert f"OPENROUTER_MODEL={default_model}" in (
        root / "docs" / "04_CONFIGURATION.md"
    ).read_text(encoding="utf-8")
    assert f"OPENROUTER_MODEL={default_model}" in (
        root / "docs" / "16_OPENROUTER_SETUP_AND_TESTING.md"
    ).read_text(encoding="utf-8")


def packet():
    return build_evidence_packet({
        "id": 1, "strategy_name": "GroundedFixture", "timeframe": "1h",
        "total_trades": 100, "profit_total_pct": 12.5, "sharpe": 1.2,
        "max_drawdown_account": 0.08, "performance_score": 55.0,
    }, {})


def candidate():
    return {"overall_verdict": {"text": "This backtest has 100 trades but cannot prove future performance.",
                                 "citations": ["result.total_trades"]}}


def useful_provider_candidate():
    statement = {
        "text": "This is advisory backtest evidence and cannot establish future performance.",
        "citations": ["limitations"],
    }
    return {
        "overall_verdict": dict(statement),
        "tradability_assessment": dict(statement),
        "trading_activity_assessment": dict(statement),
        "optimal_market_conditions": dict(statement),
        "strategy_classification": {
            "primary_family": "unclassified", "subfamily": None,
            "secondary_attributes": [], "confidence_label": "low",
            "rationale": "The available evidence does not support a narrower family.",
            "citations": ["result.strategy_name"],
        },
        "strengths": [
            {"aspect": "The result is explicitly treated as backtest evidence.",
             "citations": ["evidence_stage"]},
            {"aspect": "The limitations remain visible in the interpretation.",
             "citations": ["limitations"]},
        ],
    }


def test_comma_separated_model_choices_are_trimmed(monkeypatch):
    monkeypatch.setenv(
        "OPENROUTER_MODEL_CHOICES",
        "openai/gpt-5.6-luna, openai/gpt-5-mini,,openai/gpt-oss-120b",
    )
    assert ai_config._list("OPENROUTER_MODEL_CHOICES") == [
        "openai/gpt-5.6-luna",
        "openai/gpt-5-mini",
        "openai/gpt-oss-120b",
    ]


def test_grounded_validator_accepts_exact_citations_and_rejects_fabrication():
    evidence = packet()
    validate_grounded_analysis(candidate(), evidence)
    bad_citation = candidate()
    bad_citation["overall_verdict"]["citations"] = ["benchmark.imaginary"]
    with pytest.raises(EvidenceValidationError, match="Unknown evidence"):
        validate_grounded_analysis(bad_citation, evidence)
    altered = candidate()
    altered["overall_verdict"]["text"] = "This backtest has 101 trades."
    with pytest.raises(EvidenceValidationError, match="Untraceable numeric"):
        validate_grounded_analysis(altered, evidence)
    with pytest.raises(EvidenceValidationError, match="model-authored score"):
        validate_grounded_analysis({**candidate(), "performance_score": 99}, evidence)


def test_partial_provider_output_is_safely_normalized_without_preserving_unsafe_text():
    from analysis_service import BacktestAnalyzer, normalize_grounded_analysis

    evidence = packet()
    normalized = normalize_grounded_analysis({
        "strategy_classification": {
            "primary_family": "momentum", "rationale": "Momentum rules are present.",
            "confidence_label": "medium", "citations": ["result.strategy_name"],
        },
        "blog_post": "Unsupported narrative with 999 invented units.",
    }, evidence, enforce_quality=False)
    assert normalized["strategy_classification"]["secondary_attributes"] == []
    assert "999" not in normalized["blog_post"]["text"]
    assert normalized["risk_rating"] == "unknown"
    assert normalized["analysis_warnings"]
    assert len(normalized["blog_post"]["text"].split()) >= 250
    assert len(normalized["blog_post"]["text"].split("\n\n")) >= 4
    assert any("deterministic evidence-based article" in warning
               for warning in normalized["analysis_warnings"])
    validate_grounded_analysis(normalized, evidence)
    shape_value = dict(normalized)
    shape_value.pop("analysis_warnings")
    ai_providers.OpenAICompatibleAdapter._validate_shape(
        shape_value, BacktestAnalyzer._provider_schema()
    )


def test_unavailable_strategy_source_citation_discards_only_the_classification():
    from analysis_service import normalize_grounded_analysis

    evidence = packet()
    normalized = normalize_grounded_analysis({
        "strategy_classification": {
            "primary_family": "momentum", "subfamily": None,
            "secondary_attributes": [], "confidence_label": "high",
            "rationale": "Source proves momentum behavior.",
            "citations": ["artifact.strategy_source"],
        }
    }, evidence, enforce_quality=False)
    assert normalized["strategy_classification"]["primary_family"] == "unclassified"
    assert normalized["strategy_classification"]["citations"] == ["result.strategy_name"]
    assert any("unavailable citation" in item for item in normalized["analysis_warnings"])
    validate_grounded_analysis(normalized, evidence)


def test_quality_gate_rejects_hollow_normalized_success_and_ignores_known_extra():
    from analysis_service import normalize_grounded_analysis

    evidence = packet()
    with pytest.raises(ValueError, match="too incomplete to be useful"):
        normalize_grounded_analysis({
            "text": "Only one cited statement was returned.",
            "citations": ["limitations"],
        }, evidence)

    useful = useful_provider_candidate()
    useful["robustness_insights"] = {"unexpected": True}
    normalized = normalize_grounded_analysis(useful, evidence)
    assert "robustness_insights" not in normalized
    assert any("unsupported field robustness_insights" in warning
               for warning in normalized["analysis_warnings"])


def test_quality_gate_rejects_response_when_nearly_every_section_is_discarded():
    from analysis_service import normalize_grounded_analysis

    evidence = packet()
    invalid_statement = {
        "text": "Unsupported provider claim.",
        "citations": ["artifact.strategy_source"],
    }
    response = {
        "overall_verdict": dict(invalid_statement),
        "tradability_assessment": dict(invalid_statement),
        "trading_activity_assessment": dict(invalid_statement),
        "optimal_market_conditions": dict(invalid_statement),
        "position_sizing_notes": dict(invalid_statement),
        "monitoring_requirements": dict(invalid_statement),
        "blog_post": dict(invalid_statement),
        "strategy_classification": {
            "primary_family": "momentum", "confidence_label": "high",
            "rationale": "Unsupported family claim.",
            "citations": ["artifact.strategy_source"],
        },
        "weaknesses": [{"aspect": "Unsupported weakness.",
                         "citations": ["artifact.strategy_source"]}],
        "recommendations": [{
            "category": "testing", "action": "Unsupported action.",
            "rationale": "Unsupported rationale.", "priority": "high",
            "citations": ["artifact.strategy_source"],
        }],
        "risk_factors": [dict(invalid_statement)],
    }
    with pytest.raises(ValueError, match="too incomplete to be useful"):
        normalize_grounded_analysis(response, evidence)


def test_grounded_validator_supports_cited_timerange_and_score_unit_numbers():
    evidence = build_evidence_packet({
        "strategy_name": "Example", "timeframe": "1h", "timerange": "20200101-20250101",
        "total_trades": 100, "performance_score": 50,
    }, {})
    analysis = {
        "overall_verdict": {
            "text": "From 2020 to 2025 the deterministic score was 50/100.",
            "citations": ["result.timerange", "score.performance"],
        }
    }
    validate_grounded_analysis(analysis, evidence)
    analysis["overall_verdict"]["text"] += " Risk 1%."
    with pytest.raises(EvidenceValidationError, match=r"\$\.overall_verdict\.text: 1"):
        validate_grounded_analysis(analysis, evidence)


def test_evidence_packet_marks_missing_artifacts_and_is_stable():
    first = packet()
    second = packet()
    assert first["packet_hash"] == second["packet_hash"]
    assert first["evidence_stage"] == "backtest_only"
    facts = {fact["id"]: fact for fact in first["facts"]}
    assert facts["evidence_stage"]["value"] == "backtest_only"
    assert facts["limitations"]["available"] is True
    assert facts["artifact.result"]["available"] is False
    assert facts["score.performance"]["value"] == 55


def test_offline_eval_is_credential_free_and_network_free():
    result = subprocess.run([sys.executable, "ai_evaluation.py"], text=True,
                            capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["passed"] is True
    assert report["network_calls"] == 0
    assert report["credentials_used"] is False
    assert report["cases"] >= 9


def test_paid_eval_requires_explicit_opt_in_and_budget():
    result = subprocess.run([sys.executable, "ai_evaluation.py", "--live", "--max-cost-usd", "0.25"],
                            text=True, capture_output=True, check=False, env={})
    assert result.returncode != 0
    assert "STRATSCORER_LIVE_AI_EVAL=1" in result.stderr


def test_admin_config_is_redacted_and_smoke_requires_ack(client, test_db, monkeypatch):
    monkeypatch.setattr(
        ai_providers.AIAnalysisConfig,
        "OPENROUTER_MODEL_CHOICES",
        ["openai/gpt-5.6-luna", "openai/gpt-5-mini"],
    )
    response = client.get("/api/analysis/config")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["api_key"] in {"configured", "not configured"}
    assert payload["model_choices"] == ["openai/gpt-5.6-luna", "openai/gpt-5-mini"]
    assert "Bearer " not in json.dumps(payload)
    assert "secret" not in json.dumps(payload).lower()
    denied = client.post("/api/analysis/provider-test", json={})
    assert denied.status_code == 400


def test_redo_analysis_requires_ack_and_uses_exact_request_model(
    client, test_db, monkeypatch
):
    import analysis_service

    captured = {}

    def fake_analyze(backtest, **kwargs):
        captured.update(backtest=backtest, **kwargs)
        return {"status": "replacement", "model_used": kwargs["model_config"]["model"]}

    monkeypatch.setattr(analysis_service, "analyze_backtest_with_cache", fake_analyze)
    denied = client.post("/api/analysis/backtest/1", json={
        "force_refresh": True, "model": "provider/other-model",
    })
    assert denied.status_code == 400
    invalid = client.post("/api/analysis/backtest/1", json={
        "force_refresh": True, "model": "not an openrouter slug",
        "acknowledge_external_processing": True,
    })
    assert invalid.status_code == 400
    response = client.post("/api/analysis/backtest/1", json={
        "force_refresh": True, "model": "provider/other-model:free",
        "acknowledge_external_processing": True,
        "request_id": "request_redo_exact_model_0001",
    })
    assert response.status_code == 200
    assert response.get_json()["model_used"] == "provider/other-model:free"
    assert captured["force_refresh"] is True
    assert captured["model_config"]["model"] == "provider/other-model:free"
    assert captured["model_config"]["fallback_models"] == []


def test_request_preview_reports_selected_redo_model(client, test_db):
    response = client.get(
        "/api/analysis/backtest/1/request-preview?model=provider/other-model:free"
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["requested_model"] == "provider/other-model:free"
    assert payload["fallback_models"] == []
    assert payload["limits"]["max_output_tokens"] == ai_providers.AIAnalysisConfig.MAX_TOKENS
    assert payload["limits"]["timeout_seconds"] == ai_providers.AIAnalysisConfig.REQUEST_TIMEOUT


def test_admin_smoke_records_resolved_routing_without_exposing_key(client, test_db, monkeypatch):
    result = ProviderResult("CONNECTION OK", "model/requested", "model/resolved",
                            "openrouter", "gen-1", "Provider A", 3, 1, 0, 0, None)
    monkeypatch.setattr(ai_providers, "invoke_narrative", lambda *args, **kwargs: result)
    response = client.post("/api/analysis/provider-test",
                           json={"acknowledge_external_processing": True})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["test_scope"] == "connection"
    assert payload["resolved_model"] == "model/resolved"
    assert payload["cost_usd"] is None
    connection = database.get_db_connection()
    usage = connection.execute("SELECT unknown_cost_count FROM analysis_usage").fetchone()
    connection.close()
    assert usage[0] == 1


def test_admin_full_narrative_uses_complete_review_prompt(client, test_db, monkeypatch):
    captured = {}
    result = ProviderResult("# Review\n\n" + "Complete evidence review. " * 30,
                            "model/requested", "model/resolved", "openrouter",
                            "gen-contract", "Provider A", 10, 20, 0, 0, 0.0)

    def fake_invoke(system, user, **kwargs):
        captured.update(system=system, user=user, **kwargs)
        return result

    monkeypatch.setattr(ai_providers, "invoke_narrative", fake_invoke)
    response = client.post("/api/analysis/provider-test", json={
        "acknowledge_external_processing": True,
        "mode": "narrative",
    })
    assert response.status_code == 200
    assert response.get_json()["test_scope"] == "narrative"
    assert response.get_json()["word_count"] > 20
    assert response.get_json()["narrative_verification"]["schema_version"] == (
        "stratscorer.narrative-verification.v3-strategy-code"
    )
    assert "Write one substantial" in captured["system"]
    assert "Do not return\nJSON" in captured["system"]
    assert "Trading cadence" in captured["system"]
    assert "result.total_trades" in captured["user"]
    assert "evidence_stage" in captured["user"]


def test_smoke_maps_invalid_or_malformed_provider_results(client, test_db, monkeypatch):
    monkeypatch.setattr(ai_providers, "invoke_narrative",
                        lambda *args, **kwargs: (_ for _ in ()).throw(AIProviderError("invalid key")))
    invalid = client.post("/api/analysis/provider-test",
                          json={"acknowledge_external_processing": True})
    assert invalid.status_code == 503
    assert invalid.get_json()["error"] == "invalid key"
    malformed = ProviderResult("wrong acknowledgement", "a", "a", "openrouter", None, None, 0, 0, 0, 0, None)
    monkeypatch.setattr(ai_providers, "invoke_narrative", lambda *args, **kwargs: malformed)
    response = client.post("/api/analysis/provider-test",
                           json={"acknowledge_external_processing": True})
    assert response.status_code == 502


def test_daily_request_budget_blocks_provider_before_network(test_db, monkeypatch):
    connection = database.get_db_connection()
    connection.execute("INSERT INTO analysis_usage(date, analyses_count) VALUES(date('now'), ?)",
                       (ai_providers.AIAnalysisConfig.MAX_DAILY_ANALYSES,))
    connection.commit()
    connection.close()
    with pytest.raises(AIBudgetExceeded, match="request limit"):
        ai_providers.assert_budget_available()


def test_openrouter_adapter_sends_schema_and_ordered_fallbacks(monkeypatch):
    captured = {}
    class Usage:
        prompt_tokens = 2
        completion_tokens = 1
        prompt_tokens_details = None
        completion_tokens_details = None
    class Response:
        id = "generation-1"
        model = "resolved/model"
        usage = Usage()
        choices = [types.SimpleNamespace(message=types.SimpleNamespace(content='{"ok":true}'))]
        def model_dump(self):
            return {"usage": {}}
    class Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return Response()
    class Client:
        def __init__(self, **kwargs):
            captured["client"] = kwargs
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {"provider": "openrouter", "model": "primary/model", "api_key": "secret",
              "base_url": "https://openrouter.ai/api/v1",
              "model_choices": ["choice/one", "choice/two"],
              "capabilities_known": True,
              "supported_parameters": [
                  "max_tokens", "response_format", "structured_outputs",
                  "reasoning", "reasoning_effort",
              ],
              "fallback_models": ["fallback/one", "fallback/two"]}
    outcome = ai_providers.OpenAICompatibleAdapter(config).invoke_json(
        "system", "user", {"type": "object"})
    assert captured["extra_body"]["models"] == ["fallback/one", "fallback/two"]
    assert "choice/one" not in json.dumps(captured["extra_body"])
    assert captured["extra_body"]["provider"]["require_parameters"] is True
    assert captured["extra_body"]["plugins"] == [{"id": "response-healing"}]
    assert captured["extra_body"]["reasoning"]["effort"] == "low"
    assert "temperature" not in captured
    assert "temperature" in outcome.omitted_parameters
    assert "max_tokens" in outcome.request_parameters
    assert captured["response_format"]["type"] == "json_schema"
    assert captured["response_format"]["json_schema"]["strict"] is True
    assert captured["client"]["max_retries"] == 0
    assert outcome.resolved_model == "resolved/model"


def test_openrouter_narrative_omits_json_schema_and_response_healing(monkeypatch):
    captured = {}
    usage = types.SimpleNamespace(
        prompt_tokens=5, completion_tokens=9, prompt_tokens_details=None,
        completion_tokens_details=None,
    )
    response = types.SimpleNamespace(
        id="generation-text", model="resolved/model", usage=usage,
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="# Review\n\nUseful text."))],
        model_dump=lambda: {"usage": {"cost": 0.001}},
    )
    class Client:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(
                create=lambda **kwargs: captured.update(kwargs) or response
            ))
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {
        "provider": "openrouter", "model": "primary/model", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1", "fallback_models": [],
        "capabilities_known": True,
        "supported_parameters": ["max_completion_tokens", "response_format", "reasoning"],
    }
    outcome = ai_providers.OpenAICompatibleAdapter(config).invoke_text("system", "user")
    assert outcome.content.startswith("# Review")
    assert "response_format" not in captured
    assert "plugins" not in captured["extra_body"]
    assert captured["max_completion_tokens"] == ai_providers.AIAnalysisConfig.MAX_TOKENS
    assert outcome.cost_usd == 0.001


def test_openrouter_capabilities_choose_supported_token_field_and_prompt_json(monkeypatch):
    captured = {}
    class Usage:
        prompt_tokens = 2
        completion_tokens = 1
        prompt_tokens_details = None
        completion_tokens_details = None
    class Response:
        id = "generation-minimal"
        model = "minimal/model"
        usage = Usage()
        choices = [types.SimpleNamespace(
            finish_reason="stop", message=types.SimpleNamespace(content='{"ok":true}'))]
        def model_dump(self):
            return {"usage": {"cost": 0}}
    class Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return Response()
    class Client:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {
        "provider": "openrouter", "model": "minimal/model", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1", "fallback_models": [],
        "capabilities_known": True, "supported_parameters": ["max_completion_tokens"],
    }
    outcome = ai_providers.OpenAICompatibleAdapter(config).invoke_json(
        "system", "user", {"type": "object"}
    )
    assert captured["max_completion_tokens"] == ai_providers.AIAnalysisConfig.MAX_TOKENS
    assert "max_tokens" not in captured
    assert "temperature" not in captured
    assert "response_format" not in captured
    assert "Return only JSON matching this schema" in captured["messages"][-1]["content"]
    assert "reasoning" not in captured["extra_body"]
    assert set(outcome.omitted_parameters) == {"temperature", "response_format", "reasoning"}


def test_invoke_injects_catalog_capabilities_per_openrouter_model(test_db, monkeypatch):
    captured = {}

    class Adapter:
        def __init__(self, config):
            captured.update(config)

        def invoke_json(self, system, user, schema):
            return ProviderResult({}, "provider/model", "provider/model", "openrouter",
                                  None, None, 1, 1, 0, 0, 0.0)

    monkeypatch.setattr(ai_providers, "fetch_openrouter_model_info", lambda **kwargs: {
        "available": True,
        "supported_parameters": ["max_tokens", "response_format"],
        "negotiated_supported_parameters": ["max_completion_tokens", "response_format"],
    })
    monkeypatch.setattr(ai_providers, "get_provider", lambda config: Adapter(config))
    ai_providers.invoke_grounded_json(
        "system", "user", {"type": "object"},
        {"provider": "openrouter", "model": "provider/model", "api_key": "secret",
         "base_url": "https://openrouter.ai/api/v1", "fallback_models": []},
    )
    assert captured["capabilities_known"] is True
    assert captured["supported_parameters"] == ["max_completion_tokens", "response_format"]


def test_endpoint_capability_selection_never_combines_different_providers():
    endpoints = [
        {"status": 0, "supported_parameters": ["temperature", "max_tokens"]},
        {"status": 0, "supported_parameters": [
            "max_completion_tokens", "response_format", "structured_outputs", "reasoning",
        ]},
        {"status": -1, "supported_parameters": [
            "temperature", "max_tokens", "response_format", "reasoning",
        ]},
    ]
    selected = ai_providers._select_endpoint_parameters(endpoints, [])
    assert selected == [
        "max_completion_tokens", "reasoning", "response_format", "structured_outputs",
    ]
    assert "temperature" not in selected


def test_openrouter_retries_malformed_json_and_reports_final_diagnostic(monkeypatch):
    calls = []
    class Usage:
        prompt_tokens = 2
        completion_tokens = 1
        prompt_tokens_details = None
        completion_tokens_details = None
    class Response:
        id = "generation-bad"
        model = "resolved/model"
        usage = Usage()
        choices = [types.SimpleNamespace(
            finish_reason="stop", message=types.SimpleNamespace(content="not-json"))]
        def model_dump(self):
            return {"usage": {"cost": 0}}
    class Completions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return Response()
    class Client:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {"provider": "openrouter", "model": "free/model", "api_key": "secret",
              "base_url": "https://openrouter.ai/api/v1", "fallback_models": []}
    with pytest.raises(AIProviderError) as failure:
        ai_providers.OpenAICompatibleAdapter(config).invoke_json(
            "system", "user", {"type": "object", "properties": {},
                               "additionalProperties": False})
    assert len(calls) == ai_providers.AIAnalysisConfig.SCHEMA_RETRY_ATTEMPTS + 1
    assert "generation-bad" in str(failure.value)
    assert "finish_reason=stop" in str(failure.value)
    assert "line 1 column 1" not in str(failure.value)


def test_openrouter_retries_hollow_root_with_explicit_root_repair(monkeypatch):
    calls = []
    contents = iter(['{"text":"Only a statement","citations":["limitations"]}', '{"ok":true}'])
    class Usage:
        prompt_tokens = 2
        completion_tokens = 1
        prompt_tokens_details = None
        completion_tokens_details = None
    class Response:
        id = "generation-repair"
        model = "resolved/model"
        usage = Usage()
        finish_reason = "stop"
        def __init__(self):
            self.choices = [types.SimpleNamespace(
                finish_reason="stop", message=types.SimpleNamespace(content=next(contents)))]
        def model_dump(self):
            return {"usage": {"cost": 0}}
    class Completions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return Response()
    class Client:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {
        "provider": "openrouter", "model": "repair/model", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1", "fallback_models": [],
        "capabilities_known": True,
        "supported_parameters": ["max_tokens", "response_format", "structured_outputs"],
    }

    def reject_statement_root(value):
        if set(value) == {"text", "citations"}:
            raise ValueError("analysis root was only a cited statement")
        return value

    outcome = ai_providers.OpenAICompatibleAdapter(config).invoke_json(
        "system", "user",
        {"type": "object", "properties": {"ok": {"type": "boolean"}},
         "required": ["ok"], "additionalProperties": False},
        normalizer=reject_statement_root,
    )
    assert outcome.content == {"ok": True}
    assert len(calls) == 2
    assert "not a single text/citations statement" in calls[1]["messages"][-1]["content"]


def test_invoke_tries_ordered_fallback_after_schema_failure(test_db, monkeypatch):
    attempted = []

    class Adapter:
        def __init__(self, config):
            self.config = config

        def invoke_json(self, system, user, schema):
            attempted.append(self.config["model"])
            if self.config["model"] == "primary/model":
                raise AIProviderError("required schema fields missing")
            return ProviderResult({}, self.config["model"], self.config["model"],
                                  "openrouter", "gen-fallback", None, 1, 1, 0, 0, 0.0)

    monkeypatch.setattr(ai_providers, "get_provider", lambda config: Adapter(config))
    result = ai_providers.invoke_grounded_json("system", "user", {"type": "object"}, {
        "provider": "openrouter", "model": "primary/model", "api_key": "secret",
        "fallback_models": ["fallback/one", "fallback/two"],
    })
    assert attempted == ["primary/model", "fallback/one"]
    assert result.resolved_model == "fallback/one"


def test_invoke_tries_fallback_after_semantic_validation_failure(test_db, monkeypatch):
    attempted = []

    class Adapter:
        def __init__(self, config):
            self.config = config

        def invoke_json(self, system, user, schema):
            attempted.append(self.config["model"])
            return ProviderResult({"model": self.config["model"]}, self.config["model"],
                                  self.config["model"], "openrouter", None, None,
                                  1, 1, 0, 0, 0.0)

    def validate(content):
        if content["model"] == "primary/model":
            raise EvidenceValidationError("Unknown evidence citation: evidence_stage")

    monkeypatch.setattr(ai_providers, "get_provider", lambda config: Adapter(config))
    result = ai_providers.invoke_grounded_json(
        "system", "user", {"type": "object"},
        {"provider": "openrouter", "model": "primary/model", "api_key": "secret",
         "fallback_models": ["fallback/one"]},
        validator=validate,
    )
    assert attempted == ["primary/model", "fallback/one"]
    assert result.resolved_model == "fallback/one"


def test_invoke_tries_fallback_after_transport_failure(test_db, monkeypatch):
    attempted = []

    class Adapter:
        def __init__(self, config):
            self.config = config

        def invoke_json(self, system, user, schema):
            attempted.append(self.config["model"])
            if self.config["model"] == "primary/model":
                raise TimeoutError("provider timed out")
            return ProviderResult({}, self.config["model"], self.config["model"],
                                  "openrouter", None, None, 1, 1, 0, 0, 0.0)

    monkeypatch.setattr(ai_providers, "get_provider", lambda config: Adapter(config))
    result = ai_providers.invoke_grounded_json(
        "system", "user", {"type": "object"},
        {"provider": "openrouter", "model": "primary/model", "api_key": "secret",
         "fallback_models": ["fallback/one"]},
    )
    assert attempted == ["primary/model", "fallback/one"]
    assert result.resolved_model == "fallback/one"


def test_report_debug_panel_remains_visible_from_error_state():
    root = Path(__file__).parents[1]
    template = (root / "templates" / "report.html").read_text(encoding="utf-8")
    script = (root / "static" / "report.js").read_text(encoding="utf-8")
    assert 'onclick="toggleDebugPanel(event)"' in template
    assert template.index('id="debugPanel"') > template.index('id="aiError"')
    toggle = script[script.index("function toggleDebugPanel"):script.index("// Run AI Analysis")]
    assert "if (!btn) return" not in toggle


def test_report_model_selectors_include_choices_without_changing_fallbacks():
    script = (Path(__file__).parents[1] / "static" / "report.js").read_text(encoding="utf-8")
    assert script.count("...(config.model_choices || [])") == 2
    assert script.count("...(config.fallback_models || [])") >= 2


def test_debug_endpoint_returns_the_actual_grounded_purpose(client):
    response = client.get("/api/analysis/expert-prompt")
    assert response.status_code == 200
    prompt = response.get_json()["prompt"]
    assert "Write one substantial, standalone, blog-style strategy review" in prompt
    assert "Do not return\nJSON" in prompt
    assert "Mention evidence IDs naturally" in prompt
    assert "limits of backtest-only evidence" in prompt


def test_provider_schema_examples_match_their_strict_properties():
    from analysis_service import BacktestAnalyzer

    schema = BacktestAnalyzer._provider_schema()
    for definition in schema.get("$defs", {}).values():
        example = definition.get("example")
        if example is not None:
            assert set(example) <= set(definition.get("properties", {}))
            assert set(definition.get("required", [])) <= set(example)
