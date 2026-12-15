"""Safe environment configuration for StratScorer AI providers."""

import os
from dotenv import load_dotenv

load_dotenv()


def _integer(name: str, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(os.getenv(name, default)))
    except ValueError:
        return default


def _float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        return max(minimum, float(os.getenv(name, default)))
    except ValueError:
        return default


def _list(name: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, "").split(",") if item.strip()]


class AIAnalysisConfig:
    """Configuration only; API keys remain in the process environment."""

    PRIMARY_PROVIDER = os.getenv("AI_PROVIDER", "openrouter").strip().lower()

    OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
    OPENROUTER_BASE_URL = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "anthropic/claude-opus-5.5")
    OPENROUTER_MODEL_CHOICES = _list("OPENROUTER_MODEL_CHOICES") or [
        OPENROUTER_MODEL, "anthropic/claude-sonnet-5.5", "openai/gpt-5.6-luna",
    ]
    INCLUDE_ARCHIVED_STRATEGY_EXCERPTS = (
        os.getenv("AI_INCLUDE_ARCHIVED_STRATEGY_EXCERPTS", "false").strip().lower() in {"1", "true", "yes"}
    )
    OPENROUTER_FALLBACK_MODELS = _list("OPENROUTER_FALLBACK_MODELS")
    OPENROUTER_HTTP_REFERER = os.getenv("OPENROUTER_HTTP_REFERER", "")
    OPENROUTER_APP_TITLE = os.getenv("OPENROUTER_APP_TITLE", "StratScorer")

    ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
    ANTHROPIC_SIMPLE_MODEL = os.getenv("ANTHROPIC_SIMPLE_MODEL", "claude-3-5-haiku-20241022")
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
    OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    OPENAI_SIMPLE_MODEL = os.getenv("OPENAI_SIMPLE_MODEL", "gpt-4.1-mini")
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

    LOCAL_MODEL = os.getenv("OLLAMA_MODEL", os.getenv("LOCAL_MODEL", "qwen3.5:9b"))
    LOCAL_BASE_URL = os.getenv("OLLAMA_BASE_URL", os.getenv("LOCAL_BASE_URL", "http://localhost:11434"))
    LOCAL_API_KEY = os.getenv("OLLAMA_API_KEY", os.getenv("LOCAL_API_KEY", ""))
    LOCAL_API_KEY_HEADER = os.getenv("OLLAMA_API_KEY_HEADER", "Authorization")
    LOCAL_API_KEY_SCHEME = os.getenv("OLLAMA_API_KEY_SCHEME", "Bearer")

    USE_SIMPLE_MODEL_ROUTING = False
    COMPLEXITY_THRESHOLD = 0.7
    ENABLE_STREAMING = False
    ENABLE_CACHING = True
    ENABLE_CONVERSATION = True
    ENABLE_ROBUSTNESS_ANALYSIS = True
    MAX_TOKENS = _integer("AI_MAX_OUTPUT_TOKENS", 6000, 256)
    TEMPERATURE = _float("AI_TEMPERATURE", 0.2)
    CACHE_TTL_HOURS = _integer("AI_CACHE_TTL_HOURS", 24)
    CACHE_ENABLED = os.getenv("AI_CACHE_ENABLED", "true").lower() in {"1", "true", "yes"}
    MAX_DAILY_ANALYSES = _integer("AI_MAX_DAILY_REQUESTS", 25, 1)
    MAX_DAILY_TOKENS = _integer("AI_MAX_DAILY_TOKENS", 500_000, 1)
    DAILY_COST_LIMIT = _float("AI_DAILY_COST_LIMIT_USD", 5.0)
    WARN_COST_THRESHOLD = _float("AI_WARN_COST_USD", 1.0)
    MAX_CONCURRENT_REQUESTS = _integer("AI_MAX_CONCURRENT_REQUESTS", 2, 1)
    REQUEST_TIMEOUT = _integer("AI_REQUEST_TIMEOUT_SECONDS", 90, 1)
    RETRY_ATTEMPTS = _integer("AI_RETRY_ATTEMPTS", 2)
    RETRY_DELAY = _float("AI_RETRY_DELAY_SECONDS", 2.0)
    SCHEMA_RETRY_ATTEMPTS = _integer("AI_SCHEMA_RETRY_ATTEMPTS", 1)
    OPENROUTER_REASONING_EFFORT = os.getenv("OPENROUTER_REASONING_EFFORT", "low")

    PRICING = {
        "anthropic": {
            "claude-3-5-sonnet-20241022": {"input": 3.0, "output": 15.0},
            "claude-3-5-haiku-20241022": {"input": 0.8, "output": 4.0},
        },
        "openai": {"gpt-4.1-mini": {"input": 0.4, "output": 1.6}},
    }

    @classmethod
    def get_model_config(cls) -> dict:
        if cls.PRIMARY_PROVIDER not in {"openrouter", "anthropic", "openai", "local"}:
            return {"provider": "disabled", "model": ""}
        if cls.PRIMARY_PROVIDER == "openrouter":
            return {"provider": "openrouter", "model": cls.OPENROUTER_MODEL,
                    "model_choices": cls.OPENROUTER_MODEL_CHOICES,
                    "fallback_models": cls.OPENROUTER_FALLBACK_MODELS,
                    "base_url": cls.OPENROUTER_BASE_URL, "api_key": cls.OPENROUTER_API_KEY,
                    "http_referer": cls.OPENROUTER_HTTP_REFERER,
                    "app_title": cls.OPENROUTER_APP_TITLE}
        if cls.PRIMARY_PROVIDER == "anthropic":
            return {"provider": "anthropic", "model": cls.ANTHROPIC_MODEL,
                    "simple_model": cls.ANTHROPIC_SIMPLE_MODEL, "api_key": cls.ANTHROPIC_API_KEY}
        if cls.PRIMARY_PROVIDER == "openai":
            return {"provider": "openai", "model": cls.OPENAI_MODEL,
                    "simple_model": cls.OPENAI_SIMPLE_MODEL, "api_key": cls.OPENAI_API_KEY}
        return {"provider": "local", "model": cls.LOCAL_MODEL, "base_url": cls.LOCAL_BASE_URL,
                "api_key": cls.LOCAL_API_KEY, "api_key_header": cls.LOCAL_API_KEY_HEADER,
                "api_key_scheme": cls.LOCAL_API_KEY_SCHEME}

    @classmethod
    def get_local_llm_kwargs(cls, config: dict) -> dict:
        kwargs = {"model": config["model"], "base_url": config["base_url"],
                  "temperature": cls.TEMPERATURE, "timeout": cls.REQUEST_TIMEOUT}
        if config.get("api_key"):
            scheme = config.get("api_key_scheme", "Bearer")
            value = f"{scheme} {config['api_key']}" if scheme else config["api_key"]
            kwargs["headers"] = {config.get("api_key_header", "Authorization"): value}
        return kwargs

    @classmethod
    def estimate_cost(cls, input_tokens: int, output_tokens: int,
                      provider: str | None = None, model: str | None = None) -> float | None:
        provider = provider or cls.PRIMARY_PROVIDER
        if provider == "local":
            return 0.0
        model = model or cls.get_model_config()["model"]
        pricing = cls.PRICING.get(provider, {}).get(model)
        if not pricing:
            return None
        return input_tokens / 1_000_000 * pricing["input"] + output_tokens / 1_000_000 * pricing["output"]

    @classmethod
    def validate_config(cls) -> tuple[bool, str]:
        if cls.PRIMARY_PROVIDER == "disabled":
            return False, "AI requests disabled"
        if cls.PRIMARY_PROVIDER not in {"openrouter", "anthropic", "openai", "local"}:
            return False, f"Unsupported AI_PROVIDER: {cls.PRIMARY_PROVIDER}"
        key = {"openrouter": cls.OPENROUTER_API_KEY, "anthropic": cls.ANTHROPIC_API_KEY,
               "openai": cls.OPENAI_API_KEY}.get(cls.PRIMARY_PROVIDER)
        if key is not None and not key:
            return False, f"{cls.PRIMARY_PROVIDER.upper()}_API_KEY not set in environment"
        return True, ""


def get_llm_config() -> dict:
    return AIAnalysisConfig.get_model_config()
