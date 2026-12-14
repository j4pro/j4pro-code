"""Model resolution: any LangChain chat model from a `provider:model` string."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from j4pro_code.config import Settings

# provider prefix -> (python package, pip extra / package to install, API key env var)
PROVIDERS: dict[str, tuple[str, str, str | None]] = {
    "anthropic": ("langchain_anthropic", "langchain-anthropic", "ANTHROPIC_API_KEY"),
    "openai": ("langchain_openai", "langchain-openai", "OPENAI_API_KEY"),
    "azure_openai": ("langchain_openai", "langchain-openai", "AZURE_OPENAI_API_KEY"),
    "google_genai": ("langchain_google_genai", "langchain-google-genai", "GOOGLE_API_KEY"),
    "google_vertexai": ("langchain_google_vertexai", "langchain-google-vertexai", None),
    "bedrock_converse": ("langchain_aws", "langchain-aws", None),
    "bedrock": ("langchain_aws", "langchain-aws", None),
    "ollama": ("langchain_ollama", "langchain-ollama", None),
    "groq": ("langchain_groq", "langchain-groq", "GROQ_API_KEY"),
    "mistralai": ("langchain_mistralai", "langchain-mistralai", "MISTRAL_API_KEY"),
    "deepseek": ("langchain_deepseek", "langchain-deepseek", "DEEPSEEK_API_KEY"),
    "xai": ("langchain_xai", "langchain-xai", "XAI_API_KEY"),
    "openrouter": ("langchain_openrouter", "langchain-openrouter", "OPENROUTER_API_KEY"),
    "fireworks": ("langchain_fireworks", "langchain-fireworks", "FIREWORKS_API_KEY"),
    "together": ("langchain_together", "langchain-together", "TOGETHER_API_KEY"),
    "cohere": ("langchain_cohere", "langchain-cohere", "COHERE_API_KEY"),
    "perplexity": ("langchain_perplexity", "langchain-perplexity", "PPLX_API_KEY"),
    "huggingface": ("langchain_huggingface", "langchain-huggingface", "HUGGINGFACEHUB_API_TOKEN"),
    "nvidia": ("langchain_nvidia_ai_endpoints", "langchain-nvidia-ai-endpoints", "NVIDIA_API_KEY"),
    "litellm": ("langchain_litellm", "langchain-litellm", None),
}

# A few well-known model ids shown in `/model` completion. Any other id works too.
SUGGESTED_MODELS = [
    "anthropic:claude-opus-4-7",
    "anthropic:claude-sonnet-4-6",
    "anthropic:claude-haiku-4-5",
    "openai:gpt-5.5",
    "openai:gpt-5.5-mini",
    "google_genai:gemini-2.5-pro",
    "google_genai:gemini-2.5-flash",
    "ollama:qwen3-coder",
    "groq:llama-3.3-70b-versatile",
    "mistralai:mistral-large-latest",
    "deepseek:deepseek-chat",
    "xai:grok-4",
    "openrouter:anthropic/claude-sonnet-4.6",
]


class ModelError(RuntimeError):
    """Raised when a model string can't be turned into a chat model."""


def split_model(spec: str) -> tuple[str, str]:
    if ":" not in spec:
        raise ModelError(
            f"Model '{spec}' needs a provider prefix, e.g. 'openai:{spec}' or 'anthropic:{spec}'."
        )
    provider, name = spec.split(":", 1)
    return provider, name


def _package_ok(langchain_provider: str) -> bool:
    module = PROVIDERS.get(langchain_provider, (None,))[0]
    return module is None or importlib.util.find_spec(module) is not None


def _base_kwargs(provider: str, settings: Settings) -> dict[str, Any]:
    kwargs: dict[str, Any] = dict(settings.get(f"model_kwargs.{provider}", {}) or {})
    if (temp := settings.get("temperature")) is not None:
        kwargs.setdefault("temperature", temp)
    if (max_tokens := settings.get("max_tokens")) is not None:
        kwargs.setdefault("max_tokens", max_tokens)
    return kwargs


def _openai_compatible(name: str, base_url: str, api_key: str, kwargs: dict[str, Any]) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(model=name, base_url=base_url, api_key=api_key or "not-needed", stream_usage=True, **kwargs)


def _init_native(spec: str, name: str, provider: str, kwargs: dict[str, Any]) -> BaseChatModel:
    if not _package_ok(provider):
        package = PROVIDERS[provider][1]
        raise ModelError(
            f"Provider '{provider}' needs the '{package}' package.\n"
            f"Install it with: uv tool install j4pro-code --with {package}  (or: uv add {package})"
        )
    if provider == "openai":
        kwargs.setdefault("stream_usage", True)
    if provider == "google_genai" and not os.environ.get("GOOGLE_API_KEY"):
        alt = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_GENERATIVE_AI_API_KEY")
        if alt:
            kwargs.setdefault("google_api_key", alt)
    try:
        return init_chat_model(name, model_provider=provider, **kwargs)
    except Exception as exc:  # noqa: BLE001 - surface any provider error nicely
        env = PROVIDERS.get(provider, (None, None, None))[2]
        if env and env in str(exc):
            raise ModelError(f"{env} is not set (needed for {spec}). Use /connect or /key to add it.") from exc
        first = str(exc).strip().splitlines()[-1] if str(exc).strip() else type(exc).__name__
        raise ModelError(f"Could not load model '{spec}': {first}") from exc


