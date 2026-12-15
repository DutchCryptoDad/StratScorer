"""Provider adapters, routing metadata, budgets, and safe AI diagnostics."""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
import urllib.parse
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from ai_config import AIAnalysisConfig
from ai_requests import (
    AIRequestCancelled, AIRequestControl, AIRequestTimedOut,
)

logger = logging.getLogger(__name__)
_SEMAPHORE = threading.BoundedSemaphore(AIAnalysisConfig.MAX_CONCURRENT_REQUESTS)
_CATALOG_CACHE: tuple[float, list[dict]] | None = None
_ENDPOINT_CACHE: dict[str, tuple[float, list[dict]]] = {}
_CATALOG_LOCK = threading.Lock()


class AIProviderError(RuntimeError):
    pass


class AIBudgetExceeded(AIProviderError):
    pass


@dataclass
class ProviderResult:
    content: Any
    requested_model: str
    resolved_model: str
    provider: str
    response_id: str | None
    upstream_provider: str | None
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int
    cost_usd: float | None
    request_parameters: tuple[str, ...] = ()
    omitted_parameters: tuple[str, ...] = ()


def _safe_error(exc: Exception) -> str:
    """Return actionable error text without ever echoing credentials."""
    message = str(exc)
    for secret in (
        AIAnalysisConfig.OPENROUTER_API_KEY, AIAnalysisConfig.OPENAI_API_KEY,
        AIAnalysisConfig.ANTHROPIC_API_KEY, AIAnalysisConfig.LOCAL_API_KEY,
    ):
        if secret:
            message = message.replace(secret, "[REDACTED]")
    return message[:500]


def assert_budget_available() -> None:
    """Enforce hard daily request, token, and known-cost limits before a call."""
    from database import get_db_connection

    db = get_db_connection()
    try:
        row = db.execute(
            "SELECT analyses_count, tokens_used, cost_usd FROM analysis_usage WHERE date = ?",
            (str(date.today()),),
        ).fetchone()
    finally:
        db.close()
    requests, tokens, cost = (tuple(row) if row else (0, 0, 0.0))
    if requests >= AIAnalysisConfig.MAX_DAILY_ANALYSES:
        raise AIBudgetExceeded("Daily AI request limit reached")
    if tokens >= AIAnalysisConfig.MAX_DAILY_TOKENS:
        raise AIBudgetExceeded("Daily AI token limit reached")
    if float(cost or 0) >= AIAnalysisConfig.DAILY_COST_LIMIT:
        raise AIBudgetExceeded("Daily AI cost limit reached")


class ProviderAdapter:
    def __init__(self, config: dict):
        if AIAnalysisConfig.PRIMARY_PROVIDER == "disabled":
            raise AIProviderError("AI requests disabled")
        self.config = config

    def invoke_json(
        self, system: str, user: str, schema: dict,
        normalizer: Callable[[dict], dict] | None = None,
    ) -> ProviderResult:
        raise NotImplementedError

    def invoke_text(
        self, system: str, user: str, control: AIRequestControl | None = None
    ) -> ProviderResult:
        raise NotImplementedError


