"""Streaming renderer: markdown text, thinking, tool calls, results and todos."""

from __future__ import annotations

import difflib
import json
import time
from pathlib import Path
from typing import Any

from rich.console import Group, RenderableType
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.spinner import Spinner
from rich.syntax import Syntax
from rich.text import Text

from j4pro_code.session import SessionState
from j4pro_code.ui.theme import ACCENT, ACCENT_2, DIM, ERR, OK, console

TOOL_LABELS = {
    "read_file": "Read",
    "write_file": "Write",
    "edit_file": "Update",
    "delete": "Delete",
    "execute": "Bash",
    "grep": "Search",
    "glob": "Glob",
    "ls": "List",
    "task": "Agent",
    "web_search": "WebSearch",
    "web_fetch": "Fetch",
    "write_todos": "Todos",
    "exit_plan_mode": "Plan",
    "compact_conversation": "Compact",
}


def fmt_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def short_path(path: str, cwd: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(cwd))
    except (ValueError, OSError):
        return path


def tool_title(name: str, args: dict[str, Any], cwd: Path) -> Text:
    label = TOOL_LABELS.get(name, name)
    text = Text()
    text.append(label, style=f"bold {ACCENT_2}")
    detail = ""
    if "file_path" in args:
        detail = short_path(str(args["file_path"]), cwd)
        if name == "read_file" and args.get("offset"):
            detail += f":{args['offset']}"
    elif name == "execute":
        detail = str(args.get("command", ""))
    elif name in ("grep", "glob"):
        detail = str(args.get("pattern", ""))
        if args.get("path"):
            detail += f"  in {short_path(str(args['path']), cwd)}"
    elif name == "ls":
        detail = short_path(str(args.get("path", ".")), cwd)
    elif name == "task":
        detail = f"{args.get('subagent_type', '')}: {args.get('description', '')}"
    elif name == "web_search":
        detail = str(args.get("query", ""))
    elif name == "web_fetch":
        detail = str(args.get("url", ""))
    elif name in ("write_todos", "exit_plan_mode", "compact_conversation"):
        detail = ""
    else:
        detail = json.dumps(args, default=str, ensure_ascii=False)
    detail = " ".join(detail.split())
    if len(detail) > 140:
        detail = detail[:137] + "…"
    if detail:
        text.append("(", style=DIM)
        text.append(detail, style="#cbd5e1")
        text.append(")", style=DIM)
    return text


def render_todos(todos: list[dict[str, Any]]) -> Text:
    out = Text()
    for i, todo in enumerate(todos):
        status = todo.get("status", "pending")
        content = str(todo.get("content", ""))
        if status == "completed":
            out.append("  ☒ ", style=OK)
            out.append(content, style=f"strike {DIM}")
        elif status == "in_progress":
            out.append("  ◐ ", style=ACCENT)
            out.append(content, style="bold")
        else:
            out.append("  ☐ ", style=DIM)
            out.append(content)
        if i < len(todos) - 1:
            out.append("\n")
    return out


def edit_diff(args: dict[str, Any]) -> RenderableType:
    old = str(args.get("old_string", "")).splitlines()
    new = str(args.get("new_string", "")).splitlines()
    lines = list(difflib.unified_diff(old, new, lineterm="", n=2))[2:]
    text = Text()
    for line in lines[:80]:
        if line.startswith("+"):
            text.append(line + "\n", style=f"{OK} on #12261b")
        elif line.startswith("-"):
            text.append(line + "\n", style=f"{ERR} on #2a1416")
        elif line.startswith("@@"):
            text.append(line + "\n", style=DIM)
        else:
            text.append(line + "\n")
    if len(lines) > 80:
        text.append(f"… {len(lines) - 80} more diff lines\n", style=DIM)
    return text


def write_preview(args: dict[str, Any]) -> RenderableType:
    content = str(args.get("content", ""))
    lines = content.splitlines()
    shown = "\n".join(lines[:40])
    lexer = Syntax.guess_lexer(str(args.get("file_path", "")), code=shown)
    syntax = Syntax(shown, lexer, theme="monokai", line_numbers=True, word_wrap=False)
    if len(lines) > 40:
        return Group(syntax, Text(f"… {len(lines) - 40} more lines", style=DIM))
    return syntax


def result_preview(name: str, content: str, is_error: bool) -> Text:
    content = content.rstrip()
    lines = content.splitlines() or [""]
    style = ERR if is_error else DIM
    if name == "read_file" and not is_error:
        return Text(f"Read {len(lines)} lines", style=DIM)
    if name in ("write_file", "edit_file") and not is_error:
        return Text(lines[0][:160], style=DIM)
    if name == "write_todos" or name == "task":
        return Text("")
    max_lines = 4
    out = Text()
    for line in lines[:max_lines]:
        out.append((line[:200] + ("…" if len(line) > 200 else "")) + "\n", style=style)
    if len(lines) > max_lines:
        out.append(f"… +{len(lines) - max_lines} lines", style=DIM)
    return Text(out.plain.rstrip("\n"), style=style) if len(lines) <= max_lines else out


def _split_complete(buffer: str) -> int:
    """Index up to which markdown blocks are complete (blank line outside a fence)."""
    in_fence = False
    pos = 0
    split = 0
    for line in buffer.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            pos += len(line)
            if not in_fence:
                split = pos
            continue
        pos += len(line)
        if not in_fence and stripped == "" and line.endswith("\n"):
            split = pos
    return split


