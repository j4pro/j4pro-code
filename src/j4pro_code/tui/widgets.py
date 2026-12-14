"""Widgets for the j4pro full-screen UI.

Layout: each request is a *turn* drawn on a vertical rail.

    ╭─ you                                              18:04
    │  add a test for parse()
    │  ◐ Read    src/parser.py                       120 lines
    │  ● Update  src/parser.py                          +3 −1
    │  Done. Added test_parse_empty.
    ╰─ ✓ 2 tools · 1 file · ↓1.2k · 6.8s

Animated pieces (the boot log, logo, spinners, shimmer, rail pulse) are redrawn by the
app's frame tick through their `tick(frame)` methods.
"""

from __future__ import annotations

import ast
import difflib
import json
import math
import re
import socket
import time
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Group, RenderableType
from rich.padding import Padding
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Markdown, Static, TextArea

from j4pro_code.tui.themes import KALI_STOPS, PLAN_STOPS, P
from j4pro_code.ui.render import TOOL_LABELS, fmt_tokens, short_path

LOGO = [
    "     ▀█ █ █ █▀█ █▀█ █▀█   █▀▀ █▀█ █▀▄ █▀▀",
    "      █ ▀▀█ █▀▀ █▀▄ █ █   █   █ █ █ █ █▀▀",
    "    ▀▀▀   ▀ ▀   ▀ ▀ ▀▀▀   ▀▀▀ ▀▀▀ ▀▀  ▀▀▀",
]
TAGLINE = "the terminal coding agent"
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
ORBIT = "◐◓◑◒"
VERBS = ["Thinking", "Reasoning", "Pondering", "Composing", "Weaving", "Tinkering",
         "Distilling", "Charting", "Brewing", "Synthesizing"]
TOOL_VERBS = {
    "read_file": "Reading", "write_file": "Writing", "edit_file": "Editing", "delete": "Deleting",
    "execute": "Running", "grep": "Searching", "glob": "Searching", "ls": "Exploring",
    "task": "Delegating", "web_search": "Browsing", "web_fetch": "Browsing",
    "write_todos": "Planning", "exit_plan_mode": "Planning", "compact_conversation": "Compacting",
}