class OpenAICompatibleAdapter(ProviderAdapter):
    """OpenAI SDK adapter for OpenRouter and direct OpenAI."""

    @staticmethod
    def _extract_json(raw: str) -> dict:
        """Parse plain or fenced JSON without accepting surrounding model prose."""
        text = (raw or "").strip()
        if text.startswith("```json") and text.endswith("```"):
            text = text[7:-3].strip()
        elif text.startswith("```") and text.endswith("```"):
            text = text[3:-3].strip()
        if not text:
            raise ValueError("empty response content")
        value = json.loads(text)
        if not isinstance(value, dict):
            raise ValueError("structured response root is not an object")
        return value

    @classmethod
    def _validate_shape(cls, value: Any, schema: dict, root: dict | None = None,
                        location: str = "$") -> None:
        """Validate the JSON-Schema subset emitted by StratScorer's Pydantic models."""
        root = root or schema
        if "$ref" in schema:
            target: Any = root
            for part in schema["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            cls._validate_shape(value, target, root, location)
            return
        if "anyOf" in schema:
            failures = []
            for option in schema["anyOf"]:
                try:
                    cls._validate_shape(value, option, root, location)
                    return
                except ValueError as exc:
                    failures.append(str(exc))
            raise ValueError(f"{location} does not match an allowed type")
        expected = schema.get("type")
        matches = {
            "object": isinstance(value, dict),
            "array": isinstance(value, list),
            "string": isinstance(value, str),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "boolean": isinstance(value, bool),
            "null": value is None,
        }
        if expected in matches and not matches[expected]:
            raise ValueError(f"{location} must be {expected}")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{location} has an unsupported value")
        if expected == "object":
            missing = [key for key in schema.get("required", []) if key not in value]
            if missing:
                raise ValueError(f"{location} is missing: {', '.join(missing[:5])}")
            if schema.get("additionalProperties") is False:
                extras = set(value) - set(schema.get("properties", {}))
                if extras:
                    raise ValueError(f"{location} has unexpected fields: {', '.join(sorted(extras)[:5])}")
            for key, child in schema.get("properties", {}).items():
                if key in value:
                    cls._validate_shape(value[key], child, root, f"{location}.{key}")
        if expected == "array":
            if len(value) < int(schema.get("minItems", 0)):
                raise ValueError(f"{location} has too few items")
            for index, item in enumerate(value):
                cls._validate_shape(item, schema.get("items", {}), root, f"{location}[{index}]")

    def invoke_json(
        self, system: str, user: str, schema: dict,
        normalizer: Callable[[dict], dict] | None = None,
    ) -> ProviderResult:
        from openai import OpenAI

        headers = {}
        if self.config.get("http_referer"):
            headers["HTTP-Referer"] = self.config["http_referer"]
        if self.config.get("app_title"):
            headers["X-OpenRouter-Title"] = self.config["app_title"]
        client = OpenAI(
            api_key=self.config["api_key"], base_url=self.config.get("base_url"),
            timeout=AIAnalysisConfig.REQUEST_TIMEOUT,
            # StratScorer owns schema retries and model fallbacks. Hidden SDK retries multiply
            # the configured timeout and leave the browser waiting without useful status.
            max_retries=0,
            default_headers=headers or None,
        )
        kwargs: dict[str, Any] = {
            "model": self.config["model"],
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        capability_known = bool(self.config.get("capabilities_known"))
        supported = set(self.config.get("supported_parameters") or ())
        # If the public catalog is temporarily unavailable, use the smallest useful
        # structured-output request. Optional sampling/reasoning parameters are omitted.
        if not capability_known:
            supported = {"max_tokens", "response_format", "structured_outputs"}
        request_parameters = []
        omitted_parameters = []
        if "temperature" in supported:
            kwargs["temperature"] = AIAnalysisConfig.TEMPERATURE
            request_parameters.append("temperature")
        else:
            omitted_parameters.append("temperature")
        if "max_tokens" in supported:
            kwargs["max_tokens"] = AIAnalysisConfig.MAX_TOKENS
            request_parameters.append("max_tokens")
        elif "max_completion_tokens" in supported:
            kwargs["max_completion_tokens"] = AIAnalysisConfig.MAX_TOKENS
            request_parameters.append("max_completion_tokens")
        else:
            omitted_parameters.append("token_limit")
        structured_output = bool({"response_format", "structured_outputs"} & supported)
        if structured_output:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "stratscorer_analysis",
                                "strict": "structured_outputs" in supported,
                                "schema": schema},
            }
            request_parameters.append("response_format")
        else:
            omitted_parameters.append("response_format")
            kwargs["messages"] = [*kwargs["messages"], {
                "role": "user",
                "content": "Return only JSON matching this schema: " + json.dumps(schema),
            }]
        if self.config["provider"] == "openrouter":
            extra: dict[str, Any] = {"provider": {"require_parameters": True}}
            if self.config.get("fallback_models"):
                extra["models"] = self.config["fallback_models"]
            kwargs["extra_body"] = extra
        if self.config["provider"] == "openrouter":
            kwargs["extra_body"]["plugins"] = [{"id": "response-healing"}]
            if {"reasoning", "reasoning_effort"} & supported:
                kwargs["extra_body"]["reasoning"] = {
                    "effort": AIAnalysisConfig.OPENROUTER_REASONING_EFFORT,
                    "exclude": True,
                }
                request_parameters.append("reasoning")
            else:
                omitted_parameters.append("reasoning")
        attempts = AIAnalysisConfig.SCHEMA_RETRY_ATTEMPTS + 1
        response = None
        parsed = None
        last_problem = "unknown structured-output failure"
        totals = {"input": 0, "output": 0, "cached": 0, "reasoning": 0}
        total_cost: float | None = 0.0
        for attempt in range(attempts):
            response = client.chat.completions.create(**kwargs)
            usage = response.usage
            details = getattr(usage, "prompt_tokens_details", None)
            completion_details = getattr(usage, "completion_tokens_details", None)
            totals["input"] += int(getattr(usage, "prompt_tokens", 0) or 0)
            totals["output"] += int(getattr(usage, "completion_tokens", 0) or 0)
            totals["cached"] += int(getattr(details, "cached_tokens", 0) or 0)
            totals["reasoning"] += int(getattr(completion_details, "reasoning_tokens", 0) or 0)
            dumped_attempt = response.model_dump()
            attempt_cost = (dumped_attempt.get("usage") or {}).get("cost")
            if attempt_cost is None:
                total_cost = None
            elif total_cost is not None:
                total_cost += float(attempt_cost)
            raw = response.choices[0].message.content or ""
            try:
                candidate = self._extract_json(raw)
                if normalizer is not None:
                    candidate = normalizer(candidate)
                shape_value = dict(candidate)
                shape_value.pop("analysis_warnings", None)
                self._validate_shape(shape_value, schema)
                parsed = candidate
                break
            except (ValueError, json.JSONDecodeError) as exc:
                parsed = None
                last_problem = (
                    "response content was not valid JSON"
                    if isinstance(exc, json.JSONDecodeError) else str(exc)
                )
                if attempt + 1 < attempts:
                    kwargs["messages"] = [*kwargs["messages"], {
                        "role": "user",
                        "content": (
                            "The previous answer was not valid for the required schema. Return one "
                            "complete analysis JSON object with exactly the root fields defined by "
                            "the schema—not a single text/citations statement and not "
                            "robustness_insights. Use no markdown or commentary. Cited statements, "
                            "including blog_post, must be objects with text and citations. Use at "
                            "most 3 strengths, 3 weaknesses, 4 recommendations, 4 metrics, and 4 "
                            "risk factors. blog_post must contain 300-500 words in at least four "
                            "paragraphs and must cover the cited strategy rules as well as performance."
                        ),
                    }]
        if parsed is None or response is None:
            choice = response.choices[0] if response is not None else None
            raise AIProviderError(
                "AI provider returned empty or malformed structured output after "
                f"{attempts} attempt(s): {last_problem}. "
                f"response_id={getattr(response, 'id', None)}, "
                f"finish_reason={getattr(choice, 'finish_reason', None)}. "
                "The response failed StratScorer's schema or minimum-content gate after repair; "
                "inspect the diagnostic or retry with another model."
            )
        try:
            shape_value = dict(parsed)
            shape_value.pop("analysis_warnings", None)
            self._validate_shape(shape_value, schema)
        except ValueError as exc:
            choice = response.choices[0]
            raise AIProviderError(
                "AI provider did not return the required structured analysis after "
                f"{attempts} attempt(s): {exc}. response_id={getattr(response, 'id', None)}, "
                f"finish_reason={getattr(choice, 'finish_reason', None)}. "
                "The response failed StratScorer's schema or minimum-content gate after repair; "
                "inspect the diagnostic or retry with another model."
            ) from exc
        usage = response.usage
        details = getattr(usage, "prompt_tokens_details", None)
        completion_details = getattr(usage, "completion_tokens_details", None)
        dumped = response.model_dump()
        usage_dump = dumped.get("usage") or {}
        return ProviderResult(
            content=parsed, requested_model=self.config["model"],
            resolved_model=str(response.model or self.config["model"]),
            provider=self.config["provider"], response_id=getattr(response, "id", None),
            upstream_provider=usage_dump.get("provider") or dumped.get("provider"),
            input_tokens=totals["input"], output_tokens=totals["output"],
            cached_tokens=totals["cached"], reasoning_tokens=totals["reasoning"],
            cost_usd=total_cost,
            request_parameters=tuple(request_parameters),
            omitted_parameters=tuple(omitted_parameters),
        )

    def invoke_text(
        self, system: str, user: str, control: AIRequestControl | None = None
    ) -> ProviderResult:
        """Return one non-empty text response without imposing a provider JSON schema."""
        from openai import OpenAI

        headers = {}
        if self.config.get("http_referer"):
            headers["HTTP-Referer"] = self.config["http_referer"]
        if self.config.get("app_title"):
            headers["X-OpenRouter-Title"] = self.config["app_title"]
        timeout = min(
            AIAnalysisConfig.REQUEST_TIMEOUT,
            max(1.0, control.remaining_seconds) if control else AIAnalysisConfig.REQUEST_TIMEOUT,
        )
        client = OpenAI(
            api_key=self.config["api_key"], base_url=self.config.get("base_url"),
            timeout=timeout, max_retries=0,
            default_headers=headers or None,
        )
        if control:
            control.raise_if_stopped()
            control.bind_upstream(client)
        kwargs: dict[str, Any] = {
            "model": self.config["model"],
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
        }
        known = bool(self.config.get("capabilities_known"))
        supported = set(self.config.get("supported_parameters") or ())
        if not known:
            supported = {"max_tokens"}
        requested, omitted = [], []
        if "temperature" in supported:
            kwargs["temperature"] = AIAnalysisConfig.TEMPERATURE
            requested.append("temperature")
        else:
            omitted.append("temperature")
        if "max_tokens" in supported:
            kwargs["max_tokens"] = AIAnalysisConfig.MAX_TOKENS
            requested.append("max_tokens")
        elif "max_completion_tokens" in supported:
            kwargs["max_completion_tokens"] = AIAnalysisConfig.MAX_TOKENS
            requested.append("max_completion_tokens")
        else:
            omitted.append("token_limit")
            if known:
                raise AIProviderError(
                    "Selected model endpoint cannot enforce AI_MAX_OUTPUT_TOKENS"
                )
        if self.config["provider"] == "openrouter":
            extra: dict[str, Any] = {"provider": {"require_parameters": True}}
            if {"reasoning", "reasoning_effort"} & supported:
                extra["reasoning"] = {
                    "effort": AIAnalysisConfig.OPENROUTER_REASONING_EFFORT, "exclude": True,
                }
                requested.append("reasoning")
            else:
                omitted.append("reasoning")
            kwargs["extra_body"] = extra
        if control:
            # Internally consume a provider stream so another Flask request can close the
            # active connection. The browser still receives one validated final response.
            kwargs["stream"] = True
            response = None
            content_parts: list[str] = []
            usage = None
            response_id = None
            resolved_model = self.config["model"]
            upstream_provider = None
            streamed_cost = None
            try:
                control.raise_if_stopped()
                stream = client.chat.completions.create(**kwargs)
                control.bind_upstream(stream)
                for chunk in stream:
                    control.raise_if_stopped()
                    response_id = getattr(chunk, "id", response_id)
                    resolved_model = str(getattr(chunk, "model", None) or resolved_model)
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        usage = chunk_usage
                    dumped_chunk = chunk.model_dump() if hasattr(chunk, "model_dump") else {}
                    if dumped_chunk.get("error"):
                        problem = dumped_chunk["error"]
                        raise AIProviderError(
                            str(problem.get("message") if isinstance(problem, dict) else problem)
                        )
                    upstream_provider = dumped_chunk.get("provider") or upstream_provider
                    usage_dump = dumped_chunk.get("usage") or {}
                    if usage_dump.get("cost") is not None:
                        streamed_cost = float(usage_dump["cost"])
                    choices = getattr(chunk, "choices", None) or []
                    if choices:
                        text = getattr(getattr(choices[0], "delta", None), "content", None)
                        if text:
                            content_parts.append(text)
                control.raise_if_stopped()
            except (AIRequestCancelled, AIRequestTimedOut):
                raise
            except Exception as exc:
                # A stream closed by the cancel endpoint may surface as a transport error.
                if control.cancel_event.is_set():
                    raise AIRequestCancelled("AI analysis cancelled by operator") from exc
                if control.remaining_seconds <= 0:
                    raise AIRequestTimedOut(
                        f"AI analysis timed out after {control.timeout_seconds} seconds"
                    ) from exc
                raise
            finally:
                if 'stream' in locals():
                    control.clear_upstream(stream)
                    try:
                        stream.close()
                    except Exception:
                        pass
                control.clear_upstream(client)
                client.close()
            content = "".join(content_parts).strip()
            if not content:
                raise AIProviderError("AI provider returned an empty narrative")
            details = getattr(usage, "prompt_tokens_details", None)
            completion_details = getattr(usage, "completion_tokens_details", None)
            return ProviderResult(
                content=content, requested_model=self.config["model"],
                resolved_model=resolved_model, provider=self.config["provider"],
                response_id=response_id, upstream_provider=upstream_provider,
                input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                cached_tokens=int(getattr(details, "cached_tokens", 0) or 0),
                reasoning_tokens=int(getattr(completion_details, "reasoning_tokens", 0) or 0),
                cost_usd=streamed_cost, request_parameters=tuple(requested),
                omitted_parameters=tuple(omitted),
            )

        response = client.chat.completions.create(**kwargs)
        content = (response.choices[0].message.content or "").strip()
        if not content:
            raise AIProviderError("AI provider returned an empty narrative")
        usage = response.usage
        details = getattr(usage, "prompt_tokens_details", None)
        completion_details = getattr(usage, "completion_tokens_details", None)
        dumped = response.model_dump()
        usage_dump = dumped.get("usage") or {}
        return ProviderResult(
            content=content, requested_model=self.config["model"],
            resolved_model=str(response.model or self.config["model"]),
            provider=self.config["provider"], response_id=getattr(response, "id", None),
            upstream_provider=usage_dump.get("provider") or dumped.get("provider"),
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            cached_tokens=int(getattr(details, "cached_tokens", 0) or 0),
            reasoning_tokens=int(getattr(completion_details, "reasoning_tokens", 0) or 0),
            cost_usd=usage_dump.get("cost"), request_parameters=tuple(requested),
            omitted_parameters=tuple(omitted),
        )