class StreamRenderer:
    """Turns agent stream events into terminal output."""

    def __init__(self, state: SessionState, show_thinking: bool = True) -> None:
        self.state = state
        self.show_thinking = show_thinking
        self.text = ""
        self.thinking = ""
        self.live: Live | None = None
        self.started = time.monotonic()
        self.out_tokens = 0
        self.status = "Thinking"
        self.spinner = Spinner("dots", style=ACCENT)
        self.pending_calls: dict[str, tuple[str, dict[str, Any], tuple[str, ...]]] = {}
        self.last_kind = "start"  # "text" | "tool" — used for spacing between sections

    # ---- live area ----------------------------------------------------------------
    def _live_renderable(self) -> RenderableType:
        parts: list[RenderableType] = []
        if self.thinking and self.show_thinking:
            tail = self.thinking[-600:]
            parts.append(Text("✻ " + " ".join(tail.split()), style="thinking", overflow="ellipsis"))
        if self.text:
            parts.append(Markdown(self.text))
        elapsed = int(time.monotonic() - self.started)
        status = Text.assemble(
            (f" {self.status}… ", f"bold {ACCENT}"),
            (f"({elapsed}s · ↓ {fmt_tokens(self.out_tokens)} tokens · ctrl+c to interrupt)", DIM),
        )
        self.spinner.text = status
        parts.append(self.spinner)
        return Group(*parts)

    def start(self) -> None:
        self.started = time.monotonic()
        self.live = Live(
            self._live_renderable(),
            console=console,
            refresh_per_second=12,
            transient=True,
            get_renderable=self._live_renderable,
        )
        self.live.start()

    def stop(self) -> None:
        self.flush(final=True)
        if self.live is not None:
            self.live.stop()
            self.live = None

    def pause(self) -> None:
        self.flush(final=True)
        if self.live is not None:
            self.live.stop()

    def resume(self) -> None:
        if self.live is not None:
            self.live.start()

    # ---- content ------------------------------------------------------------------
    def flush(self, final: bool = False) -> None:
        if self.thinking and final:
            if self.show_thinking:
                console.print(
                    Text("✻ " + self.thinking.strip()[:2000], style="thinking"), soft_wrap=True
                )
            self.thinking = ""
        if not self.text:
            return
        cut = len(self.text) if final else _split_complete(self.text)
        if cut <= 0:
            return
        block, self.text = self.text[:cut], self.text[cut:]
        if block.strip():
            console.print(Markdown(block.strip()))
            console.print()

    def on_text(self, delta: str) -> None:
        if self.thinking:
            self.flush(final=False)
            if self.show_thinking and self.thinking.strip():
                console.print(Text("✻ " + self.thinking.strip()[:2000], style="thinking"))
                console.print()
            self.thinking = ""
        if self.last_kind == "tool" and not self.text:
            console.print()
        self.last_kind = "text"
        self.text += delta
        self.status = "Writing"
        self.out_tokens += max(1, len(delta) // 4)
        if "\n\n" in delta or "```" in delta or len(self.text) > 1500:
            self.flush()

    def on_reasoning(self, delta: str) -> None:
        self.thinking += delta
        self.status = "Thinking"
        self.out_tokens += max(1, len(delta) // 4)

    def _prefix(self, ns: tuple[str, ...]) -> str:
        return "  │ " if ns else ""

    def on_tool_call(self, ns: tuple[str, ...], call: dict[str, Any]) -> None:
        self.flush(final=True)
        name, args = call.get("name", "?"), call.get("args") or {}
        self.last_kind = "tool"
        self.pending_calls[call.get("id") or ""] = (name, args, ns)
        prefix = self._prefix(ns)
        title = Text(prefix) + Text("● ", style=ACCENT) + tool_title(name, args, self.state.cwd)
        console.print(title, overflow="ellipsis", no_wrap=True)
        if name == "write_todos" and isinstance(args.get("todos"), list):
            console.print(render_todos(args["todos"]))
        self.status = TOOL_LABELS.get(name, name)

    def on_tool_result(self, ns: tuple[str, ...], msg: Any) -> None:
        name = getattr(msg, "name", "") or ""
        content = msg.content if isinstance(msg.content, str) else _blocks_text(msg.content)
        is_error = getattr(msg, "status", "") == "error" or content.startswith("Error")
        if name == "exit_plan_mode":
            return
        preview = result_preview(name, content, is_error)
        if not preview.plain.strip():
            return
        prefix = self._prefix(ns)
        lines = preview.split("\n")
        for i, line in enumerate(lines):
            lead = "  ⎿  " if i == 0 else "     "
            console.print(Text(prefix + lead, style=DIM) + line, overflow="ellipsis", no_wrap=True)
        self.status = "Thinking"


def _blocks_text(content: Any) -> str:
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text", "")))
            else:
                parts.append(str(block))
        return "\n".join(parts)
    return str(content)


def approval_panel(name: str, args: dict[str, Any], cwd: Path) -> RenderableType:
    title = tool_title(name, args, cwd)
    body: RenderableType
    if name == "edit_file":
        body = edit_diff(args)
    elif name == "write_file":
        body = write_preview(args)
    elif name == "execute":
        body = Syntax(str(args.get("command", "")), "bash", theme="monokai", word_wrap=True)
    else:
        body = Syntax(
            json.dumps(args, indent=2, default=str, ensure_ascii=False)[:3000],
            "json",
            theme="monokai",
            word_wrap=True,
        )
    return Panel(body, title=title, title_align="left", border_style=ACCENT, padding=(0, 1))


def plan_panel(plan: str) -> RenderableType:
    return Panel(
        Markdown(plan),
        title=Text("Plan", style="mode.plan"),
        title_align="left",
        border_style="#facc15",
        padding=(1, 2),
    )
