"""UI-independent core: owns the agent, checkpointer, MCP and turns agent streams into events."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from j4pro_code.agent import build_agent
from j4pro_code.catalog import remember_model
from j4pro_code.config import HOME_DIR, Settings, load_settings
from j4pro_code.extensions import CustomCommand, Skill, load_commands, load_skills
from j4pro_code.mcp import MCPManager, load_mcp_config
from j4pro_code.session import SessionState, record_session


# ---- events -------------------------------------------------------------------------
@dataclass
class TextDelta:
    text: str


@dataclass
class ReasoningDelta:
    text: str


@dataclass
class ToolCallEvent:
    ns: tuple[str, ...]
    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResultEvent:
    ns: tuple[str, ...]
    id: str
    name: str
    content: str
    error: bool = False


Event = TextDelta | ReasoningDelta | ToolCallEvent | ToolResultEvent


class Engine:
    def __init__(self, settings: Settings, state: SessionState) -> None:
        self.settings = settings
        self.state = state
        self.agent: Any = None
        self.checkpointer: Any = None
        self.mcp = MCPManager(load_mcp_config(settings.mcp_files()))
        self.mcp_tools: list[Any] = []
        self.commands: dict[str, CustomCommand] = {}
        self.skills: dict[str, Skill] = {}
        self.first_message_recorded = False
        self._stack = AsyncExitStack()
        self.state.allow_commands = list(settings.get("permissions.allow_commands", []) or [])
        self.state.pricing = dict(settings.get("pricing", {}) or {})
        self.state.always_allowed |= set(settings.get("permissions.allow", []) or [])

    # ---- lifecycle ----------------------------------------------------------------
    async def start(self) -> None:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        self.reload_extensions()
        if self.mcp.servers:
            self.mcp_tools = await self.mcp.start()
        self.checkpointer = await self._stack.enter_async_context(
            AsyncSqliteSaver.from_conn_string(str(HOME_DIR / "sessions.db"))
        )

    async def close(self) -> None:
        await self.mcp.close()
        await self._stack.aclose()

    def reload_extensions(self) -> None:
        self.commands = load_commands(self.settings.command_dirs())
        self.skills = load_skills(self.settings.skill_dirs())

    def reload_settings(self) -> None:
        self.settings = load_settings(self.settings.cwd)
        self.state.allow_commands = list(self.settings.get("permissions.allow_commands", []) or [])
        self.state.pricing = dict(self.settings.get("pricing", {}) or {})
        self.reload_extensions()

    def rebuild(self) -> None:
        """(Re)create the agent for the current model. Raises ModelError."""
        self.agent, _ = build_agent(
            self.settings, self.state, extra_tools=self.mcp_tools, checkpointer=self.checkpointer
        )

    def switch_model(self, spec: str) -> None:
        previous = self.state.model
        self.state.model = spec
        try:
            self.rebuild()
        except Exception:
            self.state.model = previous
            raise
        remember_model(spec)

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.state.thread_id}, "recursion_limit": 500}

    # ---- turns --------------------------------------------------------------------
    async def stream(self, content: str, title: str | None = None) -> AsyncIterator[Event]:
        if not self.first_message_recorded:
            record_session(self.state, title or content)
            self.first_message_recorded = True
        try:
            async for ns, mode, data in self.agent.astream(
                {"messages": [HumanMessage(content=content)]},
                self.config,
                stream_mode=["messages", "updates"],
                subgraphs=True,
            ):
                if mode == "messages":
                    chunk, meta = data
                    if ns or not isinstance(chunk, (AIMessageChunk, AIMessage)):
                        continue
                    if (meta or {}).get("lc_source") == "summarization":
                        continue
                    for kind, text in iter_blocks(chunk):
                        yield TextDelta(text) if kind == "text" else ReasoningDelta(text)
                elif mode == "updates" and isinstance(data, dict):
                    for update in data.values():
                        for msg in update_messages(update):
                            if isinstance(msg, AIMessage):
                                if msg.usage_metadata:
                                    self.state.usage.add(dict(msg.usage_metadata))
                                for call in msg.tool_calls:
                                    yield ToolCallEvent(ns, call.get("id") or "", call["name"], call.get("args") or {})
                            elif isinstance(msg, ToolMessage):
                                text = msg.content if isinstance(msg.content, str) else blocks_text(msg.content)
                                yield ToolResultEvent(
                                    ns,
                                    msg.tool_call_id,
                                    msg.name or "",
                                    text,
                                    getattr(msg, "status", "") == "error",
                                )
        finally:
            self.state.turns += 1
            record_session(self.state)

    async def messages(self) -> list[Any]:
        snapshot = await self.agent.aget_state(self.config)
        return list((snapshot.values or {}).get("messages", [])) if snapshot else []

    async def todos(self) -> list[dict[str, Any]]:
        snapshot = await self.agent.aget_state(self.config)
        return list((snapshot.values or {}).get("todos") or []) if snapshot else []

    async def resume(self, thread_id: str) -> list[Any]:
        self.state.thread_id = thread_id
        self.first_message_recorded = True
        messages = await self.messages()
        last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage) and m.usage_metadata), None)
        if last_ai:
            meta = last_ai.usage_metadata or {}
            self.state.context_tokens = int(meta.get("input_tokens", 0)) + int(meta.get("output_tokens", 0))
        return messages

    def new_session(self) -> None:
        self.state.new_thread()
        self.first_message_recorded = False


# ---- helpers shared by both UIs -----------------------------------------------------
def iter_blocks(chunk: AIMessage) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    content = chunk.content
    if isinstance(content, str):
        if content:
            out.append(("text", content))
    else:
        for block in content:
            if isinstance(block, str):
                out.append(("text", block))
                continue
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and block.get("text"):
                out.append(("text", block["text"]))
            elif kind in ("thinking", "reasoning"):
                text = block.get("thinking") or block.get("reasoning") or ""
                if not text and isinstance(block.get("summary"), list):
                    text = "".join(s.get("text", "") for s in block["summary"] if isinstance(s, dict))
                if text:
                    out.append(("reasoning", text))
    reasoning = (chunk.additional_kwargs or {}).get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        out.append(("reasoning", reasoning))
    return out


def update_messages(update: Any) -> list[Any]:
    if not isinstance(update, dict):
        return []
    messages = update.get("messages")
    if messages is None:
        return []
    value = getattr(messages, "value", messages)  # unwrap Overwrite
    return value if isinstance(value, list) else [value]


def blocks_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) if isinstance(b, dict) else str(b) for b in content)
    return str(content)


def error_text(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return error_text(exc.exceptions[0])
    text = str(exc) or type(exc).__name__
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    lowered = text.lower()
    if status in (401, 403) or "authentication" in lowered or "api key" in lowered or "api_key" in lowered:
        return "Authentication failed: the API key is missing or invalid. Use /connect to set it."
    if status == 429 or "rate limit" in lowered:
        return "Rate limited by the provider. Wait a moment and try again."
    return text if len(text) < 800 else text[:800] + "…"