class AnthropicAdapter(ProviderAdapter):
    def invoke_json(
        self, system: str, user: str, schema: dict,
        normalizer: Callable[[dict], dict] | None = None,
    ) -> ProviderResult:
        from anthropic import Anthropic

        client = Anthropic(api_key=self.config["api_key"], timeout=AIAnalysisConfig.REQUEST_TIMEOUT,
                           max_retries=0)
        request = user + "\nReturn only JSON matching this schema:\n" + json.dumps(schema)
        response = client.messages.create(
            model=self.config["model"], system=system, messages=[{"role": "user", "content": request}],
            max_tokens=AIAnalysisConfig.MAX_TOKENS, temperature=AIAnalysisConfig.TEMPERATURE,
        )
        raw = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        parsed = json.loads(raw)
        if normalizer is not None:
            parsed = normalizer(parsed)
        return ProviderResult(parsed, self.config["model"], response.model, "anthropic",
                              response.id, "anthropic", response.usage.input_tokens,
                              response.usage.output_tokens, 0, 0, None)

    def invoke_text(
        self, system: str, user: str, control: AIRequestControl | None = None
    ) -> ProviderResult:
        from anthropic import Anthropic
        timeout = min(
            AIAnalysisConfig.REQUEST_TIMEOUT,
            max(1.0, control.remaining_seconds) if control else AIAnalysisConfig.REQUEST_TIMEOUT,
        )
        client = Anthropic(api_key=self.config["api_key"], timeout=timeout,
                           max_retries=0)
        if control:
            control.raise_if_stopped()
            control.bind_upstream(client)
            try:
                with client.messages.stream(
                    model=self.config["model"], system=system,
                    messages=[{"role": "user", "content": user}],
                    max_tokens=AIAnalysisConfig.MAX_TOKENS,
                    temperature=AIAnalysisConfig.TEMPERATURE,
                ) as stream:
                    control.bind_upstream(stream)
                    parts = []
                    for text in stream.text_stream:
                        control.raise_if_stopped()
                        parts.append(text)
                    response = stream.get_final_message()
                    content = "".join(parts).strip()
            except Exception as exc:
                if control.cancel_event.is_set():
                    raise AIRequestCancelled("AI analysis cancelled by operator") from exc
                raise
            finally:
                if 'stream' in locals():
                    control.clear_upstream(stream)
                control.clear_upstream(client)
                client.close()
        else:
            response = client.messages.create(
                model=self.config["model"], system=system,
                messages=[{"role": "user", "content": user}],
                max_tokens=AIAnalysisConfig.MAX_TOKENS, temperature=AIAnalysisConfig.TEMPERATURE,
            )
            content = "".join(
                block.text for block in response.content if getattr(block, "type", "") == "text"
            ).strip()
        if not content:
            raise AIProviderError("AI provider returned an empty narrative")
        return ProviderResult(content, self.config["model"], response.model, "anthropic",
                              response.id, "anthropic", response.usage.input_tokens,
                              response.usage.output_tokens, 0, 0, None)


