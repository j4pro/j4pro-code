from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class ScriptedModel(BaseChatModel):
    """Chat model that replays scripted AIMessages and records what it was sent."""

    responses: list[AIMessage] = Field(default_factory=list)
    seen_tools: list[list[str]] = Field(default_factory=list)
    seen_messages: list[list[BaseMessage]] = Field(default_factory=list)
    bound: list[str] = Field(default_factory=list)
    profile: dict[str, Any] | None = Field(
        default_factory=lambda: {"max_input_tokens": 100_000, "tool_calling": True}
    )

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Any:
        names = []
        for t in tools:
            names.append(t["name"] if isinstance(t, dict) and "name" in t else getattr(t, "name", str(t)))
        clone = self.model_copy()
        clone.responses = self.responses  # share the script
        clone.seen_tools = self.seen_tools
        clone.seen_messages = self.seen_messages
        clone.bound = names
        return clone

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen_tools.append(list(self.bound))
        self.seen_messages.append(list(messages))
        msg = self.responses.pop(0) if self.responses else AIMessage(content="done")
        msg = msg.model_copy()
        msg.usage_metadata = {"input_tokens": 1000, "output_tokens": 50, "total_tokens": 1050}
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.fixture
def j4home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("J4PRO_HOME", str(home))
    monkeypatch.setenv("J4PRO_OFFLINE", "1")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")  # never reach a real ollama
    import importlib

    import j4pro_code.catalog as catalog
    import j4pro_code.config as config
    import j4pro_code.session as session

    importlib.reload(config)
    importlib.reload(session)
    importlib.reload(catalog)
    config.ensure_home()
    return home


@pytest.fixture
def project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "hello.txt").write_text("hello world\n")
    old = Path.cwd()
    os.chdir(proj)
    yield proj
    os.chdir(old)
