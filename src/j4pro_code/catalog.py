"""Provider and model catalog from https://models.dev (the catalog opencode uses).

The catalog is cached at ~/.j4pro/cache/models.json and refreshed once a day. It gives
every provider's API base URL and key variable, and every model's context window,
capabilities and prices, so j4pro can list, connect and price ~300 providers.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from j4pro_code.config import HOME_DIR

CATALOG_URL = os.environ.get("J4PRO_CATALOG_URL", "https://models.dev/api.json")
CACHE_FILE = HOME_DIR / "cache" / "models.json"
STATE_FILE = HOME_DIR / "state.json"
MAX_AGE = 24 * 3600

# Shown first in pickers, in this order.
POPULAR = [
    "anthropic", "openai", "google", "deepseek", "openrouter", "xai", "groq", "mistral",
    "moonshotai", "zai", "minimax", "github-copilot", "ollama", "lmstudio", "amazon-bedrock",
    "google-vertex", "azure", "fireworks-ai", "togetherai", "cerebras", "huggingface", "vercel",
]

# models.dev provider id -> native LangChain provider for init_chat_model.
NATIVE = {
    "anthropic": "anthropic",
    "openai": "openai",
    "google": "google_genai",
    "google-vertex": "google_vertexai",
    "amazon-bedrock": "bedrock_converse",
    "azure": "azure_openai",
    "cohere": "cohere",
    "deepseek": "deepseek",
    "groq": "groq",
    "mistral": "mistralai",
    "xai": "xai",
}
# OpenAI-compatible endpoints for providers whose models.dev entry has no `api`
# (used when the native LangChain package isn't installed).
COMPAT_FALLBACK = {
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "xai": "https://api.x.ai/v1",
    "deepseek": "https://api.deepseek.com",
    "togetherai": "https://api.together.xyz/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "vercel": "https://ai-gateway.vercel.sh/v1",
    "perplexity": "https://api.perplexity.ai",
}
# LangChain provider names still accepted in model specs (`google_genai:gemini-…`).
ALIASES = {
    "google_genai": "google",
    "google_vertexai": "google-vertex",
    "bedrock_converse": "amazon-bedrock",
    "bedrock": "amazon-bedrock",
    "mistralai": "mistral",
    "azure_openai": "azure",
    "fireworks": "fireworks-ai",
    "together": "togetherai",
}
LOCAL_OLLAMA = "http://localhost:11434"


@dataclass
class Model:
    id: str
    name: str
    provider: str
    context: int = 0
    output: int = 0
    tool_call: bool = True
    reasoning: bool = False
    attachment: bool = False
    release_date: str = ""
    cost: dict[str, float] = field(default_factory=dict)

    @property
    def spec(self) -> str:
        return f"{self.provider}:{self.id}"

    def price_label(self) -> str:
        if not self.cost:
            return ""
        i, o = self.cost.get("input"), self.cost.get("output")
        if not i and not o:
            return "free"
        return f"${_num(i)}/${_num(o)}"


@dataclass
class Provider:
    id: str
    name: str
    env: list[str] = field(default_factory=list)
    npm: str = ""
    api: str = ""
    doc: str = ""
    models: dict[str, Model] = field(default_factory=dict)

    @property
    def is_local(self) -> bool:
        return "localhost" in self.api or "127.0.0.1" in self.api

    @property
    def key_env(self) -> str | None:
        """The single variable that holds this provider's API key, if any."""
        if self.is_local:
            return None
        for name in self.env:
            if any(word in name for word in ("KEY", "TOKEN")):
                return name
        return None

    def connected(self) -> bool:
        if self.is_local:
            return True
        if self.id == "amazon-bedrock":
            return any(os.environ.get(v) for v in ("AWS_ACCESS_KEY_ID", "AWS_PROFILE", "AWS_BEARER_TOKEN_BEDROCK"))
        if self.id == "google-vertex":
            return bool(os.environ.get("GOOGLE_VERTEX_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT"))
        return any(os.environ.get(v) for v in self.env)


def _num(value: float | None) -> str:
    if value is None:
        return "?"
    return f"{value:g}"