class OllamaAdapter(ProviderAdapter):
    def invoke_json(
        self, system: str, user: str, schema: dict,
        normalizer: Callable[[dict], dict] | None = None,
    ) -> ProviderResult:
        body = json.dumps({"model": self.config["model"], "system": system, "prompt": user,
                           "stream": False, "format": schema,
                           "options": {"temperature": AIAnalysisConfig.TEMPERATURE}}).encode()
        headers = {"Content-Type": "application/json"}
        if self.config.get("api_key"):
            scheme = self.config.get("api_key_scheme", "Bearer")
            headers[self.config.get("api_key_header", "Authorization")] = (
                f"{scheme} {self.config['api_key']}" if scheme else self.config["api_key"]
            )
        request = urllib.request.Request(self.config["base_url"].rstrip("/") + "/api/generate",
                                         data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=AIAnalysisConfig.REQUEST_TIMEOUT) as response:
            payload = json.loads(response.read())
        parsed = json.loads(payload["response"])
        if normalizer is not None:
            parsed = normalizer(parsed)
        return ProviderResult(parsed, self.config["model"],
                              payload.get("model", self.config["model"]), "local", None,
                              "ollama", int(payload.get("prompt_eval_count", 0)),
                              int(payload.get("eval_count", 0)), 0, 0, 0.0)

    def invoke_text(
        self, system: str, user: str, control: AIRequestControl | None = None
    ) -> ProviderResult:
        body = json.dumps({"model": self.config["model"], "system": system, "prompt": user,
                           "stream": False,
                           "options": {"temperature": AIAnalysisConfig.TEMPERATURE,
                                       "num_predict": AIAnalysisConfig.MAX_TOKENS}}).encode()
        headers = {"Content-Type": "application/json"}
        if self.config.get("api_key"):
            scheme = self.config.get("api_key_scheme", "Bearer")
            headers[self.config.get("api_key_header", "Authorization")] = (
                f"{scheme} {self.config['api_key']}" if scheme else self.config["api_key"]
            )
        request = urllib.request.Request(self.config["base_url"].rstrip("/") + "/api/generate",
                                         data=body, headers=headers, method="POST")
        if control:
            control.raise_if_stopped()
        timeout = min(
            AIAnalysisConfig.REQUEST_TIMEOUT,
            max(1.0, control.remaining_seconds) if control else AIAnalysisConfig.REQUEST_TIMEOUT,
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if control:
                control.bind_upstream(response)
            try:
                payload = json.loads(response.read())
            finally:
                if control:
                    control.clear_upstream(response)
        content = str(payload.get("response") or "").strip()
        if not content:
            raise AIProviderError("AI provider returned an empty narrative")
        return ProviderResult(content, self.config["model"],
                              payload.get("model", self.config["model"]), "local", None,
                              "ollama", int(payload.get("prompt_eval_count", 0)),
                              int(payload.get("eval_count", 0)), 0, 0, 0.0)


def get_provider(config: dict | None = None) -> ProviderAdapter:
    config = config or AIAnalysisConfig.get_model_config()
    if config.get("provider") not in {"openrouter", "openai", "anthropic", "local"}:
        raise AIProviderError(f"Unsupported AI provider: {config.get('provider')}")
    if config["provider"] != "local" and not config.get("api_key"):
        raise AIProviderError(f"{config['provider'].upper()}_API_KEY not set in environment")
    if config["provider"] in {"openrouter", "openai"}:
        return OpenAICompatibleAdapter(config)
    if config["provider"] == "anthropic":
        return AnthropicAdapter(config)
    return OllamaAdapter(config)


def invoke_grounded_json(system: str, user: str, schema: dict,
                         config: dict | None = None,
                         normalizer: Callable[[dict], dict] | None = None,
                         validator: Callable[[dict], None] | None = None) -> ProviderResult:
    """Make a bounded call, trying OpenRouter models after semantic failures too."""
    config = dict(config or AIAnalysisConfig.get_model_config())
    assert_budget_available()
    acquired = _SEMAPHORE.acquire(timeout=AIAnalysisConfig.REQUEST_TIMEOUT)
    if not acquired:
        raise AIProviderError("AI concurrency limit reached")
    try:
        models = [config.get("model")]
        if config.get("provider") == "openrouter":
            models.extend(config.get("fallback_models", []))
        failures = []
        for model in dict.fromkeys(item for item in models if item):
            route = {**config, "model": model, "fallback_models": []}
            if route.get("provider") == "openrouter" and route.get("base_url"):
                try:
                    model_info = fetch_openrouter_model_info(model=model, config=route)
                except AIProviderError:
                    # A temporary catalog failure must not disable analysis. The adapter
                    # uses a conservative parameter set when capabilities are unknown.
                    model_info = None
                route["capabilities_known"] = bool(model_info and model_info.get("available"))
                route["supported_parameters"] = (
                    model_info.get(
                        "negotiated_supported_parameters",
                        model_info.get("supported_parameters", []),
                    ) if model_info else []
                )
            try:
                adapter = get_provider(route)
                if normalizer is None:
                    result = adapter.invoke_json(system, user, schema)
                else:
                    result = adapter.invoke_json(system, user, schema, normalizer=normalizer)
                if validator is not None:
                    validator(result.content)
                return result
            except Exception as exc:
                failures.append(f"{model}: {_safe_error(exc)}")
        if failures:
            raise AIProviderError(
                "All configured AI models failed the required analysis contract. "
                + " | ".join(failures)
            )
        raise AIProviderError("No AI model is configured")
    except (AIProviderError, AIBudgetExceeded):
        raise
    except Exception as exc:
        raise AIProviderError(_safe_error(exc)) from exc
    finally:
        _SEMAPHORE.release()


def invoke_narrative(
    system: str, user: str, config: dict | None = None,
    control: AIRequestControl | None = None,
) -> ProviderResult:
    """Make a bounded generic-text call with model fallback and capability negotiation."""
    config = dict(config or AIAnalysisConfig.get_model_config())
    control = control or AIRequestControl(
        request_id=f"internal-{time.time_ns()}", backtest_id=None, kind="internal",
        timeout_seconds=AIAnalysisConfig.REQUEST_TIMEOUT,
    )
    control.raise_if_stopped()
    assert_budget_available()
    acquired = _SEMAPHORE.acquire(timeout=max(0.001, control.remaining_seconds))
    if not acquired:
        control.raise_if_stopped()
        raise AIRequestTimedOut(
            f"AI analysis timed out after {control.timeout_seconds} seconds"
        )
    try:
        models = [config.get("model")]
        if config.get("provider") == "openrouter":
            models.extend(config.get("fallback_models", []))
        failures = []
        for model in dict.fromkeys(item for item in models if item):
            control.raise_if_stopped()
            route = {**config, "model": model, "fallback_models": []}
            if route.get("provider") == "openrouter" and route.get("base_url"):
                try:
                    info = fetch_openrouter_model_info(model=model, config=route)
                except AIProviderError:
                    info = None
                route["capabilities_known"] = bool(info and info.get("available"))
                route["supported_parameters"] = (
                    info.get("negotiated_supported_parameters", info.get("supported_parameters", []))
                    if info else []
                )
            try:
                control.raise_if_stopped()
                return get_provider(route).invoke_text(system, user, control=control)
            except (AIRequestCancelled, AIRequestTimedOut):
                raise
            except Exception as exc:
                failures.append(f"{model}: {_safe_error(exc)}")
        if failures:
            raise AIProviderError(
                "All configured AI models failed to return a narrative. " + " | ".join(failures)
            )
        raise AIProviderError("No AI model is configured")
    finally:
        _SEMAPHORE.release()


def public_config() -> dict:
    """Return an admin-safe configuration summary; secrets are never returned."""
    config = AIAnalysisConfig.get_model_config()
    valid, reason = AIAnalysisConfig.validate_config()
    model = config.get("model", "")
    return {
        "provider": config["provider"], "requested_model": model,
        "model_is_pinned": not model.startswith("~") and ":auto" not in model,
        "model_choices": config.get("model_choices", []),
        "fallback_models": config.get("fallback_models", []),
        "base_url": config.get("base_url"), "configured": valid,
        "configuration_error": None if valid else reason,
        "api_key": "configured" if config.get("api_key") else "not configured",
        "strategy_excerpts": AIAnalysisConfig.INCLUDE_ARCHIVED_STRATEGY_EXCERPTS,
        "outbound_data_notice": "AI evidence, parsed strategy rules, and any enabled archived code excerpts may leave this LAN.",
        "task_profiles": {"grounded_backtest": model},
        "limits": {"daily_requests": AIAnalysisConfig.MAX_DAILY_ANALYSES,
                   "daily_tokens": AIAnalysisConfig.MAX_DAILY_TOKENS,
                   "daily_cost_usd": AIAnalysisConfig.DAILY_COST_LIMIT,
                   "concurrency": AIAnalysisConfig.MAX_CONCURRENT_REQUESTS,
                   "timeout_seconds": AIAnalysisConfig.REQUEST_TIMEOUT,
                   "max_output_tokens": AIAnalysisConfig.MAX_TOKENS},
    }


def _select_endpoint_parameters(endpoints: list[dict], fallback: list[str]) -> list[str]:
    """Choose one active endpoint profile instead of combining incompatible unions."""
    active = [
        set(item.get("supported_parameters") or [])
        for item in endpoints
        if item.get("status") in {None, 0}
    ]
    if not active:
        return list(fallback)

    def score(parameters: set[str]) -> tuple[int, int]:
        structured = bool({"response_format", "structured_outputs"} & parameters)
        token_limit = bool({"max_tokens", "max_completion_tokens"} & parameters)
        reasoning = bool({"reasoning", "reasoning_effort"} & parameters)
        return (100 * structured + 20 * token_limit + 5 * reasoning
                + int("temperature" in parameters), len(parameters))

    return sorted(max(active, key=score))


def fetch_openrouter_model_info(
    *, model: str | None = None, config: dict | None = None, force: bool = False,
) -> dict | None:
    """Fetch public catalog capabilities for one OpenRouter model."""
    config = dict(config or AIAnalysisConfig.get_model_config())
    if AIAnalysisConfig.PRIMARY_PROVIDER == "disabled" or config["provider"] != "openrouter":
        return None
    model = model or config["model"]
    global _CATALOG_CACHE
    with _CATALOG_LOCK:
        cached = _CATALOG_CACHE
    if not force and cached and time.time() - cached[0] < 3600:
        models = cached[1]
    else:
        try:
            import requests
            response = requests.get(config["base_url"].rstrip("/") + "/models",
                                    headers={"Accept": "application/json"},
                                    timeout=min(AIAnalysisConfig.REQUEST_TIMEOUT, 15))
            response.raise_for_status()
            models = response.json().get("data", [])
            with _CATALOG_LOCK:
                _CATALOG_CACHE = (time.time(), models)
        except Exception as exc:
            if cached:
                models = cached[1]
            else:
                raise AIProviderError(_safe_error(exc)) from exc
    match = next((item for item in models if model in {item.get("id"), item.get("canonical_slug")}), None)
    if not match:
        return {"id": model, "available": False, "pricing": None,
                "context_length": None, "supported_parameters": []}
    endpoints = []
    endpoint_error = None
    endpoint_cache_key = str(match.get("id") or model)
    with _CATALOG_LOCK:
        endpoint_cached = _ENDPOINT_CACHE.get(endpoint_cache_key)
    if not force and endpoint_cached and time.time() - endpoint_cached[0] < 3600:
        endpoints = endpoint_cached[1]
    else:
        try:
            import requests
            endpoint_url = (
                config["base_url"].rstrip("/") + "/models/"
                + urllib.parse.quote(endpoint_cache_key, safe="/:") + "/endpoints"
            )
            response = requests.get(endpoint_url, headers={"Accept": "application/json"},
                                    timeout=min(AIAnalysisConfig.REQUEST_TIMEOUT, 15))
            response.raise_for_status()
            endpoints = (response.json().get("data") or {}).get("endpoints", [])
            with _CATALOG_LOCK:
                _ENDPOINT_CACHE[endpoint_cache_key] = (time.time(), endpoints)
        except Exception as exc:
            if endpoint_cached:
                endpoints = endpoint_cached[1]
            else:
                endpoint_error = _safe_error(exc)
    aggregate_parameters = match.get("supported_parameters") or []
    negotiated_parameters = _select_endpoint_parameters(endpoints, aggregate_parameters)
    return {"id": match.get("id"), "canonical_slug": match.get("canonical_slug"),
            "available": True, "context_length": match.get("context_length"),
            "supported_parameters": aggregate_parameters,
            "negotiated_supported_parameters": negotiated_parameters,
            "active_endpoint_count": sum(
                item.get("status") in {None, 0} for item in endpoints
            ),
            "endpoint_capability_error": endpoint_error,
            "pricing": match.get("pricing") or None,
            "expiration_date": match.get("expiration_date")}
