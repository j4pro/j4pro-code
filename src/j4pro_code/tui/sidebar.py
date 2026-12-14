"""Right sidebar: a live dashboard of cards (session, context, activity, plan, files, MCP, tips).

The app owns the data and calls `Sidebar.refresh_cards(data, frame)`; animated parts
(the activity spinner, the working gauge sheen) are redrawn on the app's frame tick.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from rich.console import Group, RenderableType
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from j4pro_code.tui.themes import KALI_STOPS, PLAN_STOPS, P
from j4pro_code.tui.widgets import (
    ORBIT,
    SPIN,
    TOOL_VERBS,
    gradient,
    grad_text,
    linear,
    shimmer,
    tool_color,
    two_columns,
)
from j4pro_code.ui.render import TOOL_LABELS, fmt_tokens

SPARK = "▁▂▃▄▅▆▇█"
TIPS = [
    ("tab", "switch between build and plan mode"),
    ("!cmd", "run a shell command; its output joins your next message"),
    ("@path", "mention a file to pull it into context"),
    ("/compact", "summarize the session to free context"),
    ("ctrl+o", "switch models from any connected provider"),
    ("/init", "write a J4PRO.md the agent reads every session"),
    ("ctrl+s", "resume an earlier session in this folder"),
    ("esc", "interrupt the agent mid-turn"),
    ("shift+enter", "add a new line to your prompt"),
    ("/yolo", "auto-approve every tool (careful)"),
]


@dataclass
class Activity:
    name: str
    detail: str
    started: float = field(default_factory=time.monotonic)
    state: str = "running"  # running | done | error
    took: float = 0.0


@dataclass
class SidebarData:
    title: str = "New session"
    model: str = ""
    provider: str = ""
    mode: str = "build"
    yolo: bool = False
    session_started: float = field(default_factory=time.monotonic)
    turns: int = 0
    working: bool = False
    turn_started: float = 0.0
    current_tool: str | None = None
    context_tokens: int = 0
    context_window: int = 0
    compact_at: float = 0.75
    context_history: list[int] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cost: float | None = None
    activity: list[Activity] = field(default_factory=list)
    todos: list[dict[str, Any]] = field(default_factory=list)
    files: dict[str, tuple[int, int]] = field(default_factory=dict)  # path -> (+, −)
    mcp: list[tuple[str, bool, int]] = field(default_factory=list)


def _fit(text: str, width: int) -> str:
    return text if len(text) <= width else text[: max(1, width - 1)] + "…"


def _ago(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


def sparkline(values: list[int], width: int) -> Text:
    values = values[-width:]
    if not values:
        return Text("")
    top = max(values) or 1
    out = Text()
    for i, v in enumerate(values):
        level = min(len(SPARK) - 1, round(v / top * (len(SPARK) - 1)))
        out.append(SPARK[level], style=linear(KALI_STOPS, i / max(1, len(values) - 1)))
    return out


def context_gauge(fraction: float, compact_at: float, width: int, frame: int, working: bool) -> Text:
    """A slim gradient bar; the cell where auto-compaction triggers is marked in amber."""
    filled = round(max(0.0, min(1.0, fraction)) * width)
    marker = min(width - 1, round(compact_at * width))
    out = Text()
    for i in range(width):
        if i < filled:
            color = linear(KALI_STOPS if fraction < compact_at else PLAN_STOPS, i / max(1, width - 1))
            if working:  # a sheen slides along the filled part while the agent works
                sheen = max(0.0, 1.0 - abs(i - (frame * 0.6) % (filled + 8)) / 3)
                color = gradient((color, "#ffffff"), sheen * 0.45) if sheen else color
            out.append("━", style=color)
        elif i == marker:
            out.append("╋", style=P.warn)
        else:
            out.append("━", style=P.side_border)
    return out


def gauge_scale(compact_at: float, width: int, window: str) -> Text:
    """`0 ····· compact 75% ╵ ··· 1.0M`: a scale under the gauge, the tick right below the mark."""
    marker = min(width - 1, round(compact_at * width))
    label = f"compact {compact_at:.0%} "
    out = Text("0", style=P.faint)
    if marker - len(label) > 2:
        out.append(" " * (marker - len(label) - 1))
        out.append(label, style=P.faint)
    else:
        out.append(" " * (marker - 1))
    out.append("╵", style=P.warn)
    out.append(" " * max(1, width - marker - 1 - len(window)))
    out.append(window, style=P.faint)
    return out


def stat_grid(pairs: list[tuple[str, Text]]) -> Table:
    """Two label/value pairs per row: labels faint, values bold."""
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in range(2):
        grid.add_column(no_wrap=True)
        grid.add_column(no_wrap=True, ratio=1)
    for i in range(0, len(pairs), 2):
        row: list[Text] = []
        for label, value in pairs[i:i + 2]:
            row += [Text(label, style=P.faint), value]
        grid.add_row(*row)
    return grid


def money(cost: float) -> str:
    return "$0.00" if not cost else f"${cost:.4f}" if cost < 1 else f"${cost:.2f}"


CARD_TITLE_COLORS = {
    "session": P.primary, "context": P.secondary, "activity": P.warn, "plan": P.orange,
    "files": P.accent, "mcp": P.ok, "tips": P.muted,
}


class Card(Static):
    """A borderless card: the title is the first line, set on its own tinted surface."""

    def __init__(self, key: str, title: str) -> None:
        super().__init__("", classes=f"card card-{key}")
        self.title = Text(title, style=f"bold {CARD_TITLE_COLORS.get(key, P.primary)}")

    def set_body(self, body) -> None:
        self.update(Group(self.title, Text(""), body))


class Sidebar(VerticalScroll):
    """Stack of cards; empty cards are hidden."""

    CARDS = [
        ("session", "◆ session"),
        ("context", "◔ context"),
        ("activity", "⚡ activity"),
        ("plan", "◇ plan"),
        ("files", "✎ files"),
        ("mcp", "⧉ mcp"),
        ("tips", "✦ tip"),
    ]

    def __init__(self) -> None:
        super().__init__(id="sidebar")
        self.cards = {key: Card(key, title) for key, title in self.CARDS}

    def compose(self) -> ComposeResult:
        yield from self.cards.values()

    @property
    def inner(self) -> int:
        return max(20, self.size.width - 6)

    def refresh_cards(self, d: SidebarData, frame: int) -> None:
        w = self.inner
        renders = {
            "session": self.card_session(d, w),
            "context": self.card_context(d, w, frame),
            "activity": self.card_activity(d, w, frame),
            "plan": self.card_plan(d, w),
            "files": self.card_files(d, w),
            "mcp": self.card_mcp(d, w),
            "tips": self.card_tips(d, w, frame),
        }
        for key, body in renders.items():
            card = self.cards[key]
            card.display = body is not None
            if body is not None:
                card.set_body(body)

    # ------------------------------------------------------------------ cards
    def card_session(self, d: SidebarData, w: int) -> Text:
        t = Text()
        t.append(_fit(d.title, w * 2) + "\n", style=f"bold {P.fg}")
        t.append_text(grad_text(_fit(d.model, w), KALI_STOPS, bold=True))
        t.append("\n" + _fit(d.provider, w - 12), style=P.muted)
        mode_color = P.warn if d.mode == "plan" else P.primary
        t.append(f"  · {d.mode}", style=f"bold {mode_color}")
        if d.yolo:
            t.append(" · yolo", style=f"bold {P.err}")
        elapsed = _ago(time.monotonic() - d.session_started)
        t.append(f"\n⏱ {elapsed}  ·  {d.turns} turn{'s' if d.turns != 1 else ''}", style=P.faint)
        return t

    def card_context(self, d: SidebarData, w: int, frame: int) -> Group:
        fraction = d.context_tokens / max(1, d.context_window) if d.context_window else 0.0
        hot = fraction >= d.compact_at
        head = Text(f"{fraction:.0%}", style=f"bold {P.warn if hot else P.secondary}")
        head.append(" used", style=P.muted)
        used = Text(fmt_tokens(d.context_tokens), style=f"bold {P.fg}")
        used.append(f" / {fmt_tokens(d.context_window)}", style=P.muted)
        parts: list[RenderableType] = [
            two_columns(head, used),
            context_gauge(fraction, d.compact_at, w, frame, d.working),
            gauge_scale(d.compact_at, w, fmt_tokens(d.context_window)),
        ]
        if len(d.context_history) >= 2:
            trend = sparkline(d.context_history, w - 7)
            trend.append("  trend", style=P.faint)
            parts.append(trend)
        pairs = [
            ("in", Text(f"↑ {fmt_tokens(d.input_tokens)}", style=f"bold {P.fg}")),
            ("out", Text(f"↓ {fmt_tokens(d.output_tokens)}", style=f"bold {P.fg}")),
        ]
        if d.cache_read:
            pairs.append(("cache", Text(f"⚡ {fmt_tokens(d.cache_read)}", style=f"bold {P.ok}")))
        if d.cost is not None:
            pairs.append(("cost", Text(money(d.cost), style=f"bold {P.ok if d.cost else P.fg}")))
        parts += [Text(""), stat_grid(pairs)]
        return Group(*parts)

    def card_activity(self, d: SidebarData, w: int, frame: int) -> Text | None:
        if not d.working and not d.activity:
            return None
        t = Text()
        if d.working:
            color = gradient(KALI_STOPS, frame / 60)
            verb = TOOL_VERBS.get(d.current_tool or "", "Thinking")
            t.append(SPIN[frame % len(SPIN)] + " ", style=color)
            t.append_text(shimmer(verb + "…", frame, color, "#ffffff", bold=True))
            t.append(f"  {time.monotonic() - d.turn_started:.0f}s\n", style=P.faint)
        else:
            t.append("● idle", style=P.faint)
            t.append(" · waiting for you\n", style=P.faint)
        for act in d.activity[-7:][::-1]:
            if act.state == "running":
                glyph, gcolor = ORBIT[(frame // 2) % len(ORBIT)], gradient(KALI_STOPS, frame / 40)
                took = f"{time.monotonic() - act.started:.0f}s"
            else:
                glyph, gcolor = "●", P.ok if act.state == "done" else P.err
                took = f"{act.took:.1f}s"
            label = TOOL_LABELS.get(act.name, act.name)
            row = Text.assemble((glyph + " ", gcolor), (f"{label:<7}", f"bold {tool_color(act.name)}"))
            room = w - len(row.plain) - len(took) - 1
            row.append(_fit(act.detail, room).ljust(room), style=P.muted)
            row.append(" " + took, style=P.faint)
            t.append_text(row)
            t.append("\n")
        t.rstrip()
        return t

    def card_plan(self, d: SidebarData, w: int) -> Text | None:
        if not d.todos:
            return None
        done = sum(1 for x in d.todos if x.get("status") == "completed")
        t = Text()
        bar_w = w - 6
        filled = round(done / len(d.todos) * bar_w)
        for i in range(bar_w):
            t.append("▰" if i < filled else "▱", style=linear(KALI_STOPS, i / max(1, bar_w - 1)) if i < filled
                     else P.border)
        t.append(f" {done}/{len(d.todos)}\n", style=P.muted)
        for todo in d.todos[:10]:
            content = _fit(str(todo.get("content", "")), w - 2)
            status = todo.get("status")
            if status == "completed":
                t.append("✓ ", style=P.ok)
                t.append(content + "\n", style=f"strike {P.faint}")
            elif status == "in_progress":
                t.append("◉ ", style=P.primary)
                t.append(content + "\n", style=f"bold {P.fg}")
            else:
                t.append("○ ", style=P.faint)
                t.append(content + "\n", style=P.muted)
        if len(d.todos) > 10:
            t.append(f"… +{len(d.todos) - 10} more", style=P.faint)
        t.rstrip()
        return t

    def card_files(self, d: SidebarData, w: int) -> Table | None:
        if not d.files:
            return None
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1, no_wrap=True, overflow="ellipsis")
        grid.add_column(justify="right", no_wrap=True)
        for path, (added, removed) in list(d.files.items())[-10:][::-1]:
            folder, _, name = path.rpartition("/")
            label = Text()
            if folder:
                label.append(_fit(folder, max(4, w - len(name) - 10)) + "/", style=P.faint)
            label.append(name, style=P.fg)
            grid.add_row(label, Text.assemble((f"+{added}", P.ok), " ", (f"−{removed}", P.err)))
        return grid

    def card_mcp(self, d: SidebarData, w: int) -> Text | None:
        if not d.mcp:
            return None
        t = Text()
        for name, ok, count in d.mcp:
            t.append("● ", style=P.ok if ok else P.err)
            t.append(_fit(name, w - 12), style=P.fg)
            t.append(f"  {count} tools\n" if ok else "  failed\n", style=P.muted)
        t.rstrip()
        return t

    def card_tips(self, d: SidebarData, w: int, frame: int) -> Text | None:
        if d.working or (d.todos and d.files):
            return None
        key, desc = TIPS[(int(time.time()) // 12) % len(TIPS)]
        t = Text()
        t.append(f" {key} ", style=f"bold {P.on_primary} on {linear(KALI_STOPS, 0.3)}")
        t.append("\n" + desc, style=P.muted)
        return t
