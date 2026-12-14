"""j4pro middleware: plan/build mode enforcement, approvals and usage tracking."""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Awaitable, Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

from j4pro_code.session import SessionState

# Tools that change the filesystem or run code.
WRITE_TOOLS = {"write_file", "edit_file", "delete"}
SHELL_TOOLS = {"execute"}
# Tools that never need approval.
SAFE_TOOLS = {
    "ls", "read_file", "glob", "grep", "write_todos", "task", "web_search", "web_fetch",
    "exit_plan_mode", "compact_conversation",
}
SKILL_TOOL_PREFIXES = ("load_skill", "read_skill", "skill")

PLAN_MODE_PROMPT = """\
<plan-mode>
You are in PLAN MODE. You must not change anything: no file writes or edits, no
state-changing shell commands. Use read-only tools (ls, read_file, glob, grep, web,
read-only shell commands, the task tool for research) to understand the problem.
When you have a concrete plan, call `exit_plan_mode` with the plan in markdown.
If the user only asked a question, just answer it — no plan needed.
</plan-mode>"""

_UNSAFE_SHELL = re.compile(r"(>|<|;|&&|\|\||`|\$\(|\bsudo\b|\brm\b|\bmv\b|\bcp\b|\btee\b)")


def is_readonly_command(command: str, allowed_prefixes: list[str]) -> bool:
    """True if every pipeline segment starts with an allow-listed read-only prefix."""
    if _UNSAFE_SHELL.search(command):
        return False
    for segment in command.split("|"):
        segment = segment.strip()
        if not segment:
            return False
        try:
            words = shlex.split(segment)
        except ValueError:
            return False
        joined = " ".join(words)
        if not any(joined == p or joined.startswith(p + " ") for p in allowed_prefixes):
            return False
    return True


def describe_call(name: str, args: dict[str, Any]) -> str:
    """One-line human summary of a tool call."""
    if name == "execute":
        return f"$ {args.get('command', '')}"
    for key in ("file_path", "path", "pattern", "url", "query", "description"):
        if key in args:
            return f"{name}({str(args[key])[:120]})"
    compact = json.dumps(args, default=str)
    return f"{name}({compact[:120]})"


def _denied(request: ToolCallRequest, text: str) -> ToolMessage:
    call = request.tool_call
    return ToolMessage(content=text, tool_call_id=call["id"], name=call["name"], status="error")


class J4ProMiddleware(AgentMiddleware):
    """Enforces the session mode and asks the user before side-effecting tools run."""

    name = "J4ProMiddleware"

    def __init__(
        self, state: SessionState, deny: list[str] | None = None, *, track_context: bool = True
    ) -> None:
        super().__init__()
        self.state = state
        self.deny = set(deny or [])
        self.track_context = track_context

    # ---- model calls: hide write tools in plan mode, inject the plan-mode prompt ----
    def _prepare(self, request: ModelRequest) -> ModelRequest:
        tools = request.tools
        hidden = set(self.deny)
        if self.state.mode == "plan":
            hidden |= WRITE_TOOLS
        else:
            hidden.add("exit_plan_mode")
        tools = [t for t in tools if _tool_name(t) not in hidden]
        overrides: dict[str, Any] = {"tools": tools}
        if self.state.mode == "plan":
            sys_msg = request.system_message
            base = sys_msg.content if sys_msg is not None else ""
            if isinstance(base, str):
                overrides["system_message"] = SystemMessage(content=f"{base}\n\n{PLAN_MODE_PROMPT}")
            else:
                overrides["system_message"] = SystemMessage(
                    content=[*base, {"type": "text", "text": PLAN_MODE_PROMPT}]
                )
        return request.override(**overrides)

    def wrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]
    ) -> ModelResponse:
        response = handler(self._prepare(request))
        self._track(response)
        return response

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        response = await handler(self._prepare(request))
        self._track(response)
        return response

    def _track(self, response: Any) -> None:
        if not self.track_context:
            return
        messages = getattr(response, "result", None) or []
        for msg in messages:
            if isinstance(msg, AIMessage) and msg.usage_metadata:
                meta = dict(msg.usage_metadata)
                self.state.context_tokens = int(meta.get("input_tokens") or 0) + int(
                    meta.get("output_tokens") or 0
                )

    # ---- tool calls: permissions -------------------------------------------------
    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command]],
    ) -> ToolMessage | Command:
        verdict = await self._check(request)
        if verdict is not None:
            return verdict
        return await handler(request)

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command],
    ) -> ToolMessage | Command:
        # Sync path (not used by the REPL): no interactive approvals possible.
        name = request.tool_call["name"]
        if name in self.deny or (self.state.mode == "plan" and name in WRITE_TOOLS):
            return _denied(request, f"Tool '{name}' is not allowed right now.")
        return handler(request)

    async def _check(self, request: ToolCallRequest) -> ToolMessage | None:
        state = self.state
        call = request.tool_call
        name, args = call["name"], call.get("args") or {}

        if name in self.deny or name in state.denied:
            return _denied(request, f"Tool '{name}' is denied by the user's settings.")
        if name in SAFE_TOOLS or name.startswith(SKILL_TOOL_PREFIXES):
            return None

        if state.mode == "plan":
            if name in WRITE_TOOLS:
                return _denied(request, "Plan mode: file changes are not allowed. Call exit_plan_mode first.")
            if name in SHELL_TOOLS and not is_readonly_command(
                str(args.get("command", "")), state.allow_commands
            ):
                return _denied(
                    request,
                    "Plan mode: only read-only shell commands are allowed. "
                    "Put this step in your plan instead.",
                )
            if name in SHELL_TOOLS:
                return None

        if state.yolo or name in state.always_allowed or name in state.session_allowed:
            return None
        if name in SHELL_TOOLS and is_readonly_command(str(args.get("command", "")), state.allow_commands):
            return None
        if state.approve is None:
            return None

        decision, feedback = await state.approve(name, args, describe_call(name, args))
        if decision == "deny":
            msg = "The user rejected this tool call."
            if feedback:
                msg += f" User says: {feedback}"
            else:
                msg += " Do not retry it; ask the user how to proceed if unsure."
            return _denied(request, msg)
        if decision == "session":
            state.session_allowed.add(name)
        elif decision == "always":
            state.always_allowed.add(name)
        return None


def _tool_name(tool: Any) -> str:
    if isinstance(tool, dict):
        return str(tool.get("name") or tool.get("function", {}).get("name", ""))
    return str(getattr(tool, "name", ""))