def load_model(spec: str, settings: Settings) -> BaseChatModel:
    """Build a chat model for `provider:model`.

    Resolution order: custom providers from settings → models.dev catalog providers
    (native LangChain package when available, else their OpenAI/Anthropic-compatible
    API) → plain LangChain provider names (e.g. `ollama:`, `google_genai:`).
    """
    from j4pro_code.catalog import COMPAT_FALLBACK, NATIVE, get_catalog

    provider, name = split_model(spec)
    kwargs = _base_kwargs(provider, settings)

    custom = settings.get(f"providers.{provider}")
    if custom:
        api_key = os.environ.get(custom.get("api_key_env", ""), "") or custom.get("api_key", "")
        return _openai_compatible(name, custom["base_url"], api_key, kwargs)

    if provider in PROVIDERS and provider not in ("anthropic", "openai", "deepseek", "groq", "xai", "cohere"):
        # A LangChain provider name such as `google_genai` or `ollama`.
        return _init_native(spec, name, provider, kwargs)

    cp = get_catalog().provider(provider)
    if cp is None:
        if provider in PROVIDERS:
            return _init_native(spec, name, provider, kwargs)
        raise ModelError(f"Unknown provider '{provider}'. Use /connect to see available providers.")

    native = NATIVE.get(cp.id)
    if cp.id == "ollama":
        if _package_ok("ollama"):
            return _init_native(spec, name, "ollama", {"base_url": cp.api.removesuffix("/v1"), **kwargs})
        return _openai_compatible(name, cp.api, "", kwargs)
    if native and _package_ok(native):
        return _init_native(spec, name, native, kwargs)
    api_key = os.environ.get(cp.key_env or "", "")
    if cp.npm.endswith("/anthropic") and cp.api:
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=name, base_url=cp.api.removesuffix("/v1"), api_key=api_key, **kwargs)
    base = cp.api or COMPAT_FALLBACK.get(cp.id)
    if base:
        return _openai_compatible(name, base, api_key, kwargs)
    if native:
        return _init_native(spec, name, native, kwargs)  # reports the missing package
    raise ModelError(f"Provider '{cp.name}' isn't supported yet (its SDK is {cp.npm or 'unknown'}).")


def context_window(model: BaseChatModel, settings: Settings, spec: str | None = None) -> int:
    if spec:
        from j4pro_code.catalog import get_catalog

        info = get_catalog().model(spec)
        if info and info.context:
            return info.context
    profile = getattr(model, "profile", None) or {}
    window = profile.get("max_input_tokens") if isinstance(profile, dict) else None
    return int(window or settings.get("context.fallback_window", 128_000))


def catalog_pricing(spec: str) -> dict[str, float] | None:
    from j4pro_code.catalog import get_catalog

    info = get_catalog().model(spec)
    return dict(info.cost) if info and info.cost else None


def save_api_key(env_name: str, value: str) -> Path:
    """Store an API key in ~/.j4pro/.env (mode 600) and set it for this process."""
    from j4pro_code.config import HOME_DIR

    path = HOME_DIR / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [ln for ln in lines if not ln.split("=", 1)[0].strip() == env_name]
    lines.append(f"{env_name}={value}")
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)
    os.environ[env_name] = value
    return path


def api_key_env(spec: str, settings: Settings) -> str | None:
    """The env var holding the API key for this model's provider, if it has one."""
    from j4pro_code.catalog import get_catalog

    if ":" not in spec:
        return None
    provider, _ = split_model(spec)
    custom = settings.get(f"providers.{provider}")
    if custom:
        return custom.get("api_key_env") or None
    if provider in PROVIDERS and get_catalog().provider(provider) is None:
        return PROVIDERS[provider][2]
    cp = get_catalog().provider(provider)
    if cp is not None:
        return cp.key_env
    return PROVIDERS.get(provider, (None, None, None))[2]


def missing_api_key(spec: str, settings: Settings) -> str | None:
    """Return the env var name if the provider's API key is clearly missing."""
    from j4pro_code.catalog import get_catalog

    if ":" not in spec:
        return None  # load_model reports the malformed spec
    provider, _ = split_model(spec)
    if settings.get(f"providers.{provider}"):
        return None
    cp = get_catalog().provider(provider)
    if cp is not None and (provider not in PROVIDERS or provider in ("anthropic", "openai", "deepseek",
                                                                   "groq", "xai", "cohere")):
        return None if cp.connected() else (cp.key_env or (cp.env[0] if cp.env else None))
    env = PROVIDERS.get(provider, (None, None, None))[2]
    if env and not os.environ.get(env):
        if provider == "google_genai" and (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_GENERATIVE_AI_API_KEY")):
            return None
        return env
    return None
