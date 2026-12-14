from __future__ import annotations

import json
from pathlib import Path

import pytest

SAMPLE = {
    "deepseek": {
        "id": "deepseek", "name": "DeepSeek", "env": ["DEEPSEEK_API_KEY"],
        "npm": "@ai-sdk/openai-compatible", "api": "https://api.deepseek.com",
        "models": {
            "deepseek-chat": {"name": "DeepSeek Chat", "tool_call": True, "release_date": "2026-01-01",
                              "limit": {"context": 128000}, "cost": {"input": 0.27, "output": 1.1}},
            "deepseek-embed": {"name": "Embed", "tool_call": False},
        },
    },
    "acme": {
        "id": "acme", "name": "Acme AI", "env": ["ACME_API_KEY"], "npm": "@ai-sdk/openai-compatible",
        "api": "https://api.acme.test/v1",
        "models": {"acme-1": {"name": "Acme 1", "tool_call": True, "limit": {"context": 64000},
                              "cost": {"input": 1, "output": 2}}},
    },
    "minimax": {
        "id": "minimax", "name": "MiniMax", "env": ["MINIMAX_API_KEY"], "npm": "@ai-sdk/anthropic",
        "api": "https://api.minimax.io/anthropic/v1",
        "models": {"MiniMax-M3": {"name": "MiniMax M3", "tool_call": True}},
    },
    "lmstudio": {
        "id": "lmstudio", "name": "LM Studio", "env": ["LMSTUDIO_API_KEY"], "npm": "@ai-sdk/openai-compatible",
        "api": "http://127.0.0.1:1234/v1", "models": {"qwen": {"name": "Qwen", "tool_call": True}},
    },
}


@pytest.fixture
def catalog(j4home: Path, monkeypatch: pytest.MonkeyPatch):
    import j4pro_code.catalog as cat

    cat.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    cat.CACHE_FILE.write_text(json.dumps(SAMPLE))
    for env in ("DEEPSEEK_API_KEY", "ACME_API_KEY", "MINIMAX_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    return cat.get_catalog(refresh=False)


def test_catalog_parsing_and_connection(catalog, monkeypatch) -> None:
    ds = catalog.provider("deepseek")
    assert ds.key_env == "DEEPSEEK_API_KEY" and not ds.connected()
    assert [m.id for m in catalog.sorted_models(ds)] == ["deepseek-chat"]  # no tool support filtered
    assert catalog.model("deepseek:deepseek-chat").price_label() == "$0.27/$1.1"
    assert catalog.provider("lmstudio").connected()  # local, no key needed
    monkeypatch.setenv("DEEPSEEK_API_KEY", "x")
    assert ds.connected()
    assert catalog.connected()[0].id == "deepseek"


def test_load_model_from_catalog(catalog, monkeypatch) -> None:
    from langchain_anthropic import ChatAnthropic
    from langchain_openai import ChatOpenAI

    from j4pro_code.config import load_settings
    from j4pro_code.models import catalog_pricing, context_window, load_model, missing_api_key

    settings = load_settings()
    assert missing_api_key("acme:acme-1", settings) == "ACME_API_KEY"
    monkeypatch.setenv("ACME_API_KEY", "k")
    assert missing_api_key("acme:acme-1", settings) is None
    m = load_model("acme:acme-1", settings)
    assert isinstance(m, ChatOpenAI) and "api.acme.test" in str(m.openai_api_base)
    assert context_window(m, settings, "acme:acme-1") == 64000
    assert catalog_pricing("acme:acme-1") == {"input": 1.0, "output": 2.0}

    monkeypatch.setenv("MINIMAX_API_KEY", "k")
    mm = load_model("minimax:MiniMax-M3", settings)
    assert isinstance(mm, ChatAnthropic)
    assert "minimax.io/anthropic" in str(mm.anthropic_api_url)


def test_recent_models(j4home: Path) -> None:
    from j4pro_code.catalog import recent_models, remember_model

    remember_model("a:1")
    remember_model("b:2")
    remember_model("a:1")
    assert recent_models() == ["a:1", "b:2"]
