"""j4pro code full-screen terminal UI (Textual)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Markdown, OptionList, Static
from textual.widgets.option_list import Option

from j4pro_code import __version__
from j4pro_code.catalog import Catalog, get_catalog, recent_models
from j4pro_code.config import HOME_DIR
from j4pro_code.engine import (
    Engine,
    ReasoningDelta,
    TextDelta,
    ToolCallEvent,
    ToolResultEvent,
    blocks_text,
    error_text,
)
from j4pro_code.models import ModelError, missing_api_key, save_api_key
from j4pro_code.session import Decision, list_sessions
from j4pro_code.tui.dialogs import (
    ApprovalDialog,
    InfoDialog,
    KeyDialog,
    PickerDialog,
    PickItem,
    PlanDialog,
)
from j4pro_code.tui.sidebar import Activity, Sidebar, SidebarData
from j4pro_code.tui.themes import KALI_STOPS, PLAN_STOPS, P, textual_theme
from j4pro_code.tui.widgets import (
    AssistantMessage,
    Notice,
    NoticeMarkdown,
    PromptInput,
    Reasoning,
    ChangedFiles,
    StepNote,
    strip_empty_fences,
    ToolCall,
    TurnBlock,
    Welcome,
    blend,
    diff_counts,
    gradient,
    header_bar,
    key_hints,
    plan_strip,
    relpath,
    session_info,
    tool_detail,
    two_columns,
)
from j4pro_code.ui.render import fmt_tokens

PERMISSIONS_FILE = HOME_DIR / "permissions.json"
FPS = 12
SIDEBAR_MIN_WIDTH = 130


class J4ProApp(App[None]):
    CSS_PATH = "theme.tcss"
    TITLE = "j4pro code"
    ENABLE_COMMAND_PALETTE = False

    BINDINGS = [
        Binding("tab", "toggle_mode", "Mode", priority=True, show=False),
        Binding("shift+tab", "toggle_mode", "Mode", priority=True, show=False),
        Binding("escape", "interrupt", "Interrupt", show=False),
        Binding("ctrl+c", "ctrl_c", "Quit", priority=True, show=False),
        Binding("ctrl+d", "quit", "Quit", show=False),
        Binding("ctrl+p", "palette", "Commands", show=False),
        Binding("ctrl+o", "models", "Models", show=False),
        Binding("ctrl+s", "sessions", "Sessions", show=False),
        Binding("ctrl+n", "new_session", "New", show=False),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar", show=False),
        Binding("ctrl+l", "connect", "Connect", show=False),
    ]

    def __init__(self, engine: Engine, initial_prompt: str | None = None, resume: bool = False) -> None:
        super().__init__()
        self.register_theme(textual_theme())
        self.theme = "j4pro-kali"
        self.engine = engine
        self.state = engine.state
        self.cwd = engine.settings.cwd
        self.initial_prompt = initial_prompt
        self.resume_on_start = resume
        self.catalog: Catalog | None = None
        self.working = False
        self.frame = 0
        self.turn: TurnBlock | None = None
        self.turn_out0 = 0
        self.running_tools: dict[str, ToolCall] = {}
        self.git = _git_info(engine.settings.cwd)
        self.pending_shell: list[str] = []
        self.modified: list[str] = []
        self.todos: list[dict[str, Any]] = []
        self.session_title = "New session"
        self.tool_widgets: dict[str, ToolCall] = {}
        self.current_md: AssistantMessage | None = None
        self.md_stream: Any = None
        self.current_reasoning: Reasoning | None = None
        self.current_text = ""
        # sidebar data
        self.sidebar_pref: bool | None = None  # None = automatic (wide terminals)
        self._last_width = 0
        self.session_started = time.monotonic()
        self.turns = 0
        self.activity: list[Activity] = []
        self.activity_by_id: dict[str, Activity] = {}
        self.file_stats: dict[str, tuple[int, int]] = {}
        self.context_history: list[int] = []
        self._last_ctrl_c = 0.0
        self.slash_items: list[tuple[str, str]] = []
        self.state.approve = self._approve
        self.state.approve_plan = self._approve_plan
        self.state.always_allowed |= self._load_project_permissions()

    def get_css_variables(self) -> dict[str, str]:
        return {**super().get_css_variables(), **P.css_variables()}

    # ============================================================== layout
    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            with Vertical(id="main"):  # the header spans only the main column; the sidebar runs full height
                yield Static("", id="header")
                with VerticalScroll(id="chat"):
                    yield Welcome(__version__)
                yield OptionList(id="slash-menu")
                yield Static("", id="plan-strip")
                with Vertical(id="composer"), Horizontal(id="composer-row"):
                    yield Static("›", id="caret")
                    yield PromptInput()
                yield Static("", id="hints")
            yield Sidebar()

    async def on_mount(self) -> None:
        prompt = self.query_one(PromptInput)
        prompt.placeholder = "Ask anything…\n\n/ commands · @ files · ! shell · shift+enter new line"
        prompt.focus()
        self.chat.anchor()
        self.set_interval(1 / FPS, self._tick)
        welcome = self.welcome
        if welcome is not None:
            welcome.step("catalog", "catalog", "run", "fetching models.dev")
            welcome.step("engine", "engine", "wait", "")
            welcome.step("model", "model", "wait", self.state.model)
        self.refresh_chrome()
        self.boot()

    @property
    def welcome(self) -> Welcome | None:
        found = self.query(Welcome)
        return found.first() if found else None

    def _boot_step(self, key: str, label: str, state: str, detail: str = "") -> None:
        welcome = self.welcome
        if welcome is not None:
            welcome.step(key, label, state, detail)

    @work(exclusive=False, group="boot")
    async def boot(self) -> None:
        self.catalog = await asyncio.to_thread(get_catalog)
        count = sum(len(p.models) for p in self.catalog.providers.values())
        connected = len(self.catalog.connected())
        self._boot_step("catalog", "catalog", "ok",
                        f"{len(self.catalog.providers)} providers · {fmt_tokens(count)} models · {connected} connected")
        self._boot_step("engine", "engine", "run", "starting MCP servers" if self.engine.mcp.servers else "")
        try:
            await self.engine.start()
        except Exception as exc:  # noqa: BLE001
            self._boot_step("engine", "engine", "err", error_text(exc)[:60])
            self.notice(f"Startup error: {error_text(exc)}", "error")
        else:
            servers = self.engine.mcp.status.values()
            ok = [s for s in servers if s.ok]
            tools = sum(len(s.tools) for s in ok)
            parts = [f"{len(self.engine.skills)} skills", f"{len(self.engine.commands)} commands"]
            if self.engine.mcp.status:
                parts.insert(0, f"mcp {len(ok)}/{len(self.engine.mcp.status)} · {tools} tools")
            failed = len(ok) < len(self.engine.mcp.status)
            self._boot_step("engine", "engine", "warn" if failed else "ok", " · ".join(parts))
        for status in self.engine.mcp.status.values():
            if not status.ok:
                self.notice(f"MCP server '{status.name}' failed: {status.error}", "warn")
        found = [p.name for p in self.engine.settings.instruction_files() if p.is_file()]
        self._boot_step("memory", "instructions", "ok" if found else "wait",
                        ", ".join(dict.fromkeys(found)) if found else "none yet · /init writes J4PRO.md")
        self._boot_step("model", "model", "run", self.state.model)
        ready = await self._ensure_model()
        provider, model = self._provider_and_model_names()
        if ready:
            self._boot_step("model", "model", "ok",
                            f"{model} · {provider} · {fmt_tokens(self.state.context_window)} context")
        else:
            self._boot_step("model", "model", "warn", f"{model} · needs a provider (ctrl+l)")
        self.refresh_chrome()
        if ready and self.resume_on_start:
            await self._resume(self.state.thread_id)
        if ready and self.initial_prompt:
            await self.submit(self.initial_prompt)

    async def _ensure_model(self) -> bool:
        """Build the agent; if the model can't be used yet, guide the user to fix it."""
        if missing_api_key(self.state.model, self.engine.settings):
            self.notice(
                f"{self.state.model} needs an API key. Pick a model from a connected provider, "
                "or connect one with /connect.",
                "warn",
            )
            self.action_models()
            return False
        try:
            self.engine.rebuild()
            return True
        except ModelError as exc:
            self.notice(str(exc), "error")
            return False

    # ============================================================== chrome
    def _provider_and_model_names(self) -> tuple[str, str]:
        spec = self.state.model
        pid, _, mid = spec.partition(":")
        if self.catalog:
            info = self.catalog.model(spec)
            prov = self.catalog.provider(pid)
            return (prov.name if prov else pid), (info.name if info else mid)
        return pid, mid

    def _paint_header(self) -> None:
        _, model = self._provider_and_model_names()
        self.w_header.update(header_bar(
            cwd=self.cwd, git=self.git, state=self.state, model=model,
            frame=self.frame, working=self.working, stats=not self.sidebar_visible,
            show_model=not self.sidebar_visible,
        ))

    def refresh_chrome(self) -> None:
        provider, model = self._provider_and_model_names()
        plan = self.state.mode == "plan"
        self._paint_header()

        composer = self.w_composer
        composer.set_class(plan, "plan")
        composer.border_title = " ◇ PLAN " if plan else " ◆ BUILD "
        composer.border_subtitle = f" {model} · {provider} "
        self._paint_composer()

        strip = self.query_one("#plan-strip", Static)
        content = None if self.sidebar_visible else plan_strip(self.todos)
        strip.set_class(content is not None, "visible")
        if content is not None:
            strip.update(content)

        if self.working:
            hints = [("esc", "interrupt"), ("ctrl+b", "sidebar"), ("ctrl+o", "models")]
        else:
            hints = [("tab", "plan/build"), ("ctrl+p", "commands"), ("ctrl+o", "models"),
                     ("ctrl+s", "sessions"), ("ctrl+b", "sidebar")]
        mode = Text("plan mode · read-only", style=P.warn) if plan else Text("")
        self.query_one("#hints", Static).update(two_columns(key_hints(hints), mode))
        self._refresh_sidebar()

    @property
    def sidebar_visible(self) -> bool:
        if self.sidebar_pref is not None:
            return self.sidebar_pref
        return self.size.width >= SIDEBAR_MIN_WIDTH

    def _refresh_sidebar(self) -> None:
        bar = self.w_sidebar
        bar.display = self.sidebar_visible
        if not bar.display:
            return
        provider, model = self._provider_and_model_names()
        st = self.state
        bar.refresh_cards(SidebarData(
            title=self.session_title, model=model, provider=provider, mode=st.mode, yolo=st.yolo,
            session_started=self.session_started, turns=self.turns, working=self.working,
            turn_started=self.turn.started if self.turn is not None else 0.0,
            current_tool=next(iter(self.running_tools.values())).name_ if self.running_tools else None,
            context_tokens=st.context_tokens, context_window=st.context_window,
            compact_at=float(self.engine.settings.get("context.compact_at", 0.75)),
            context_history=self.context_history, input_tokens=st.usage.input_tokens,
            output_tokens=st.usage.output_tokens, cache_read=st.usage.cache_read, cost=st.cost(),
            activity=self.activity, todos=self.todos, files=self.file_stats,
            mcp=[(s.name, s.ok, len(s.tools)) for s in self.engine.mcp.status.values()],
        ), self.frame)

    def on_resize(self) -> None:
        self.refresh_chrome()

    def _paint_composer(self) -> None:
        """The input border glides slowly through the kali blues (amber tones in plan mode)."""
        composer = self.w_composer
        stops = PLAN_STOPS if self.state.mode == "plan" else KALI_STOPS
        speed = 60 if self.working else 220
        color = gradient(stops, self.frame / speed)
        if not composer.has_focus_within:
            color = blend(color, P.bg, 0.5)
        composer.styles.border = ("round", color)
        composer.styles.border_title_background = color
        self.w_caret.styles.color = color

    @property
    def w_header(self) -> Static:
        return self.query_one("#header", Static)

    @property
    def w_composer(self) -> Vertical:
        return self.query_one("#composer", Vertical)

    @property
    def w_caret(self) -> Static:
        return self.query_one("#caret", Static)

    @property
    def w_sidebar(self) -> Sidebar:
        return self.query_one(Sidebar)

    def _tick(self) -> None:
        try:
            self._frame()
        except NoMatches:  # the main screen is gone (shutting down) or not built yet
            pass

    def _frame(self) -> None:
        self.frame += 1
        if self.size.width != self._last_width:  # terminal resized: re-flow chrome and sidebar
            self._last_width = self.size.width
            self.refresh_chrome()
        welcome = self.welcome
        if welcome is not None:
            welcome.tick(self.frame)
        if self.frame % 2 == 0:
            self._paint_composer()
        if not self.working:
            if self.frame % (FPS * 4) == 0:  # keep elapsed time and tips fresh
                self._refresh_sidebar()
            return
        if self.frame % 2 == 0:
            self._refresh_sidebar()
        if self.turn is not None:
            tool = next(iter(self.running_tools.values()), None)
            out = max(0, self.state.usage.output_tokens - self.turn_out0)
            self.turn.tick(self.frame, out, tool.name_ if tool else None)
        for widget in self.running_tools.values():
            widget.tick(self.frame)
        if self.frame % 2 == 0:
            self._paint_header()

    # ============================================================== chat helpers
    @property
    def chat(self) -> VerticalScroll:
        return self.query_one("#chat", VerticalScroll)

    def _mount(self, widget: Any, *, in_turn: bool = True, fade: bool = True) -> Any:
        """Mount into the active turn (or the chat). Returns the awaitable mount."""
        welcome = self.query(Welcome)
        if welcome:
            welcome.remove()
        target = self.turn.rail if in_turn and self.turn is not None and self.turn.active else self.chat
        if fade:
            widget.styles.opacity = 0.0
        mounted = target.mount(widget)
        if fade:
            widget.styles.animate("opacity", value=1.0, duration=0.25, easing="out_cubic")
        return mounted

    def notice(self, text: str | Text, kind: str = "") -> None:
        self._mount(Notice(text, kind))

    def notice_md(self, markdown: str) -> None:
        self._mount(NoticeMarkdown(markdown))

    async def _end_markdown(self, *, step: bool = False) -> None:
        """Close the streaming message. With step=True (a tool call follows), a short
        message becomes a compact step note."""
        if self.md_stream is not None:
            await self.md_stream.stop()
        md, text = self.current_md, strip_empty_fences(self.current_text).strip()
        self.md_stream = None
        self.current_md = None
        self.current_text = ""
        if md is not None and md.parent is not None:
            if not text:  # nothing left but whitespace or empty fences
                await md.remove()
                return
            md.hide_empty_fences()
        if step and md is not None and md.parent is not None and text and len(text) <= 240 \
                and "\n\n" not in text and "```" not in text:
            color = self.turn.hue if self.turn is not None else None
            await md.parent.mount(StepNote(text, color), before=md)
            await md.remove()

    def _end_reasoning(self) -> None:
        if self.current_reasoning is not None:
            self.current_reasoning.collapse()
        self.current_reasoning = None

    # ============================================================== input
    @on(PromptInput.Changed)
    def _prompt_changed(self, event: PromptInput.Changed) -> None:
        text = event.text_area.text
        menu = self.query_one("#slash-menu", OptionList)
        prompt = self.query_one(PromptInput)
        if text.startswith("/") and " " not in text and "\n" not in text:
            prefix = text[1:].lower()
            items = [(n, d) for n, d in self._all_commands() if n.startswith(prefix)]
            if items:
                menu.clear_options()
                for name, desc in items[:30]:
                    label = Text(f" /{name:<16}", style=f"bold {P.primary}")
                    label.append(desc[:70], style=P.muted)
                    menu.add_option(Option(label, id=name))
                menu.highlighted = 0
                menu.add_class("visible")
                prompt.menu_open = True
                return
        menu.remove_class("visible")
        prompt.menu_open = False

    @on(PromptInput.SlashKey)
    def _slash_key(self, event: PromptInput.SlashKey) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if event.key == "down":
            menu.action_cursor_down()
        elif event.key == "up":
            menu.action_cursor_up()
        elif event.key == "enter" and menu.highlighted is not None:
            name = menu.get_option_at_index(menu.highlighted).id or ""
            prompt = self.query_one(PromptInput)
            prompt.load_text("")
            menu.remove_class("visible")
            prompt.menu_open = False
            self.run_input(f"/{name}")

    @on(PromptInput.Submitted)
    def _submitted(self, event: PromptInput.Submitted) -> None:
        self.query_one(PromptInput).load_text("")
        self.run_input(event.text)

    @work(exclusive=False, group="input")
    async def run_input(self, text: str) -> None:
        await self.submit(text)

    async def submit(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if text.startswith("!"):
            await self.run_shell(text[1:].strip())
            return
        if text.startswith("/"):
            name, _, args = text[1:].partition(" ")
            await self.run_command(name, args.strip())
            return
        if text.lower() in ("exit", "quit", ":q"):
            self.exit()
            return
        await self.start_turn(text)

    # ============================================================== turns
    async def _open_turn(self, text: str, *, plan: bool = False, when: float | None = None) -> TurnBlock:
        welcome = self.query(Welcome)
        if welcome:
            await welcome.remove()
        block = TurnBlock(text, plan=plan, when=when)
        block.styles.opacity = 0.0
        await self.chat.mount(block)
        block.styles.animate("opacity", value=1.0, duration=0.3, easing="out_cubic")
        return block

    async def start_turn(self, text: str, *, show: str | None = None) -> Any:
        """Start a turn in the background; returns its worker (or None)."""
        if self.working:
            self.notice("Still working: press esc to interrupt first.", "warn")
            return None
        if self.engine.agent is None and not await self._ensure_model():
            return None
        content = text
        if self.pending_shell:
            content = "\n\n".join(self.pending_shell) + "\n\n" + text
            self.pending_shell.clear()
        if self.session_title == "New session":
            self.session_title = (show or text).splitlines()[0][:60]
        self.turn = await self._open_turn(show or text, plan=self.state.mode == "plan")
        self.turn.start()
        self.turn_out0 = self.state.usage.output_tokens
        self.working = True
        self.refresh_chrome()
        return self.run_turn(content, show or text)

    @work(exclusive=True, group="turn")
    async def run_turn(self, content: str, title: str) -> None:
        status = "ok"
        try:
            async for event in self.engine.stream(content, title):
                await self._handle_event(event)
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        except Exception as exc:  # noqa: BLE001
            status = "error"
            await self._end_markdown()
            self.notice(error_text(exc), "error")
        finally:
            await self._end_markdown()
            self._end_reasoning()
            for widget in self.running_tools.values():
                widget.finish("interrupted", True)
            self.running_tools.clear()
            for act in self.activity_by_id.values():
                act.state, act.took = "error", time.monotonic() - act.started
            self.activity_by_id.clear()
            self.turns += 1
            self.context_history.append(self.state.context_tokens)
            try:
                self.todos = await self.engine.todos()
            except Exception:  # noqa: BLE001
                pass
            turn = self.turn
            if turn is not None:
                turn.out_tokens = max(0, self.state.usage.output_tokens - self.turn_out0)
                if turn.files and status != "interrupted":
                    await turn.rail.mount(ChangedFiles(turn))
                turn.finish(status, out_tokens=turn.out_tokens)
            self.working = False
            self.git = _git_info(self.cwd)
            self.refresh_chrome()

    async def _handle_event(self, event: Any) -> None:
        if isinstance(event, TextDelta):
            self._end_reasoning()
            self.current_text += event.text
            if self.current_md is None:
                self.current_md = AssistantMessage()
                await self._mount(self.current_md)  # must be in the tree before it can become a step note
                self.md_stream = Markdown.get_stream(self.current_md)
            await self.md_stream.write(event.text)
        elif isinstance(event, ReasoningDelta):
            if self.current_reasoning is None:
                await self._end_markdown()
                self.current_reasoning = Reasoning()
                self._mount(self.current_reasoning)
            self.current_reasoning.add(event.text)
        elif isinstance(event, ToolCallEvent):
            await self._end_markdown(step=True)
            self._end_reasoning()
            widget = ToolCall(event.name, event.args, self.cwd, sub=bool(event.ns))
            self.tool_widgets[event.id] = widget
            self.running_tools[event.id] = widget
            act = Activity(event.name, tool_detail(event.name, event.args, self.cwd))
            self.activity.append(act)
            self.activity_by_id[event.id] = act
            del self.activity[:-50]
            self._mount(widget)
            if self.turn is not None:
                self.turn.tools += 1
            if event.name == "write_todos" and isinstance(event.args.get("todos"), list):
                self.todos = event.args["todos"]
            self.refresh_chrome()
        elif isinstance(event, ToolResultEvent):
            self.running_tools.pop(event.id, None)
            act = self.activity_by_id.pop(event.id, None)
            if act is not None:
                act.state = "error" if event.error else "done"
                act.took = time.monotonic() - act.started
            widget = self.tool_widgets.pop(event.id, None)
            if widget is not None:
                widget.finish(event.content, event.error)
                if self.turn is not None and self.turn.active:
                    self.turn.record(widget)
                if not event.error and event.name in ("edit_file", "write_file"):
                    path = relpath(str(widget.args.get("file_path", "")), self.cwd)
                    old = self.file_stats.pop(path, (0, 0))
                    if event.name == "edit_file":
                        added, removed = diff_counts(widget.args)
                    else:
                        added, removed = len(str(widget.args.get("content", "")).splitlines()), 0
                    self.file_stats[path] = (old[0] + added, old[1] + removed)
                if event.name in ("write_file", "edit_file") and not event.error:
                    path = relpath(str(widget.args.get("file_path", "")), self.cwd)
                    if path in self.modified:
                        self.modified.remove(path)
                    self.modified.append(path)
                    if self.turn is not None:
                        self.turn.files.add(path)
            self.refresh_chrome()

    # ============================================================== approvals
    def _load_project_permissions(self) -> set[str]:
        try:
            return set(json.loads(PERMISSIONS_FILE.read_text()).get(str(self.cwd), []))
        except (OSError, json.JSONDecodeError):
            return set()

    def _save_project_permissions(self) -> None:
        try:
            data = json.loads(PERMISSIONS_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            data = {}
        data[str(self.cwd)] = sorted(self.state.always_allowed)
        PERMISSIONS_FILE.write_text(json.dumps(data, indent=1))

    async def _ask(self, screen: ModalScreen[Any]) -> Any:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self.push_screen(screen, callback=lambda result: future.done() or future.set_result(result))
        return await future

    async def _approve(self, name: str, args: dict[str, Any], summary: str) -> tuple[Decision, str]:
        if self.state.yolo or name in self.state.session_allowed or name in self.state.always_allowed:
            return "once", ""
        decision, feedback = await self._ask(ApprovalDialog(name, args, self.cwd))
        if decision == "always":
            self.state.always_allowed.add(name)
            self._save_project_permissions()
        return decision, feedback

    async def _approve_plan(self, plan: str) -> tuple[bool, str]:
        choice, feedback = await self._ask(PlanDialog(plan))
        if choice == "no":
            return False, feedback
        if choice == "auto":
            self.state.session_allowed |= {"write_file", "edit_file"}
        self.notice(Text("Switched to build mode.", style=P.ok), "ok")
        self.call_later(self.refresh_chrome)
        return True, ""

    # ============================================================== actions
    def action_toggle_mode(self) -> None:
        if isinstance(self.screen, ModalScreen):
            self.screen.focus_next()
            return
        self.state.mode = "plan" if self.state.mode == "build" else "build"
        self.refresh_chrome()

    def action_interrupt(self) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if menu.has_class("visible"):
            menu.remove_class("visible")
            self.query_one(PromptInput).menu_open = False
            return
        if self.working:
            self.workers.cancel_group(self, "turn")

    def action_ctrl_c(self) -> None:
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None) if isinstance(self.screen, (PickerDialog, KeyDialog)) else None
            return
        if self.working:
            self.workers.cancel_group(self, "turn")
            return
        prompt = self.query_one(PromptInput)
        if prompt.text:
            prompt.load_text("")
            return
        now = time.monotonic()
        if now - self._last_ctrl_c < 2:
            self.exit()
        else:
            self._last_ctrl_c = now
            self.notify("Press ctrl+c again to quit", timeout=2)

    def action_toggle_sidebar(self) -> None:
        self.sidebar_pref = not self.sidebar_visible
        self.refresh_chrome()

    def action_info(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        provider, model = self._provider_and_model_names()
        mcp = [(s.name, s.ok, len(s.tools)) for s in self.engine.mcp.status.values()]
        body = session_info(title=self.session_title, state=self.state, todos=self.todos,
                            modified=self.modified, mcp=mcp, model_name=model, provider_name=provider)
        self.push_screen(InfoDialog("Session", body))

    def action_palette(self) -> None:
        items = [PickItem(key=name, label=f"/{name}", meta=desc[:50], search=f"{name} {desc}")
                 for name, desc in self._all_commands()]

        def chosen(key: str | None) -> None:
            if key:
                self.run_input(f"/{key}")

        self.push_screen(PickerDialog("Commands", items, placeholder="Search commands"), chosen)

    def action_models(self, provider_filter: str | None = None) -> None:
        self.pick_model(provider_filter)

    def action_sessions(self) -> None:
        self.pick_session()

    def action_connect(self) -> None:
        self.connect_provider()

    def action_new_session(self) -> None:
        self.run_input("/new")

    # ============================================================== model picker
    def _model_items(self, provider_filter: str | None) -> list[PickItem]:
        cat = self.catalog or get_catalog()
        items: list[PickItem] = []
        if not provider_filter:
            for spec in recent_models():
                info = cat.model(spec)
                prov = cat.provider(spec.split(":", 1)[0])
                if prov and not prov.connected():
                    continue
                items.append(PickItem(
                    key=spec,
                    label=info.name if info else spec,
                    meta=prov.name if prov else spec.split(":")[0],
                    group="Recent",
                    search=f"{spec} {info.name if info else ''}",
                    badge="●" if spec == self.state.model else "",
                ))
        providers = [cat.provider(provider_filter)] if provider_filter else cat.connected()
        for prov in providers:
            if prov is None:
                continue
            for m in cat.sorted_models(prov):
                items.append(PickItem(
                    key=m.spec,
                    label=m.name,
                    meta=_model_meta(m),
                    group=prov.name,
                    search=f"{prov.name} {prov.id} {m.name} {m.id}",
                    badge="●" if m.spec == self.state.model else "",
                ))
        items.append(PickItem(key="__connect__", label="+ Connect another provider…",
                              meta="ctrl+l", group="More", search="connect provider add"))
        return items

    def _search_all_models(self, query: str) -> list[PickItem]:
        cat = self.catalog or get_catalog()
        words = query.split()
        out: list[PickItem] = []
        for prov in cat.ordered_providers():
            if prov.connected():
                continue
            for m in cat.sorted_models(prov):
                hay = f"{prov.name} {prov.id} {m.name} {m.id}".lower()
                if all(w in hay for w in words):
                    out.append(PickItem(key=m.spec, label=m.name, meta=_model_meta(m),
                                        group=f"{prov.name} (not connected)", search=hay))
                    if len(out) >= 150:
                        return out
        return out

    @work(exclusive=True, group="picker")
    async def pick_model(self, provider_filter: str | None = None) -> None:
        if self.catalog is None:
            self.catalog = await asyncio.to_thread(get_catalog)
        title = "Select model" if not provider_filter else f"Select model · {provider_filter}"
        key = await self._ask(PickerDialog(
            title,
            self._model_items(provider_filter),
            placeholder="Search models (type to search every provider)",
            hint="↑↓ enter · esc",
            extra_search=None if provider_filter else self._search_all_models,
            wide=True,
        ))
        if not key:
            return
        if key == "__connect__":
            await self._connect_flow()
            return
        await self._use_model(key)

    async def _use_model(self, spec: str) -> None:
        pid = spec.split(":", 1)[0]
        prov = self.catalog.provider(pid) if self.catalog else None
        if missing_api_key(spec, self.engine.settings):
            if prov is None or not await self._connect(prov.id):
                self.notice(f"Not switched: {pid} isn't connected.", "warn")
                return
        try:
            self.engine.switch_model(spec)
        except ModelError as exc:
            self.notice(str(exc), "error")
            return
        provider, model = self._provider_and_model_names()
        self.notice(Text.assemble(("Model → ", P.muted), (model, f"bold {P.primary}"), (f"  {provider}", P.muted),
                                  (f"  · {fmt_tokens(self.state.context_window)} context", P.muted)), "ok")
        self.refresh_chrome()

    # ============================================================== providers
    @work(exclusive=True, group="picker")
    async def connect_provider(self) -> None:
        await self._connect_flow()

    async def _connect_flow(self) -> None:
        cat = self.catalog or await asyncio.to_thread(get_catalog)
        items: list[PickItem] = []
        for prov in cat.ordered_providers():
            if not prov.models:
                continue
            group = "Connected" if prov.connected() else "Popular" if prov.id in _popular() else "Other"
            count = len(cat.sorted_models(prov))
            meta = f"{count} model{'s' if count != 1 else ''}"
            items.append(PickItem(
                key=prov.id, label=prov.name, meta=meta, group=group,
                search=f"{prov.name} {prov.id}", badge="✓" if prov.connected() else "",
            ))
        key = await self._ask(PickerDialog("Connect a provider", items, placeholder="Search providers",
                                           hint="enter · esc", wide=True))
        if not key:
            return
        if await self._connect(key, force=True):
            self.pick_model(key)

    async def _connect(self, provider_id: str, force: bool = False) -> bool:
        cat = self.catalog or get_catalog()
        prov = cat.provider(provider_id)
        if prov is None:
            return False
        if prov.connected() and not force:
            return True
        env = prov.key_env
        if env is None:
            if prov.is_local or prov.connected():
                return True
            self.notice(
                f"{prov.name} is configured with environment variables: {', '.join(prov.env)}. "
                "Set them and restart j4pro.",
                "warn",
            )
            return False
        value = await self._ask(KeyDialog(prov.name, env, prov.doc))
        if not value:
            return prov.connected()
        save_api_key(env, value)
        self.notice(Text.assemble(("✓ Connected ", P.ok), (prov.name, "bold"), (f"  ({env} saved)", P.muted)), "ok")
        return True

    # ============================================================== sessions
    @work(exclusive=True, group="picker")
    async def pick_session(self) -> None:
        sessions = list_sessions(self.cwd, limit=100)
        if not sessions:
            self.notice("No saved sessions in this directory yet.")
            return
        items = []
        for s in sessions:
            when = time.strftime("%b %d %H:%M", time.localtime(s["updated"]))
            items.append(PickItem(key=s["id"], label=s["title"][:60], meta=f"{s.get('turns', 0)} turns · {when}",
                                  search=f"{s['title']} {s['id']}",
                                  badge="●" if s["id"] == self.state.thread_id else ""))
        key = await self._ask(PickerDialog("Sessions", items, placeholder="Search sessions", wide=True))
        if key:
            await self._resume(key)

    async def _resume(self, thread_id: str) -> None:
        if self.engine.agent is None and not await self._ensure_model():
            return
        self.turn = None
        await self.chat.remove_children()
        messages = await self.engine.resume(thread_id)
        results = {m.tool_call_id: m for m in messages if isinstance(m, ToolMessage)}
        block: TurnBlock | None = None

        def close() -> None:
            if block is not None:
                block.finish("resumed")

        for msg in messages:
            if isinstance(msg, HumanMessage):
                text = msg.text if isinstance(msg.text, str) else blocks_text(msg.content)
                if self.session_title == "New session":
                    self.session_title = text.splitlines()[0][:60] if text else self.session_title
                close()
                block = await self._open_turn(text[:2000])
            elif isinstance(msg, AIMessage) and block is not None:
                text = msg.text.strip()
                if text and msg.tool_calls and len(text) <= 240 and "\n\n" not in text:
                    await block.rail.mount(StepNote(text, block.hue))
                elif text:
                    await block.rail.mount(AssistantMessage(msg.text))
                for call in msg.tool_calls:
                    widget = ToolCall(call["name"], call.get("args") or {}, self.cwd)
                    res = results.get(call.get("id") or "")
                    if res is not None:
                        content = res.content if isinstance(res.content, str) else blocks_text(res.content)
                        widget.finish(content, getattr(res, "status", "") == "error")
                    block.tools += 1
                    if call["name"] in ("write_file", "edit_file") and widget.state == "done":
                        block.files.add(relpath(str(widget.args.get("file_path", "")), self.cwd))
                    await block.rail.mount(widget)
        close()
        self.todos = await self.engine.todos()
        self.notice(f"Resumed session {thread_id} ({len(messages)} messages).", "ok")
        self.refresh_chrome()

    # ============================================================== shell
    async def run_shell(self, command: str) -> None:
        if not command:
            return
        proc = await asyncio.create_subprocess_shell(
            command, cwd=self.cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
        except (TimeoutError, asyncio.CancelledError):
            proc.kill()
            self.notice(f"$ {command}: killed", "warn")
            return
        output = out.decode(errors="replace").rstrip()
        text = Text.assemble(("$ ", P.warn), (command + "\n", "bold"), (output[-3000:] or "(no output)", P.muted),
                             ("\n(output will be shared with j4pro in your next message)", P.muted))
        self.notice(text)
        self.pending_shell.append(
            f"<shell-command>{command}</shell-command>\n<shell-output exit={proc.returncode}>\n"
            f"{output[-4000:]}\n</shell-output>"
        )

    # ============================================================== commands
    BUILTINS: dict[str, str] = {
        "help": "Show commands and shortcuts",
        "connect": "Connect a provider (API key)",
        "model": "Pick a model, or /model provider:model",
        "models": "Pick a model",
        "new": "Start a new session",
        "clear": "Start a new session",
        "sessions": "Browse and resume sessions",
        "resume": "Browse and resume sessions",
        "compact": "Summarize the conversation to free context",
        "context": "Show context window usage",
        "cost": "Token usage and cost",
        "plan": "Switch to plan mode (read-only)",
        "build": "Switch to build mode",
        "yolo": "Toggle auto-approve for all tools",
        "todos": "Show the todo list",
        "mcp": "MCP servers and tools",
        "skills": "List skills",
        "commands": "List custom commands",
        "permissions": "Show or reset saved approvals (/permissions reset)",
        "memory": "Edit instructions (/memory global|project)",
        "init": "Analyze the repo and write J4PRO.md",
        "refresh-models": "Re-download the model catalog",
        "reload": "Reload settings, commands and skills",
        "status": "Session overview: model, context, plan, files, MCP",
        "sidebar": "Toggle the sidebar (ctrl+b)",
        "exit": "Quit",
    }

    def _all_commands(self) -> list[tuple[str, str]]:
        out = list(self.BUILTINS.items())
        out += [(c.name, c.description) for c in self.engine.commands.values()]
        out += [(s.name, "skill · " + s.description) for s in self.engine.skills.values()]
        return out

    async def run_command(self, name: str, args: str) -> None:  # noqa: C901, PLR0912
        st = self.state
        if name in ("exit", "quit"):
            self.exit()
        elif name == "help":
            lines = ["**Commands**", ""]
            lines += [f"- `/{n}` {d}" for n, d in self._all_commands()]
            lines += ["", "**Keys** · `tab` plan/build · `esc` interrupt · `ctrl+p` commands · `ctrl+o` models · "
                      "`ctrl+s` sessions · `ctrl+n` new · `ctrl+l` connect · `ctrl+b` sidebar · "
                      "`shift+enter`/`ctrl+j` newline · `!cmd` shell · `@path` mention a file"]
            self.notice_md("\n".join(lines))
        elif name == "connect":
            if args:
                if await self._connect(args, force=True):
                    self.pick_model(args)
            else:
                await self._connect_flow()
        elif name in ("model", "models"):
            if args:
                await self._use_model(args)
            else:
                self.pick_model()
        elif name in ("new", "clear"):
            if self.working:
                self.workers.cancel_group(self, "turn")
            self.engine.new_session()
            self.session_title = "New session"
            self.todos, self.modified = [], []
            self.activity, self.activity_by_id, self.file_stats, self.context_history = [], {}, {}, []
            self.turns, self.session_started = 0, time.monotonic()
            self.turn = None
            await self.chat.remove_children()
            welcome = Welcome(__version__)
            await self.chat.mount(welcome)
            provider, model = self._provider_and_model_names()
            welcome.step("session", "session", "ok", "new session started")
            welcome.step("model", "model", "ok", f"{model} · {provider}")
            self.refresh_chrome()
        elif name in ("sessions", "resume"):
            if args:
                await self._resume(args)
            else:
                self.pick_session()
        elif name == "compact":
            focus = f" Focus the summary on: {args}." if args else ""
            await self.start_turn(
                f"Call the compact_conversation tool now to summarize our conversation so far.{focus} "
                "Then reply with just 'Compacted.'",
                show="/compact",
            )
        elif name == "context":
            msgs = await self.engine.messages() if self.engine.agent else []
            compact_at = float(self.engine.settings.get("context.compact_at", 0.75))
            self.notice(Text.assemble(
                ("Context  ", "bold"),
                f"{fmt_tokens(st.context_tokens)} / {fmt_tokens(st.context_window)} ({st.context_fraction:.0%})",
                (f"  ·  {len(msgs)} messages  ·  auto-compact at {compact_at:.0%}", P.muted),
            ))
        elif name == "cost":
            u = st.usage
            cost = st.cost()
            self.notice(Text.assemble(
                ("Usage  ", "bold"),
                f"in {u.input_tokens:,}  out {u.output_tokens:,}  cache read {u.cache_read:,}  "
                f"cache write {u.cache_write:,}",
                (f"  ·  ${cost:.4f}" if cost is not None else "  ·  no price data for this model", P.muted),
            ))
        elif name in ("plan", "build"):
            st.mode = name  # type: ignore[assignment]
            self.refresh_chrome()
        elif name == "yolo":
            st.yolo = not st.yolo
            self.notice("Auto-approve ON: tools run without asking." if st.yolo else "Auto-approve off.",
                        "warn" if st.yolo else "ok")
            self.refresh_chrome()
        elif name == "todos":
            self.todos = await self.engine.todos() if self.engine.agent else []
            body = "\n".join(
                f"- [{'x' if t.get('status') == 'completed' else ' '}] {t.get('content')}" for t in self.todos
            )
            self.notice_md(body or "No todos.")
        elif name == "mcp":
            if not self.engine.mcp.status:
                self.notice_md('No MCP servers. Add them to `~/.j4pro/mcp.json` or `.j4pro/mcp.json`:\n\n'
                               '```json\n{"mcpServers": {"name": {"command": "npx", "args": ["-y", "pkg"]}}}\n```')
            else:
                lines = []
                for s in self.engine.mcp.status.values():
                    lines.append(f"- **{s.name}** {'✓' if s.ok else '✗ ' + s.error}")
                    if s.ok:
                        lines.append(f"  - {', '.join(s.tools) or 'no tools'}")
                self.notice_md("\n".join(lines))
        elif name == "skills":
            skills = self.engine.skills.values()
            self.notice_md("\n".join(f"- **{s.name}** ({s.scope}) {s.description}" for s in skills)
                           or "No skills. Add `<name>/SKILL.md` folders to `~/.j4pro/skills` or `.j4pro/skills`.")
        elif name == "commands":
            cmds = self.engine.commands.values()
            self.notice_md("\n".join(f"- `/{c.name}` {c.description} ({c.scope})" for c in cmds)
                           or "No custom commands. Add markdown files to `~/.j4pro/commands`.")
        elif name == "permissions":
            if args == "reset":
                st.always_allowed = set(self.engine.settings.get("permissions.allow", []) or [])
                st.session_allowed.clear()
                self._save_project_permissions()
                self.notice("Saved approvals cleared.", "ok")
            else:
                self.notice(f"Always allowed: {', '.join(sorted(st.always_allowed)) or '—'}\n"
                            f"This session: {', '.join(sorted(st.session_allowed)) or '—'}")
        elif name == "memory":
            target = HOME_DIR / "J4PRO.md" if args == "global" else self.cwd / "J4PRO.md"
            if not target.exists():
                target.write_text("# Project instructions\n\n")
            editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
            with self.suspend():
                subprocess.call([*editor.split(), str(target)])
            self.engine.rebuild()
            self.notice(f"Saved {target}. Instructions reloaded.", "ok")
        elif name == "init":
            await self.start_turn(
                "Analyze this codebase and create (or improve) a J4PRO.md file in the project root. "
                "It is loaded into every future session, so keep it short (under ~80 lines) and high-signal: "
                "what the project is, key directories, exact commands to install/build/test/lint/run one test, "
                "non-obvious conventions, gotchas. Don't invent commands you haven't verified.",
                show="/init",
            )
        elif name == "refresh-models":
            self.catalog = await asyncio.to_thread(get_catalog, refresh=True)
            count = sum(len(p.models) for p in self.catalog.providers.values())
            self.notice(f"Catalog refreshed: {len(self.catalog.providers)} providers, {count} models.", "ok")
        elif name == "reload":
            self.engine.reload_settings()
            self.engine.rebuild()
            self.notice("Reloaded settings, commands and skills.", "ok")
        elif name == "status":
            self.action_info()
        elif name == "sidebar":
            self.action_toggle_sidebar()
        elif name in self.engine.commands:
            cmd = self.engine.commands[name]
            prompt = cmd.render(args)
            if cmd.model and cmd.model != st.model:
                previous = st.model
                await self._use_model(cmd.model)
                worker = await self.start_turn(prompt, show=f"/{name} {args}".strip())
                if worker is not None:
                    await worker.wait()
                await self._use_model(previous)
            else:
                await self.start_turn(prompt, show=f"/{name} {args}".strip())
        elif name in self.engine.skills:
            skill = self.engine.skills[name]
            prompt = f"Use the '{skill.name}' skill for this task. Read {skill.path} first and follow it."
            if args:
                prompt += f"\n\nTask: {args}"
            await self.start_turn(prompt, show=f"/{name} {args}".strip())
        else:
            self.notice(f"Unknown command /{name}. Try /help.", "error")


def _git_info(cwd: Path) -> dict[str, Any]:
    """Branch, changed-file count and ahead/behind from `git status`."""
    try:
        out = subprocess.run(["git", "status", "--porcelain=v1", "-b"], cwd=cwd, capture_output=True,
                             text=True, timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    if out.returncode != 0:
        return {}
    lines = out.stdout.splitlines()
    info: dict[str, Any] = {"branch": "", "changes": len(lines) - 1 if lines else 0, "ahead": 0, "behind": 0}
    if lines and lines[0].startswith("## "):
        head = lines[0][3:]
        for prefix in ("No commits yet on ", "Initial commit on "):
            if head.startswith(prefix):
                head = head[len(prefix):]
        info["branch"] = head.split("...")[0].split(" ")[0]
        for key in ("ahead", "behind"):
            found = re.search(rf"{key} (\d+)", head)
            if found:
                info[key] = int(found.group(1))
    return info


def _model_meta(m: Any) -> str:
    parts = []
    if m.context:
        parts.append(fmt_tokens(m.context))
    if m.reasoning:
        parts.append("reasoning")
    price = m.price_label()
    if price:
        parts.append(price)
    return "  ".join(parts)


def _popular() -> set[str]:
    from j4pro_code.catalog import POPULAR

    return set(POPULAR)


async def run_tui(engine: Engine, initial_prompt: str | None = None, resume: bool = False) -> None:
    app = J4ProApp(engine, initial_prompt, resume)
    try:
        await app.run_async()
    finally:
        await engine.close()