# ================================================================ color helpers
def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def blend(a: str, b: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return f"#{round(ra + (rb - ra) * t):02x}{round(ga + (gb - ga) * t):02x}{round(ba + (bb - ba) * t):02x}"


def gradient(stops: tuple[str, ...] | list[str], x: float) -> str:
    """Color at x in [0, 1) on a cyclic gradient through `stops`."""
    x = x % 1.0
    n = len(stops)
    pos = x * n
    i = int(pos)
    return blend(stops[i % n], stops[(i + 1) % n], pos - i)


def shimmer(text: str, frame: int, base: str, high: str, *, bold: bool = False, band: float = 5.0) -> Text:
    """A highlight band sweeping left to right across `text`."""
    span = len(text) + band * 2
    center = (frame * 0.9) % (span + 12) - band
    out = Text()
    for i, ch in enumerate(text):
        k = max(0.0, 1.0 - abs(i - center) / band)
        style = blend(base, high, k * k * (3 - 2 * k))
        out.append(ch, style=f"bold {style}" if bold else style)
    return out


def pulse(frame: int, a: str, b: str, period: int = 24) -> str:
    return blend(a, b, (math.sin(frame / period * math.tau) + 1) / 2)


def linear(stops: tuple[str, ...] | list[str], x: float) -> str:
    """Color at x in [0, 1] on a non-cyclic gradient."""
    x = max(0.0, min(1.0, x))
    if len(stops) == 1:
        return stops[0]
    pos = x * (len(stops) - 1)
    i = min(int(pos), len(stops) - 2)
    return blend(stops[i], stops[i + 1], pos - i)


def grad_text(text: str, stops: tuple[str, ...] = KALI_STOPS, *, bold: bool = False,
              shift: float = 0.0) -> Text:
    """Text colored along a gradient; `shift` slides the gradient (cyclic) for animation."""
    out = Text()
    n = max(1, len(text) - 1)
    for i, ch in enumerate(text):
        x = i / n
        color = gradient(stops, x * 0.8 + shift) if shift else linear(stops, x)
        out.append(ch, style=f"bold {color}" if bold else color)
    return out


def grad_chip(label: str, stops: tuple[str, ...] = KALI_STOPS, shift: float = 0.0) -> Text:
    """A pill with a gradient background."""
    text = f" {label} "
    out = Text()
    n = max(1, len(text) - 1)
    for i, ch in enumerate(text):
        bg = gradient(stops, i / n * 0.7 + shift) if shift else linear(stops, i / n)
        out.append(ch, style=f"bold {P.on_primary} on {bg}")
    return out


def gauge(fraction: float, width: int = 10, stops: tuple[str, ...] | None = None) -> Text:
    fraction = max(0.0, min(1.0, fraction))
    filled = round(fraction * width)
    if stops is None:
        stops = (P.ok, P.primary) if fraction < 0.5 else (P.primary, P.warn) if fraction < 0.75 else (P.warn, P.err)
    out = Text()
    for i in range(width):
        if i < filled:
            out.append("▰", style=linear(stops, i / max(1, width - 1)))
        else:
            out.append("▱", style=P.border)
    return out


def chip(label: str, fg: str, bg: str) -> Text:
    return Text(f" {label} ", style=f"bold {fg} on {bg}")


TOOL_COLORS = {
    "read_file": "primary", "ls": "primary", "glob": "ok", "grep": "ok",
    "edit_file": "secondary", "write_file": "secondary", "delete": "err",
    "execute": "warn", "task": "accent", "web_search": "accent", "web_fetch": "accent",
    "write_todos": "orange", "exit_plan_mode": "orange", "compact_conversation": "muted",
}


def tool_color(name: str) -> str:
    return getattr(P, TOOL_COLORS.get(name, "primary"))


def two_columns(left: RenderableType, right: RenderableType) -> Table:
    grid = Table.grid(expand=True)
    grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
    grid.add_column(justify="right", no_wrap=True)
    grid.add_row(left, right)
    return grid


def key_hints(pairs: list[tuple[str, str]]) -> Text:
    out = Text()
    for i, (key, desc) in enumerate(pairs):
        if i:
            out.append("   ")
        out.append(key, style=f"bold {linear(KALI_STOPS, i / max(1, len(pairs) - 1))}")
        out.append(f" {desc}", style=P.faint)
    return out


# ================================================================ tool rendering
def tool_detail(name: str, args: dict[str, Any], cwd: Path) -> str:
    if "file_path" in args:
        detail = short_path(str(args["file_path"]), cwd)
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
    elif name in ("web_search", "web_fetch"):
        detail = str(args.get("query") or args.get("url") or "")
    elif name in ("write_todos", "exit_plan_mode", "compact_conversation"):
        detail = ""
    else:
        detail = json.dumps(args, default=str, ensure_ascii=False)
    detail = " ".join(detail.split())
    return detail[:137] + "…" if len(detail) > 140 else detail


def tool_title(name: str, args: dict[str, Any], cwd: Path) -> Text:
    """One-line title used by the approval dialog."""
    text = Text(TOOL_LABELS.get(name, name), style=f"bold {tool_color(name)}")
    detail = tool_detail(name, args, cwd)
    if detail:
        text.append("  " + detail, style=P.fg)
    return text


def edit_diff(args: dict[str, Any]) -> Text:
    old = str(args.get("old_string", "")).splitlines()
    new = str(args.get("new_string", "")).splitlines()
    lines = list(difflib.unified_diff(old, new, lineterm="", n=2))[2:]
    text = Text()
    for line in lines[:80]:
        if line.startswith("+"):
            text.append(line + "\n", style=f"{P.ok} on {P.diff_add_bg}")
        elif line.startswith("-"):
            text.append(line + "\n", style=f"{P.err} on {P.diff_del_bg}")
        elif line.startswith("@@"):
            text.append(line + "\n", style=P.faint)
        else:
            text.append(line + "\n", style=P.muted)
    if len(lines) > 80:
        text.append(f"… {len(lines) - 80} more diff lines\n", style=P.faint)
    text.rstrip()
    return text


def diff_counts(args: dict[str, Any]) -> tuple[int, int]:
    old = str(args.get("old_string", "")).splitlines()
    new = str(args.get("new_string", "")).splitlines()
    added = removed = 0
    for line in list(difflib.unified_diff(old, new, lineterm="", n=0))[2:]:
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def write_preview(args: dict[str, Any], limit: int = 40) -> Any:
    content = str(args.get("content", ""))
    lines = content.splitlines()
    shown = "\n".join(lines[:limit])
    lexer = Syntax.guess_lexer(str(args.get("file_path", "")), code=shown)
    syntax = Syntax(shown, lexer, theme=P.syntax, line_numbers=True, background_color=P.element)
    if len(lines) > limit:
        return Group(syntax, Text(f"… {len(lines) - limit} more lines", style=P.faint))
    return syntax


NOISE_DIRS = (".venv/", "venv/", "node_modules/", ".git/", "__pycache__/", ".pytest_cache/", ".mypy_cache/",
              ".ruff_cache/", "dist/", "build/", ".tox/")


def path_list(items: list[str], limit: int = 8) -> Text | None:
    """Compact, wrapped path list; dependency/cache folders are counted, not listed."""
    if not items:
        return None
    noise = [i for i in items if any(f"/{d}" in f"/{i}" for d in NOISE_DIRS)]
    shown = [i for i in items if i not in noise]
    text = Text()
    for i, item in enumerate(shown[:limit]):
        if i:
            text.append("   ")
        folder, _, name = item.rstrip("/").rpartition("/")
        if folder:
            text.append(folder + "/", style=P.faint)
        text.append(name + ("/" if item.endswith("/") else ""), style=P.muted)
    extra = []
    if len(shown) > limit:
        extra.append(f"+{len(shown) - limit} more")
    if noise:
        extra.append(f"{len(noise)} in .venv/caches hidden")
    if extra:
        text.append(("   " if shown else "") + " · ".join(extra), style=P.faint)
    return text


def todo_text(todos: list[dict[str, Any]]) -> Text:
    done = sum(1 for t in todos if t.get("status") == "completed")
    text = Text()
    text.append_text(gauge(done / max(1, len(todos)), 12, KALI_STOPS))
    text.append(f"  {done}/{len(todos)}\n", style=P.muted)
    for todo in todos:
        status = todo.get("status")
        content = str(todo.get("content", ""))
        if status == "completed":
            text.append("✓ ", style=P.ok)
            text.append(content + "\n", style=f"strike {P.faint}")
        elif status == "in_progress":
            text.append("◉ ", style=P.primary)
            text.append(content + "\n", style=f"bold {P.fg}")
        else:
            text.append("○ ", style=P.faint)
            text.append(content + "\n", style=P.muted)
    text.rstrip()
    return text


# ================================================================ welcome / boot
class Welcome(Static):
    """Animated splash: gradient logo, typed tagline, boot checklist, key chips."""

    def __init__(self, version: str) -> None:
        super().__init__("", id="welcome")
        self.version = version
        self.steps: dict[str, list[str]] = {}  # key -> [label, state, detail]
        self.frame = 0
        self.born = 0

    def step(self, key: str, label: str, state: str = "run", detail: str = "") -> None:
        """state: run | ok | warn | err | wait"""
        self.steps[key] = [label, state, detail]
        self.render_frame()

    def tick(self, frame: int) -> None:
        if not self.born:
            self.born = frame
        self.frame = frame - self.born
        self.render_frame()

    def render_frame(self) -> None:
        f = self.frame
        out = Text(justify="center")
        for y, line in enumerate(LOGO):
            for x, ch in enumerate(line):
                if ch == " ":
                    out.append(ch)
                    continue
                color = gradient(P.logo, x * 0.022 + y * 0.05 - f * 0.012)
                sheen = max(0.0, 1.0 - abs(x - y * 2 - ((f * 1.4) % 160 - 40)) / 4)
                out.append(ch, style=f"bold {blend(color, '#ffffff', sheen * 0.55)}")
            out.append("\n")

        typed = min(len(TAGLINE), f // 1)
        out.append("\n\n")
        out.append_text(grad_text(TAGLINE[:typed], KALI_STOPS, shift=f * 0.01 + 0.001))
        cursor_on = typed < len(TAGLINE) or (f // 8) % 2 == 0
        out.append("▌" if cursor_on else " ", style=P.primary)
        out.append(f"  v{self.version}", style=P.faint)
        out.append(" " * (len(TAGLINE) - typed) + "\n\n\n")  # pad after, so the line never shifts

        out.append_text(self._status(f))
        out.append("\n\n\n")
        hints = [("/", "commands"), ("@", "files"), ("!", "shell"), ("tab", "plan")]
        for i, (key, desc) in enumerate(hints):
            if i:
                out.append("     ")
            out.append(key, style=f"bold {P.primary}")
            out.append(f" {desc}", style=P.faint)
        self.update(out)

    def _status(self, f: int) -> Text:
        """While booting: the checklist. Once everything is up: one quiet `ready` line."""
        steps = list(self.steps.values())
        model_ok = self.steps.get("model", ["", ""])[1] == "ok"
        if model_ok and not any(state in ("run", "warn", "err") for _, state, _ in steps):
            line = Text("[✓] ", style=P.ok)
            line.append("ready", style=f"bold {P.fg}")
            model = self.steps.get("model")
            notes = self.steps.get("memory")
            details = [model[2] if model else ""]
            if notes and notes[1] == "ok":
                details.append(notes[2])
            details = [d for d in details if d]
            if details:
                line.append("   " + " · ".join(details), style=P.muted)
            line.truncate(78)
            return line
        width = 66
        out = Text()
        for label, state, detail in steps:
            line = Text()
            if state == "run":
                line.append(f"[{SPIN[f % len(SPIN)]}] ", style=gradient(KALI_STOPS, f * 0.02))
            elif state == "ok":
                line.append("[✓] ", style=P.ok)
            elif state == "warn":
                line.append("[!] ", style=P.warn)
            elif state == "err":
                line.append("[✗] ", style=P.err)
            else:
                line.append("[ ] ", style=P.faint)
            line.append(f"{label:<14}", style=f"bold {P.fg}" if state != "wait" else P.faint)
            if state == "run":
                line.append_text(shimmer(detail or "starting…", f, P.faint, gradient(KALI_STOPS, f * 0.02)))
            else:
                line.append(detail, style=P.muted if state != "err" else P.err)
            line.truncate(width)
            line.pad_right(width - len(line.plain))
            out.append_text(line)
            out.append("\n")
        out.rstrip()
        return out


# ================================================================ turn timeline
class TurnBlock(Vertical):
    """One request and everything the agent did for it, on a vertical rail."""

    count = 0

    def __init__(self, text: str, plan: bool = False, when: float | None = None) -> None:
        super().__init__(classes="turn plan" if plan else "turn")
        self.text = text
        self.plan = plan
        self.when = when if when is not None else time.time()
        self.started = time.monotonic()
        self.active = False
        self.tools = 0
        self.files: set[str] = set()
        self.edits: dict[str, tuple[int, int]] = {}
        self.writes: dict[str, int] = {}
        self.commands: list[tuple[str, int]] = []
        self.counts: dict[str, int] = {}
        self.errors = 0
        self.out_tokens = 0
        self.status_label = ""
        self.verb = VERBS[int(self.when) % len(VERBS)]
        TurnBlock.count += 1
        # each turn gets its own hue on the signature gradient
        self.hue = linear(PLAN_STOPS if plan else KALI_STOPS, ((TurnBlock.count - 1) * 0.27) % 1.0)
        self.idle_rail = blend(self.hue, P.bg, 0.55)
        self.cap = Static("", classes="turn-cap")
        self.rail = Vertical(classes="turn-rail")
        self.foot = Static("", classes="turn-foot")

    def compose(self) -> ComposeResult:
        yield self.cap
        with self.rail:
            yield Static(Text(self.text), classes="turn-user")
        yield self.foot

    def on_mount(self) -> None:
        self.rail.styles.border_left = ("solid", self.idle_rail)
        self._paint_cap(self.idle_rail)

    @property
    def mode_color(self) -> str:
        return P.warn if self.plan else P.primary

    def _paint_cap(self, rail: str) -> None:
        left = Text("╭─ ", style=rail)
        left.append("you", style=f"bold underline {self.hue}")
        left.append(" >", style=f"bold {P.fg}")
        if self.plan:
            left.append("  ")
            left.append_text(grad_chip("plan", PLAN_STOPS))
        right = Text(time.strftime("%H:%M", time.localtime(self.when)), style=P.faint)
        self.cap.update(two_columns(left, right))

    def start(self) -> None:
        self.active = True
        self.started = time.monotonic()
        self.add_class("active")

    def tick(self, frame: int, out_tokens: int, tool: str | None) -> None:
        if not self.active:
            return
        self.out_tokens = out_tokens
        stops = PLAN_STOPS if self.plan else KALI_STOPS
        rail = gradient(stops, frame / 90)
        self.rail.styles.border_left = ("solid", rail)
        self._paint_cap(rail)
        elapsed = time.monotonic() - self.started
        if tool:
            verb = TOOL_VERBS.get(tool, "Working")
        else:
            verb = VERBS[(VERBS.index(self.verb) + int(elapsed // 4)) % len(VERBS)]
        line = Text.assemble(("╰─ ", rail), (SPIN[frame % len(SPIN)] + " ", rail))
        line.append_text(shimmer(verb + "…", frame, rail, "#ffffff", bold=True))
        line.append(f"   {elapsed:.0f}s · ↓{fmt_tokens(out_tokens)}", style=P.muted)
        line.append("   esc to interrupt", style=P.faint)
        self.foot.update(line)

    def record(self, tool: ToolCall) -> None:
        """Remember a finished tool call for the end-of-task file list and the footer."""
        name, args = tool.name_, tool.args
        if tool.state == "error":
            self.errors += 1
            return
        path = short_path(str(args.get("file_path", "")), tool.cwd) if "file_path" in args else ""
        if name == "edit_file":
            added, removed = diff_counts(args)
            old = self.edits.get(path, (0, 0))
            self.edits[path] = (old[0] + added, old[1] + removed)
            self.files.add(path)
        elif name == "write_file":
            self.writes[path] = len(str(args.get("content", "")).splitlines())
            self.files.add(path)
        elif name == "execute":
            self.commands.append((" ".join(str(args.get("command", "")).split())[:80], tool.exit_code()))
        else:
            key = {"read_file": "read", "grep": "search", "glob": "search", "ls": "search",
                   "web_search": "web", "web_fetch": "web", "task": "task"}.get(name)
            if key:
                self.counts[key] = self.counts.get(key, 0) + 1

    def finish(self, status: str = "ok", out_tokens: int | None = None, elapsed: float | None = None) -> None:
        """status: ok | interrupted | error | resumed"""
        self.active = False
        self.remove_class("active")
        self.rail.styles.border_left = ("solid", self.idle_rail)
        self._paint_cap(self.idle_rail)
        if out_tokens is not None:
            self.out_tokens = out_tokens
        took = time.monotonic() - self.started if elapsed is None else elapsed
        line = Text("╰─ ", style=self.idle_rail)
        icon = {"ok": ("✓", P.ok), "resumed": ("✓", P.faint), "interrupted": ("■", P.warn),
                "error": ("✗", P.err)}[status]
        line.append(icon[0] + " ", style=icon[1])
        parts: list[str] = []
        if status == "interrupted":
            parts.append("interrupted")
        elif status == "error":
            parts.append("failed")
        if self.tools:
            parts.append(f"{self.tools} tool{'s' if self.tools != 1 else ''}")
        if self.files:
            parts.append(f"{len(self.files)} file{'s' if len(self.files) != 1 else ''} changed")
        if status != "resumed":
            if self.out_tokens:
                parts.append(f"↓{fmt_tokens(self.out_tokens)}")
            parts.append(f"{took:.1f}s")
        line.append(" · ".join(parts) or "done", style=P.muted if status == "ok" else icon[1])
        self.foot.update(line)


FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})")


def strip_empty_fences(text: str) -> str:
    """Drop code fences with nothing inside, and an opener left dangling at the very end:
    models sometimes emit them, and they render as a blank box."""
    lines = text.split("\n")
    keep = [True] * len(lines)
    i = 0
    while i < len(lines):
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        mark = m.group(1)
        j = i + 1
        while j < len(lines) and not (lines[j].strip().startswith(mark[0] * len(mark))
                                      and not lines[j].strip().strip(mark[0])):
            j += 1
        body = lines[i + 1:j]
        if not any(ln.strip() for ln in body):  # empty block, or an unclosed one with nothing after it
            for k in range(i, min(j + 1, len(lines))):
                keep[k] = False
        i = j + 1
    return "\n".join(ln for ln, k in zip(lines, keep) if k).rstrip()


class AssistantMessage(Markdown):
    def __init__(self, markdown: str = "") -> None:
        super().__init__(strip_empty_fences(markdown), classes="assistant-msg")

    def hide_empty_fences(self) -> None:
        for fence in self.query("MarkdownFence"):
            if not str(getattr(fence, "code", "")).strip():
                fence.display = False


def _gist(text: str, limit: int = 90) -> str:
    """First sentence of a block of text, trimmed to one line."""
    flat = " ".join(text.split())
    match = re.search(r"(.+?[.!?])(\s|$)", flat)
    gist = match.group(1) if match else flat
    return gist if len(gist) <= limit else gist[: limit - 1] + "…"


class Reasoning(Static):
    """Live thinking while it streams; folds to one line when done (click to expand)."""

    def __init__(self) -> None:
        super().__init__("", classes="reasoning")
        self.thought = ""
        self.started = time.monotonic()
        self.took = 0.0
        self.done = False
        self.expanded = False

    def add(self, text: str) -> None:
        self.thought += text
        lines = [ln for ln in self.thought.strip().splitlines() if ln.strip()]
        out = grad_text("∴ thinking…", KALI_STOPS, bold=True)
        out.append("\n" + "\n".join(lines[-5:]), style=f"italic {P.faint}")
        self.update(out)

    def collapse(self) -> None:
        if self.done:
            return
        self.done = True
        self.took = time.monotonic() - self.started
        self.render_folded()

    def render_folded(self) -> None:
        out = Text("∴ ", style=P.secondary)
        out.append(f"thought {self.took:.1f}s", style=P.faint)
        if self.expanded:
            out.append("  ▾\n", style=P.faint)
            out.append(self.thought.strip(), style=f"italic {P.faint}")
            self.add_class("expanded")
        else:
            gist = _gist(self.thought)
            if gist:
                out.append(f"  ·  {gist}", style=f"italic {P.faint}")
            out.append("  ▸", style=P.faint)
            self.remove_class("expanded")
        self.update(out)

    def on_click(self) -> None:
        if self.done:
            self.expanded = not self.expanded
            self.render_folded()


class StepNote(Static):
    """A short narration line between tool calls ("Checking the parser…")."""

    def __init__(self, text: str, color: str | None = None) -> None:
        out = Text("[*] ", style=f"bold {color or P.primary}")
        flat = " ".join(text.split())
        # `code` and **bold** spans, the two markdown bits models use in one-liners
        for i, part in enumerate(re.split(r"(`[^`]+`|\*\*[^*]+\*\*)", flat)):
            if i % 2 and part.startswith("`"):
                out.append(part[1:-1], style=f"{P.warn} on {P.element}")
            elif i % 2:
                out.append(part[2:-2], style=f"bold {P.fg}")
            else:
                out.append(part, style=P.muted)
        super().__init__(out, classes="step-note")


class ChangedFiles(Static):
    """End-of-task list of the files the turn touched, with per-file +/− counts."""

    SHOWN = 10

    def __init__(self, turn: TurnBlock) -> None:
        super().__init__(self._body(turn), classes="changed-files")

    @staticmethod
    def stats(turn: TurnBlock) -> dict[str, tuple[int, int]]:
        out = dict(turn.edits)
        for path, lines in turn.writes.items():
            added, removed = out.get(path, (0, 0))
            out[path] = (added + lines, removed) if path not in turn.edits else (added, removed)
        return out

    @classmethod
    def _body(cls, turn: TurnBlock) -> RenderableType:
        stats = cls.stats(turn)
        added = sum(a for a, _ in stats.values())
        removed = sum(r for _, r in stats.values())
        head = Text("Changed files: ", style=f"bold {P.fg}")
        head.append(str(len(stats)), style=f"bold {P.fg}")
        head.append(f"  +{added}", style=P.ok)
        head.append(f" −{removed}", style=P.err)

        table = Table(box=box.ROUNDED, show_header=False, show_lines=True, expand=True,
                      border_style=P.border, padding=(0, 1))
        table.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        for path, (a, r) in list(stats.items())[:cls.SHOWN]:
            folder, _, name = path.rpartition("/")
            label = Text(f"{folder}/" if folder else "", style=P.faint)
            label.append(name, style=f"bold {P.fg}")
            if path in turn.writes and path not in turn.edits:
                label.append("  new", style=P.secondary)
            counts = Text.assemble((f"+{a}", P.ok), " ", (f"−{r}", P.err)) if a or r else Text("")
            table.add_row(two_columns(label, counts))
        parts: list[RenderableType] = [head, Text(""), table]
        if len(stats) > cls.SHOWN:
            parts.append(Text(f"+{len(stats) - cls.SHOWN} more", style=P.faint))
        return Group(*parts)


NOTICE_ICONS = {"": ("›", "secondary"), "ok": ("✓", "ok"), "warn": ("!", "warn"), "error": ("✗", "err")}


class Notice(Static):
    def __init__(self, text: str | Text, kind: str = "") -> None:
        icon, color_name = NOTICE_ICONS.get(kind, NOTICE_ICONS[""])
        color = getattr(P, color_name)
        body = text if isinstance(text, Text) else Text(
            text, style=P.muted if kind in ("", "ok") else color)
        grid = Table.grid()
        grid.add_column(width=2, no_wrap=True)
        grid.add_column(ratio=1)
        grid.add_row(Text(icon, style=f"bold {color}"), body)
        super().__init__(grid, classes=f"notice {kind}".strip())


class NoticeMarkdown(Markdown):
    def __init__(self, markdown: str) -> None:
        super().__init__(markdown, classes="notice-md")


class ToolCall(Static):
    """One tool call: status glyph, label, detail, right-aligned summary, optional body."""

    def __init__(self, name: str, args: dict[str, Any], cwd: Path, sub: bool = False) -> None:
        super().__init__("", classes="tool sub" if sub else "tool")
        self.name_ = name
        self.args = args
        self.cwd = cwd
        self.state = "running"
        self.result = ""
        self.frame = 0
        self.refresh_view()

    @property
    def running(self) -> bool:
        return self.state == "running"

    def finish(self, content: str, error: bool) -> None:
        self.state = "error" if error else "done"
        self.result = content
        self.refresh_view()

    def items(self) -> list[str]:
        """Entries of an ls/glob/grep result (a Python list repr or one per line), cwd-relative."""
        raw = self.result.strip()
        values: list[str] | None = None
        if raw.startswith("["):
            try:
                parsed = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                parsed = None
            if isinstance(parsed, list):
                values = [str(v) for v in parsed]
        if values is None:
            values = [ln for ln in raw.splitlines() if ln.strip()]
            if len(values) == 1 and re.match(r"(?i)no (files|matches|results)\b", values[0]):
                values = []
        prefix = str(self.cwd).rstrip("/") + "/"
        return [v.replace(prefix, "") for v in values]

    def exit_code(self) -> int:
        match = re.search(r"exit code (\d+)", self.result)
        return int(match.group(1)) if match else 0

    def tick(self, frame: int) -> None:
        if self.running:
            self.frame = frame
            self.refresh_view()

    def _summary(self) -> Text:
        if self.state == "running":
            return Text("")
        if self.state == "error":
            return Text("failed", style=P.err)
        lines = [ln for ln in self.result.splitlines() if ln.strip()]
        name = self.name_
        if name == "edit_file":
            added, removed = diff_counts(self.args)
            return Text.assemble((f"+{added}", P.ok), " ", (f"−{removed}", P.err))
        if name == "write_file":
            return Text(f"{len(str(self.args.get('content', '')).splitlines())} lines", style=P.faint)
        if name == "read_file":
            return Text(f"{len(lines)} lines", style=P.faint)
        if name == "execute":
            code = self.exit_code()
            return Text(f"exit {code}", style=P.faint if code == 0 else P.err)
        if name in ("grep", "glob", "ls"):
            n = len(self.items())
            noun = {"ls": "item", "glob": "file", "grep": "match"}[name]
            plural = "es" if noun == "match" else "s"
            return Text(f"{n} {noun}{plural if n != 1 else ''}", style=P.faint)
        if name == "web_fetch":
            return Text(f"{fmt_tokens(len(self.result))} chars", style=P.faint)
        if name == "write_todos" and isinstance(self.args.get("todos"), list):
            todos = self.args["todos"]
            done = sum(1 for t in todos if t.get("status") == "completed")
            return Text(f"{done}/{len(todos)}", style=P.faint)
        return Text("done", style=P.faint)

    def _body(self) -> RenderableType | None:
        name = self.name_
        if self.state == "error":
            return Text(self.result.strip()[:300], style=P.err)
        if name == "edit_file":
            return edit_diff(self.args)
        if name == "write_todos" and isinstance(self.args.get("todos"), list):
            return todo_text(self.args["todos"])
        if name == "write_file" and self.state == "done":
            return write_preview(self.args, limit=8)
        if self.state == "done" and name in ("ls", "glob"):
            return path_list(self.items())
        if self.state == "done" and name == "grep":
            items = self.items()
            if not items:
                return None
            text = Text()
            for line in items[:4]:
                text.append(line[:160] + "\n", style=P.muted)
            if len(items) > 4:
                text.append(f"… +{len(items) - 4} more", style=P.faint)
            text.rstrip()
            return text
        if self.state == "done" and name in ("execute", "web_search"):
            result = self.result.replace(str(self.cwd) + "/", "")
            lines = [ln for ln in result.rstrip().splitlines()
                     if ln.strip() and not ln.startswith("[Command succeeded")]
            if not lines:
                return None
            text = Text()
            for line in lines[:4]:
                text.append(line[:200] + "\n", style=P.muted)
            if len(lines) > 4:
                text.append(f"… +{len(lines) - 4} lines", style=P.faint)
            text.rstrip()
            return text
        return None

    def refresh_view(self) -> None:
        if self.state == "running":
            glyph = Text(ORBIT[(self.frame // 2) % len(ORBIT)], style=gradient(KALI_STOPS, self.frame / 40))
        elif self.state == "done":
            glyph = Text("●", style=P.ok)
        else:
            glyph = Text("●", style=P.err)
        label = TOOL_LABELS.get(self.name_, self.name_)
        left = Text.assemble(glyph, " ", (f"{label:<7}", f"bold {tool_color(self.name_)}"))
        detail = tool_detail(self.name_, self.args, self.cwd)
        if detail:
            left.append(" " + detail, style=P.fg if self.state != "running" else P.muted)
        parts: list[RenderableType] = [two_columns(left, self._summary())]
        body = self._body()
        if body is not None:
            parts.append(Padding(body, (0, 0, 0, 2)))
        # rows with a body (diffs, output) get breathing room; bare rows stack tightly
        self.set_class(body is not None, "block")
        self.update(Group(*parts))


# ================================================================ prompt
class PromptInput(TextArea):
    """Multi-line prompt: enter submits, shift+enter / ctrl+j inserts a newline."""

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    class SlashKey(Message):
        """Up/down/enter forwarded to the slash-command menu."""

        def __init__(self, key: str) -> None:
            super().__init__()
            self.key = key

    def __init__(self) -> None:
        super().__init__(
            "",
            id="prompt",
            soft_wrap=True,
            show_line_numbers=False,
            tab_behavior="focus",
            compact=True,
            highlight_cursor_line=False,
        )
        self.menu_open = False
        self.past_inputs: list[str] = []
        self.input_index = 0

    async def _on_key(self, event: events.Key) -> None:
        if self.menu_open and event.key in ("up", "down", "enter"):
            event.prevent_default()
            event.stop()
            self.post_message(self.SlashKey(event.key))
            return
        if event.key == "enter":
            event.prevent_default()
            event.stop()
            text = self.text.strip()
            if text:
                self.past_inputs.append(text)
                self.input_index = len(self.past_inputs)
                self.post_message(self.Submitted(text))
            return
        if event.key in ("shift+enter", "ctrl+j"):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        if event.key in ("up", "down") and self.past_inputs and "\n" not in self.text:
            event.prevent_default()
            event.stop()
            step = -1 if event.key == "up" else 1
            self.input_index = max(0, min(len(self.past_inputs), self.input_index + step))
            value = self.past_inputs[self.input_index] if self.input_index < len(self.past_inputs) else ""
            self.load_text(value)
            self.move_cursor(self.document.end)
            return
        await super()._on_key(event)


# ================================================================ chrome
def path_segment(cwd: Path, max_parents: int = 1) -> Text:
    """`[~/…/python/demo-app]`, the bracketed path of a Kali prompt; the folder name stands out."""
    home = Path.home()
    try:
        rel = cwd.relative_to(home)
        parts = ["~", *rel.parts]
    except ValueError:
        parts = list(cwd.parts)
    name = parts[-1] if parts else str(cwd)
    parents = parts[:-1]
    if len(parents) > max_parents + 1:
        parents = [parents[0], "…", *parents[-max_parents:]]
    out = Text("[", style=f"bold {P.primary}")
    for part in parents:
        part = part.rstrip("/")
        if len(part) > 14:
            part = part[:13] + "…"
        out.append(part, style=P.muted)
        out.append("/", style=P.faint)
    out.append(name, style=f"bold {P.fg}")
    out.append("]", style=f"bold {P.primary}")
    return out


def git_segment(git: dict[str, Any], line: str | None = None) -> Text:
    """`─(⎇ main ● 3 ↑1)` (dirty) or `─(⎇ main ✓)` (clean)."""
    if not git.get("branch"):
        return Text("")
    line = line or P.primary
    out = Text("─(", style=f"bold {line}")
    out.append("⎇ ", style=P.accent)
    out.append(git["branch"], style=f"bold {P.fg}")
    changes = git.get("changes", 0)
    if changes:
        out.append(f" ● {changes}", style=P.warn)
    else:
        out.append(" ✓", style=P.ok)
    if git.get("ahead"):
        out.append(f" ↑{git['ahead']}", style=P.primary)
    if git.get("behind"):
        out.append(f" ↓{git['behind']}", style=P.orange)
    out.append(")", style=f"bold {line}")
    return out


HOST = socket.gethostname().split(".")[0].lower() or "kali"


def header_bar(*, cwd: Path, git: dict[str, Any], state: Any, model: str, frame: int, working: bool,
               stats: bool = True, show_model: bool = True) -> Table:
    """A Kali-style prompt line: `┌──(j4pro㉿host)-[~/…/project]─(⎇ main ● 3)`."""
    line = gradient(KALI_STOPS, frame / 40) if working else P.primary  # the frame glows while working
    left = Text("┌──(", style=f"bold {line}")
    left.append("j4pro", style=f"bold {P.accent}")
    left.append("㉿", style=f"bold {line}")
    left.append(HOST, style=f"bold {P.secondary}")
    left.append(")-", style=f"bold {line}")
    left.append_text(path_segment(cwd))
    left.append_text(git_segment(git, line))
    right = Text()
    if state.yolo:
        right.append("⚡ yolo   ", style=f"bold {P.err}")
    if stats:  # the sidebar shows these when it is open
        right.append("ctx ", style=P.faint)
        right.append_text(gauge(state.context_fraction, 10))
        right.append(f" {state.context_fraction:.0%}", style=P.muted)
        cost = state.cost()
        if cost is not None:
            right.append(f"   ${cost:.4f}", style=P.muted)
    if show_model:  # the sidebar's session card names the model when it is open
        right.append("   ◇ ", style=P.accent)
        right.append(model, style=f"bold {P.secondary}")
    return two_columns(left, right)


def plan_strip(todos: list[dict[str, Any]]) -> Text | None:
    if not todos:
        return None
    done = sum(1 for t in todos if t.get("status") == "completed")
    if done == len(todos):
        return None
    current = next((t for t in todos if t.get("status") == "in_progress"), None)
    text = grad_text("◆ plan  ", PLAN_STOPS, bold=True)
    text.append_text(gauge(done / len(todos), 16, KALI_STOPS))
    text.append(f"  {done}/{len(todos)}", style=P.muted)
    if current:
        text.append(f"   {current.get('content', '')}", style=P.fg)
    return text


def session_info(
    *,
    title: str,
    state: Any,
    todos: list[dict[str, Any]],
    modified: list[str],
    mcp: list[tuple[str, bool, int]],
    model_name: str,
    provider_name: str,
) -> Text:
    t = Text()

    def head(label: str) -> None:
        t.append(f"\n{label.upper()}\n", style=f"bold {P.secondary}")

    t.append(title[:70] + "\n", style=f"bold {P.fg}")
    head("model")
    t.append(model_name, style=P.fg)
    t.append(f"  {provider_name}\n", style=P.muted)
    head("context")
    t.append_text(gauge(state.context_fraction, 30))
    t.append(f"  {fmt_tokens(state.context_tokens)} / {fmt_tokens(state.context_window)}"
             f"  ({state.context_fraction:.0%})\n", style=P.muted)
    u = state.usage
    t.append(f"↑ {fmt_tokens(u.input_tokens)}  ↓ {fmt_tokens(u.output_tokens)}", style=P.muted)
    if u.cache_read:
        t.append(f"  ⚡ {fmt_tokens(u.cache_read)} cached", style=P.muted)
    cost = state.cost()
    t.append(f"   ${cost:.4f}\n" if cost is not None else "\n", style=P.muted)
    if todos:
        head("plan")
        t.append_text(todo_text(todos))
        t.append("\n")
    if modified:
        head("modified files")
        for path in modified[-12:]:
            t.append(f"{path}\n", style=P.muted)
    if mcp:
        head("mcp")
        for name, ok, count in mcp:
            t.append("● ", style=P.ok if ok else P.err)
            t.append(name, style=P.fg)
            t.append(f"  {count} tools\n" if ok else "  failed\n", style=P.muted)
    t.rstrip()
    return t


def relpath(path: str, cwd: Path) -> str:
    return short_path(path, cwd)