class Catalog:
    def __init__(self, providers: dict[str, Provider]) -> None:
        self.providers = providers

    # ---- loading ----------------------------------------------------------------------
    @classmethod
    def load(cls, *, refresh: bool = False, offline: bool = False) -> Catalog:
        data: dict[str, Any] | None = None
        fresh = CACHE_FILE.is_file() and time.time() - CACHE_FILE.stat().st_mtime < MAX_AGE
        if CACHE_FILE.is_file() and (fresh or offline) and not refresh:
            data = _read_json(CACHE_FILE)
        if data is None and not offline:
            data = _download()
        if data is None and CACHE_FILE.is_file():
            data = _read_json(CACHE_FILE)  # stale is better than nothing
        catalog = cls(_parse(data or {}))
        catalog._add_local_ollama()
        return catalog

    def _add_local_ollama(self) -> None:
        """Add models from a locally running Ollama, if any (not part of models.dev)."""
        base = os.environ.get("OLLAMA_HOST", LOCAL_OLLAMA)
        if not base.startswith("http"):
            base = f"http://{base}"
        try:
            resp = httpx.get(f"{base}/api/tags", timeout=0.4)
            names = [m["name"] for m in resp.json().get("models", [])]
        except (httpx.HTTPError, ValueError, KeyError):
            return
        provider = Provider("ollama", "Ollama (local)", api=f"{base}/v1", npm="ollama")
        for name in names:
            provider.models[name] = Model(id=name, name=name, provider="ollama", context=0, cost={})
        self.providers["ollama"] = provider

    # ---- queries ----------------------------------------------------------------------
    def provider(self, pid: str) -> Provider | None:
        return self.providers.get(ALIASES.get(pid, pid))

    def model(self, spec: str) -> Model | None:
        if ":" not in spec:
            return None
        pid, mid = spec.split(":", 1)
        provider = self.provider(pid)
        return provider.models.get(mid) if provider else None

    def ordered_providers(self) -> list[Provider]:
        rank = {pid: i for i, pid in enumerate(POPULAR)}
        return sorted(
            self.providers.values(),
            key=lambda p: (not p.connected(), rank.get(p.id, 999), p.name.lower()),
        )

    def connected(self) -> list[Provider]:
        return [p for p in self.ordered_providers() if p.connected() and p.models]

    @staticmethod
    def sorted_models(provider: Provider, tools_only: bool = True) -> list[Model]:
        models = [m for m in provider.models.values() if m.tool_call or not tools_only]
        return sorted(models, key=lambda m: (m.release_date or "", m.name), reverse=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _download() -> dict[str, Any] | None:
    try:
        resp = httpx.get(CATALOG_URL, timeout=15, follow_redirects=True)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(data))
    return data


def _parse(data: dict[str, Any]) -> dict[str, Provider]:
    providers: dict[str, Provider] = {}
    for pid, raw in data.items():
        if not isinstance(raw, dict):
            continue
        provider = Provider(
            id=pid,
            name=str(raw.get("name") or pid),
            env=list(raw.get("env") or []),
            npm=str(raw.get("npm") or ""),
            api=str(raw.get("api") or ""),
            doc=str(raw.get("doc") or ""),
        )
        for mid, m in (raw.get("models") or {}).items():
            limit = m.get("limit") or {}
            provider.models[mid] = Model(
                id=mid,
                name=str(m.get("name") or mid),
                provider=pid,
                context=int(limit.get("context") or 0),
                output=int(limit.get("output") or 0),
                tool_call=bool(m.get("tool_call", False)),
                reasoning=bool(m.get("reasoning", False)),
                attachment=bool(m.get("attachment", False)),
                release_date=str(m.get("release_date") or ""),
                cost={k: float(v) for k, v in (m.get("cost") or {}).items() if isinstance(v, (int, float))},
            )
        providers[pid] = provider
    return providers


# ---- recent models ------------------------------------------------------------------
def recent_models(limit: int = 8) -> list[str]:
    data = _read_json(STATE_FILE) or {}
    return list(data.get("recent_models", []))[:limit]


def remember_model(spec: str) -> None:
    data = _read_json(STATE_FILE) or {}
    recent = [s for s in data.get("recent_models", []) if s != spec]
    data["recent_models"] = [spec, *recent][:12]
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(data, indent=1))


_CATALOG: Catalog | None = None


def get_catalog(*, refresh: bool = False) -> Catalog:
    """Process-wide catalog (loaded lazily, from cache when fresh)."""
    global _CATALOG
    if _CATALOG is None or refresh:
        offline = os.environ.get("J4PRO_OFFLINE") == "1"
        _CATALOG = Catalog.load(refresh=refresh, offline=offline)
    return _CATALOG
