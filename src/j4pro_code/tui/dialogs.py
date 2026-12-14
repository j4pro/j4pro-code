"""Modal dialogs: searchable picker, API key entry, tool approval, plan review."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.syntax import Syntax
from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Markdown, OptionList, Static
from textual.widgets.option_list import Option

from j4pro_code.tui.themes import P
from j4pro_code.tui.widgets import edit_diff, grad_text, tool_title, write_preview


def fade_in(screen: ModalScreen[Any]) -> None:
    """Entrance gesture: the dialog fades in."""
    for box in screen.query(".dialog"):
        box.styles.opacity = 0.0
        box.styles.animate("opacity", value=1.0, duration=0.18, easing="out_cubic")


@dataclass
class PickItem:
    key: str
    label: str
    meta: str = ""
    group: str = ""
    search: str = ""
    badge: str = ""


class PickerDialog(ModalScreen[str | None]):
    """Fuzzy-searchable, grouped list. Returns the chosen item key or None."""

    BINDINGS = [
        Binding("escape", "cancel", "Close"),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("pagedown", "move(10)", show=False, priority=True),
        Binding("pageup", "move(-10)", show=False, priority=True),
        Binding("enter", "choose", show=False, priority=True),
    ]

    def __init__(
        self,
        title: str,
        items: list[PickItem],
        *,
        placeholder: str = "Search",
        hint: str = "esc",
        extra_search: Any = None,
        max_results: int = 400,
        wide: bool = False,
        on_highlight: Any = None,
    ) -> None:
        super().__init__()
        self.on_highlight = on_highlight
        self.title_text = title
        self.items = items
        self.placeholder = placeholder
        self.hint = hint
        self.extra_search = extra_search  # callable(query) -> list[PickItem] for broad searches
        self.max_results = max_results
        self.wide = wide

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide" if self.wide else "dialog"):
            with Horizontal(classes="dialog-header"):
                yield Static(grad_text(self.title_text, bold=True), classes="dialog-title")
                yield Static(self.hint, classes="dialog-hint")
            yield Input(placeholder=self.placeholder, id="search")
            yield OptionList(id="options")

    def on_mount(self) -> None:
        fade_in(self)
        self.refresh_options("")
        self.query_one("#search", Input).focus()

    def _width(self) -> int:
        return (110 if self.wide else 80) - 8

    def refresh_options(self, query: str) -> None:
        q = query.lower().strip()
        items = self.items
        if q:
            words = q.split()
            items = [i for i in items if all(w in (i.search or i.label).lower() + " " + i.meta.lower() for w in words)]
            if self.extra_search is not None:
                seen = {i.key for i in items}
                items = items + [i for i in self.extra_search(q) if i.key not in seen]
        items = items[: self.max_results]
        options: list[Option | None] = []
        group = None
        width = self._width()
        for item in items:
            if item.group != group:
                group = item.group
                if group:
                    options.append(Option(grad_text(group, bold=True), disabled=True))
            label = Text(" ")
            label.append(item.label)
            if item.badge:
                label.append(f"  {item.badge}", style=P.ok)
            pad = max(2, width - len(label.plain) - len(item.meta))
            label.append(" " * pad)
            label.append(item.meta, style=P.muted)
            options.append(Option(label, id=item.key))
        if not options:
            options.append(Option(Text(" No matches", style=P.muted), disabled=True))
        ol = self.query_one("#options", OptionList)
        ol.clear_options()
        ol.add_options(options)
        self._highlight_first()

    def _highlight_first(self) -> None:
        ol = self.query_one("#options", OptionList)
        for index in range(ol.option_count):
            if not ol.get_option_at_index(index).disabled:
                ol.highlighted = index
                return

    @on(Input.Changed, "#search")
    def _changed(self, event: Input.Changed) -> None:
        self.refresh_options(event.value)

    def action_move(self, step: int) -> None:
        ol = self.query_one("#options", OptionList)
        if ol.option_count == 0:
            return
        index = ol.highlighted if ol.highlighted is not None else -1
        direction = 1 if step > 0 else -1
        remaining = abs(step)
        while remaining:
            nxt = index + direction
            while 0 <= nxt < ol.option_count and ol.get_option_at_index(nxt).disabled:
                nxt += direction
            if not 0 <= nxt < ol.option_count:
                break
            index = nxt
            remaining -= 1
        if index >= 0:
            ol.highlighted = index

    def action_choose(self) -> None:
        ol = self.query_one("#options", OptionList)
        if ol.highlighted is None:
            return
        option = ol.get_option_at_index(ol.highlighted)
        if not option.disabled:
            self.dismiss(option.id)

    @on(OptionList.OptionHighlighted)
    def _highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if self.on_highlight is not None and event.option.id:
            self.on_highlight(event.option.id)

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class KeyDialog(ModalScreen[str | None]):
    """Ask for an API key (hidden input)."""

    BINDINGS = [Binding("escape", "cancel", "Close")]

    def __init__(self, provider_name: str, env: str, doc: str = "") -> None:
        super().__init__()
        self.provider_name = provider_name
        self.env = env
        self.doc = doc

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            with Horizontal(classes="dialog-header"):
                yield Static(grad_text(f"Connect {self.provider_name}", bold=True), classes="dialog-title")
                yield Static("esc", classes="dialog-hint")
            text = Text()
            text.append("Paste your API key. It is saved as ", style=P.muted)
            text.append(self.env, style=P.primary)
            text.append(" in ~/.j4pro/.env (readable only by you).", style=P.muted)
            if self.doc:
                text.append(f"\nGet a key: {self.doc}", style=P.muted)
            yield Static(text, classes="dialog-text")
            yield Input(placeholder=self.env, password=True, id="key")

    def on_mount(self) -> None:
        fade_in(self)
        self.query_one("#key", Input).focus()

    @on(Input.Submitted, "#key")
    def _submit(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ApprovalDialog(ModalScreen[tuple[str, str]]):
    """Approve a tool call. Returns (decision, feedback)."""

    BINDINGS = [
        Binding("escape", "deny", "Deny"),
        Binding("y", "pick('once')", show=False),
        Binding("1", "pick('once')", show=False),
        Binding("2", "pick('session')", show=False),
        Binding("a", "pick('session')", show=False),
        Binding("3", "pick('always')", show=False),
        Binding("n", "deny", show=False),
        Binding("4", "deny", show=False),
    ]

    def __init__(self, name: str, args: dict[str, Any], cwd: Path) -> None:
        super().__init__()
        self.tool = name
        self.args = args
        self.cwd = cwd

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            with Horizontal(classes="dialog-header"):
                yield Static(Text("Permission required", style=f"bold {P.warn}"), classes="dialog-title")
                yield Static("y / a / n", classes="dialog-hint")
            yield Static(tool_title(self.tool, self.args, self.cwd), classes="dialog-text")
            with VerticalScroll(classes="dialog-body"):
                yield Static(self._body())
            yield OptionList(
                Option("1  Allow once", id="once"),
                Option(f"2  Allow {self.tool} for this session", id="session"),
                Option(f"3  Always allow {self.tool} in this project", id="always"),
                Option("4  Deny, and tell j4pro what to do instead", id="deny"),
                id="choices",
            )
            yield Input(placeholder="What should j4pro do instead? (enter to send)", id="feedback")

    def _body(self) -> Any:
        if self.tool == "edit_file":
            return edit_diff(self.args)
        if self.tool == "write_file":
            return write_preview(self.args)
        if self.tool == "execute":
            return Syntax(str(self.args.get("command", "")), "bash", theme=P.syntax, word_wrap=True,
                          background_color=P.element)
        return Syntax(json.dumps(self.args, indent=2, default=str)[:4000], "json", theme=P.syntax,
                      word_wrap=True, background_color=P.element)

    def on_mount(self) -> None:
        fade_in(self)
        choices = self.query_one("#choices", OptionList)
        choices.highlighted = 0
        choices.focus()

    @on(OptionList.OptionSelected, "#choices")
    def _chosen(self, event: OptionList.OptionSelected) -> None:
        if event.option.id == "deny":
            self.action_deny()
        else:
            self.dismiss((str(event.option.id), ""))

    def action_pick(self, decision: str) -> None:
        if self.query_one("#feedback", Input).has_focus:
            return
        self.dismiss((decision, ""))

    def action_deny(self) -> None:
        feedback = self.query_one("#feedback", Input)
        if feedback.has_class("visible"):
            self.dismiss(("deny", feedback.value.strip()))
            return
        feedback.add_class("visible")
        feedback.focus()

    @on(Input.Submitted, "#feedback")
    def _feedback(self, event: Input.Submitted) -> None:
        self.dismiss(("deny", event.value.strip()))


class PlanDialog(ModalScreen[tuple[str, str]]):
    """Review a plan. Returns ("auto"|"manual"|"no", feedback)."""

    BINDINGS = [Binding("escape", "keep", "Keep planning")]

    def __init__(self, plan: str) -> None:
        super().__init__()
        self.plan = plan

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            with Horizontal(classes="dialog-header"):
                yield Static(Text("Plan ready", style=f"bold {P.warn}"), classes="dialog-title")
                yield Static("esc keeps planning", classes="dialog-hint")
            with VerticalScroll(classes="dialog-body"):
                yield Markdown(self.plan)
            yield OptionList(
                Option("Build it, and auto-accept file edits", id="auto"),
                Option("Build it, and ask before each edit", id="manual"),
                Option("Keep planning (give feedback)", id="no"),
                id="choices",
            )
            yield Input(placeholder="What should change in the plan?", id="feedback")

    def on_mount(self) -> None:
        fade_in(self)
        choices = self.query_one("#choices", OptionList)
        choices.highlighted = 0
        choices.focus()

    @on(OptionList.OptionSelected, "#choices")
    def _chosen(self, event: OptionList.OptionSelected) -> None:
        if event.option.id == "no":
            self.action_keep()
        else:
            self.dismiss((str(event.option.id), ""))

    def action_keep(self) -> None:
        feedback = self.query_one("#feedback", Input)
        if feedback.has_class("visible"):
            self.dismiss(("no", feedback.value.strip()))
            return
        feedback.add_class("visible")
        feedback.focus()

    @on(Input.Submitted, "#feedback")
    def _feedback(self, event: Input.Submitted) -> None:
        self.dismiss(("no", event.value.strip()))


class InfoDialog(ModalScreen[None]):
    """Read-only overview (session, context, plan, files, MCP)."""

    BINDINGS = [Binding("escape", "close", "Close"), Binding("ctrl+b", "close", show=False),
                Binding("q", "close", show=False)]

    def __init__(self, title: str, body: Any) -> None:
        super().__init__()
        self.title_text = title
        self.body = body

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            with Horizontal(classes="dialog-header"):
                yield Static(grad_text(self.title_text, bold=True), classes="dialog-title")
                yield Static("esc", classes="dialog-hint")
            with VerticalScroll(classes="dialog-scroll"):
                yield Static(self.body)

    def on_mount(self) -> None:
        fade_in(self)

    def action_close(self) -> None:
        self.dismiss(None)
