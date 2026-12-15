"""Regression coverage for foreground AI cancellation and hard limits."""

import sys
import threading
import time
import types

import pytest

import ai_providers
from ai_requests import (
    AIRequestCancelled, AIRequestControl, AIRequestRegistry, AIRequestTimedOut,
)


def control(request_id="request_cancellation_test_0001", timeout=30):
    return AIRequestControl(request_id, 1, "analysis", timeout)


def test_cancel_before_provider_dispatch_makes_no_call(monkeypatch):
    request = control()
    request.cancel()
    called = False

    def forbidden_provider(_config):
        nonlocal called
        called = True
        raise AssertionError("provider must not be created")

    monkeypatch.setattr(ai_providers, "get_provider", forbidden_provider)
    with pytest.raises(AIRequestCancelled):
        ai_providers.invoke_narrative("system", "user", control=request)
    assert called is False


def test_cancel_during_openrouter_stream_closes_connection(monkeypatch):
    stream_started = threading.Event()
    stream_closed = threading.Event()

    class Stream:
        def __iter__(self):
            stream_started.set()
            yield types.SimpleNamespace(
                id="response-1", model="model/one", usage=None,
                choices=[types.SimpleNamespace(
                    delta=types.SimpleNamespace(content="partial ")
                )],
                model_dump=lambda: {},
            )
            stream_closed.wait(2)

        def close(self):
            stream_closed.set()

    class Client:
        def __init__(self, **_kwargs):
            self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(
                create=lambda **_kwargs: Stream()
            ))

        def close(self):
            stream_closed.set()

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {
        "provider": "openrouter", "model": "model/one", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1", "fallback_models": [],
        "capabilities_known": True, "supported_parameters": ["max_tokens"],
    }
    request = control()
    outcome = {}

    def run():
        try:
            ai_providers.OpenAICompatibleAdapter(config).invoke_text(
                "system", "user", control=request
            )
        except Exception as exc:  # captured for assertion in the parent thread
            outcome["error"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    assert stream_started.wait(1)
    assert request.cancel() is True
    worker.join(2)
    assert not worker.is_alive()
    assert stream_closed.is_set()
    assert isinstance(outcome.get("error"), AIRequestCancelled)


def test_cancel_between_models_prevents_fallback(test_db, monkeypatch):
    request = control()
    attempted = []

    class Adapter:
        def __init__(self, model):
            self.model = model

        def invoke_text(self, *_args, control=None, **_kwargs):
            attempted.append(self.model)
            control.cancel()
            raise RuntimeError("first route failed while cancellation arrived")

    monkeypatch.setattr(
        ai_providers, "get_provider", lambda route: Adapter(route["model"])
    )
    monkeypatch.setattr(ai_providers, "fetch_openrouter_model_info", lambda **_kwargs: None)
    config = {
        "provider": "openrouter", "model": "model/first", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1",
        "fallback_models": ["model/second"],
    }
    with pytest.raises(AIRequestCancelled):
        ai_providers.invoke_narrative("system", "user", config, control=request)
    assert attempted == ["model/first"]


def test_registry_allows_only_one_active_request_per_result():
    registry = AIRequestRegistry()
    first = registry.register("request_registry_first_0001", 7, "analysis", 30)
    with pytest.raises(RuntimeError, match="already active"):
        registry.register("request_registry_second_0002", 7, "analysis", 30)
    registry.finish(first, "completed")
    second = registry.register("request_registry_second_0002", 7, "analysis", 30)
    assert second.request_id.endswith("0002")


def test_end_to_end_timeout_is_hard_stop():
    request = control(timeout=1)
    request.started_monotonic = time.monotonic() - 2
    with pytest.raises(AIRequestTimedOut, match="timed out after 1 seconds"):
        request.raise_if_stopped()


def test_known_endpoint_without_token_ceiling_is_rejected(monkeypatch):
    class Client:
        def __init__(self, **_kwargs):
            self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(
                create=lambda **_kwargs: pytest.fail("unbounded provider call was made")
            ))

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))
    config = {
        "provider": "openrouter", "model": "model/unbounded", "api_key": "secret",
        "base_url": "https://openrouter.ai/api/v1", "fallback_models": [],
        "capabilities_known": True, "supported_parameters": [],
    }
    with pytest.raises(ai_providers.AIProviderError, match="AI_MAX_OUTPUT_TOKENS"):
        ai_providers.OpenAICompatibleAdapter(config).invoke_text("system", "user")


def test_analysis_endpoint_never_calls_provider_via_get(client, test_db):
    response = client.get("/api/analysis/backtest/1")
    assert response.status_code == 405


def test_analysis_endpoint_requires_unique_request_identity(client, test_db):
    response = client.post("/api/analysis/backtest/1", json={
        "force_refresh": True,
        "acknowledge_external_processing": True,
    })
    assert response.status_code == 400
    assert "request_id" in response.get_json()["error"]


def test_report_exposes_explicit_cost_controls_and_cancel_button(client, test_db):
    response = client.get("/report/1")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="aiCostControlSummary"' in html
    assert 'id="defaultAIAcknowledgement"' in html
    assert 'id="cancelAIAnalysisButton"' in html
    assert "Cancel AI Analysis" in html
