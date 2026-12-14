"""The interactive j4pro code REPL."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.shortcuts.choice_input import ChoiceInput
from prompt_toolkit.styles import Style
from rich.markdown import Markdown
from rich.markup import escape
from rich.text import Text

from j4pro_code.agent import build_agent
from j4pro_code.config import HOME_DIR, Settings
from j4pro_code.extensions import CustomCommand, Skill, load_commands, load_skills
from j4pro_code.mcp import MCPManager, load_mcp_config
from j4pro_code.models import ModelError, api_key_env, missing_api_key, save_api_key
from j4pro_code.session import Decision, SessionState, find_session, record_session
from j4pro_code.ui.completion import J4ProCompleter
from j4pro_code.ui.render import (
    StreamRenderer,
    approval_panel,
    fmt_tokens,
    plan_panel,
    render_todos,
)
from j4pro_code.ui.theme import ACCENT, DIM, ERR, OK, WARN, console, print_banner

PERMISSIONS_FILE = HOME_DIR / "permissions.json"

PT_STYLE = Style.from_dict(
    {
        "bottom-toolbar": "noreverse bg:default #7c7f93",
        "prompt.build": "#4ade80 bold",
        "prompt.plan": "#facc15 bold",
        "toolbar.build": "#4ade80 bold",
        "toolbar.plan": "#facc15 bold",
        "toolbar.yolo": "#f87171 bold",
        "toolbar.model": "#38bdf8",
        "toolbar.ok": "#4ade80",
        "toolbar.warn": "#facc15",
        "toolbar.err": "#f87171",
        "completion-menu.completion": "bg:#1e1b2e #cbd5e1",
        "completion-menu.completion.current": "bg:#c084fc #000000",
        "completion-menu.meta.completion": "bg:#1e1b2e #7c7f93",
        "completion-menu.meta.completion.current": "bg:#a78bfa #000000",
        "selected-option": "#c084fc bold",
        "frame.border": "#c084fc",
    }
)


class App:
    def __init__(self, settings: Settings, state: SessionState) -> None:
        self.settings = settings
        self.state = state
        self.agent: Any = None
        self.model: Any = None
        self.checkpointer: Any = None
        self.mcp = MCPManager(load_mcp_config(settings.mcp_files()))
        self.mcp_tools: list[Any] = []
        self.commands: dict[str, CustomCommand] = {}
        self.skills: dict[str, Skill] = {}
        self.renderer: StreamRenderer | None = None
        self.approval_lock = asyncio.Lock()
        self.pending_shell: list[str] = []
        self.first_message_recorded = False
        self.running_task: asyncio.Task[Any] | None = None
        self._last_interrupt = 0.0
        self.builtin = self._builtin_commands()
        self.state.allow_commands = list(settings.get("permissions.allow_commands", []) or [])
        self.state.pricing = dict(settings.get("pricing", {}) or {})
        self.state.always_allowed |= set(settings.get("permissions.allow", []) or [])
        self.state.always_allowed |= self._load_project_permissions()
        self.state.approve = self._approve
        self.state.approve_plan = self._approve_plan

    # =========================================================================== setup
    def _load_project_permissions(self) -> set[str]:
        try:
            data = json.loads(PERMISSIONS_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            return set()
        return set(data.get(str(self.settings.cwd), []))

    def _save_project_permissions(self) -> None:
        try:
            data = json.loads(PERMISSIONS_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            data = {}
        data[str(self.settings.cwd)] = sorted(self.state.always_allowed)
        PERMISSIONS_FILE.write_text(json.dumps(data, indent=1))

    def reload_extensions(self) -> None:
        self.commands = load_commands(self.settings.command_dirs())
        self.skills = load_skills(self.settings.skill_dirs())

    def rebuild_agent(self) -> None:
        self.agent, self.model = build_agent(
            self.settings, self.state, extra_tools=self.mcp_tools, checkpointer=self.checkpointer
        )

    @property
    def config(self) -> dict[str, Any]:
        return {"configurable": {"thread_id": self.state.thread_id}, "recursion_limit": 500}

    # =========================================================================== main
    async def run(self, initial_prompt: str | None = None, *, resume: bool = False) -> None:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        self.reload_extensions()
        if self.mcp.servers:
            with console.status("[dim]Connecting MCP servers…[/]", spinner="dots"):
                self.mcp_tools = await self.mcp.start()
        async with AsyncSqliteSaver.from_conn_string(str(HOME_DIR / "sessions.db")) as saver:
            self.checkpointer = saver
            try:
                try:
                    self.rebuild_agent()
                except ModelError:
                    # Some providers refuse to even build without a key: ask once, retry.
                    if not missing_api_key(self.state.model, self.settings):
                        raise
                    if not await self.ensure_api_key(self.state.model):
                        raise
                    self.rebuild_agent()
            except ModelError as exc:
                console.print(f"[err]{exc}[/]")
                console.print("[dim]Fix the model in ~/.j4pro/settings.toml or pass --model.[/]")
                await self.mcp.close()
                return
            self._print_banner()
            try:
                if resume:
                    await self.resume_thread(self.state.thread_id)
                if initial_prompt:
                    await self.handle_input(initial_prompt)
                await self.loop()
            finally:
                await self.mcp.close()

    def _print_banner(self) -> None:
        extras: list[str] = []
        files = [p for p in self.settings.instruction_files() if p.is_file()]
        if files:
            extras.append("instructions  " + ", ".join(_tilde(p) for p in files))
        if self.skills:
            extras.append(f"skills        {len(self.skills)} loaded")
        if self.commands:
            extras.append(f"commands      {len(self.commands)} custom")
        if self.mcp.status:
            ok = sum(1 for s in self.mcp.status.values() if s.ok)
            extras.append(f"mcp           {ok}/{len(self.mcp.status)} servers · {len(self.mcp_tools)} tools")
        print_banner(self.state.model, _tilde(self.settings.cwd), extras)
        if key := missing_api_key(self.state.model, self.settings):
            console.print(
                f"  [warn]⚠ {key} is not set — requests to {self.state.model} will fail. "
                "Run /key to add it.[/]\n"
            )
        for status in self.mcp.status.values():
            if not status.ok:
                console.print(f"  [warn]⚠ MCP server '{status.name}' failed: {status.error}[/]")

    def _prompt_session(self) -> PromptSession[str]:
        kb = KeyBindings()

        @kb.add("s-tab")
        def _(event: Any) -> None:
            self.state.mode = "plan" if self.state.mode == "build" else "build"
            event.app.invalidate()

        @kb.add("escape", "enter")
        def _(event: Any) -> None:
            event.current_buffer.insert_text("\n")

        @kb.add("c-j")
        def _(event: Any) -> None:
            event.current_buffer.insert_text("\n")

        HOME_DIR.mkdir(parents=True, exist_ok=True)
        return PromptSession(
            history=FileHistory(str(HOME_DIR / "history")),
            completer=J4ProCompleter(self),
            complete_while_typing=True,
            key_bindings=kb,
            bottom_toolbar=self._toolbar,
            style=PT_STYLE,
            multiline=False,
            reserve_space_for_menu=6,
        )

    def _prompt_message(self) -> HTML:
        cls = "prompt.plan" if self.state.mode == "plan" else "prompt.build"
        return HTML(f"<{cls}>❯ </{cls}>")

    def _toolbar(self) -> HTML:
        st = self.state
        mode_cls = "toolbar.plan" if st.mode == "plan" else "toolbar.build"
        mode = "⏸ plan mode" if st.mode == "plan" else "⏵ build mode"
        frac = st.context_fraction
        bar_w = 10
        filled = round(frac * bar_w)
        ctx_cls = "toolbar.ok" if frac < 0.5 else "toolbar.warn" if frac < 0.75 else "toolbar.err"
        bar = "█" * filled + "░" * (bar_w - filled)
        cost = st.cost()
        parts = [
            f"<{mode_cls}>{mode}</{mode_cls}> <i>(shift+tab)</i>",
            f"<toolbar.model>{_esc(st.model)}</toolbar.model>",
            f"ctx <{ctx_cls}>{bar} {frac:.0%}</{ctx_cls}>",
            f"↑{fmt_tokens(st.usage.input_tokens)} ↓{fmt_tokens(st.usage.output_tokens)}",
        ]
        if st.usage.cache_read:
            parts.append(f"cached {fmt_tokens(st.usage.cache_read)}")
        if cost is not None:
            parts.append(f"${cost:.3f}")
        if st.yolo:
            parts.append("<toolbar.yolo>yolo</toolbar.yolo>")
        return HTML("  " + "  ·  ".join(parts))

    async def loop(self) -> None:
        session = self._prompt_session()
        while True:
            try:
                text = await session.prompt_async(self._prompt_message)
            except KeyboardInterrupt:
                now = time.monotonic()
                if now - self._last_interrupt < 2:
                    break
                self._last_interrupt = now
                console.print("[dim]Press ctrl+c again to exit.[/]")
                continue
            except EOFError:
                break
            text = text.strip()
            if not text:
                continue
            try:
                should_exit = await self.handle_input(text)
            except KeyboardInterrupt:
                console.print("[warn]Interrupted.[/]")
                continue
            if should_exit:
                break
        console.print(f"[dim]Bye. Resume with[/] [accent]j4pro --resume {self.state.thread_id}[/]")

    async def handle_input(self, text: str) -> bool:
        if text.startswith("!"):
            await self.run_shell(text[1:].strip())
            return False
        if text.startswith("/"):
            return await self.run_command(text)
        if text.lower() in ("exit", "quit", ":q", "bye"):
            return True
        if missing_api_key(self.state.model, self.settings):
            if not await self.ensure_api_key(self.state.model):
                console.print("[dim]  Not sent. Add a key with /key or switch with /model.[/]")
                return False
            self.rebuild_agent()
        await self.run_turn(text)
        return False

    # =========================================================================== turns
    async def run_turn(self, text: str, *, display: bool = False) -> None:
        if display:
            console.print(Text("❯ ", style=ACCENT) + Text(text[:500], style="bold"))
        content = text
        if self.pending_shell:
            content = "\n\n".join(self.pending_shell) + "\n\n" + text
            self.pending_shell.clear()

        if not self.first_message_recorded:
            record_session(self.state, text)
            self.first_message_recorded = True

        self.renderer = StreamRenderer(self.state, bool(self.settings.get("ui.show_thinking", True)))
        self.renderer.start()
        loop = asyncio.get_running_loop()
        task = asyncio.create_task(self._stream({"messages": [HumanMessage(content=content)]}))
        self.running_task = task
        try:
            loop.add_signal_handler(signal.SIGINT, task.cancel)
        except (NotImplementedError, RuntimeError):
            pass
        try:
            await task
        except asyncio.CancelledError:
            self.renderer.stop()
            console.print("[warn]⎿ Interrupted.[/] [dim]What should j4pro do instead?[/]")
        except Exception as exc:  # noqa: BLE001
            self.renderer.stop()
            console.print(f"[err]Error: {_error_text(exc)}[/]")
        else:
            self.renderer.stop()
        finally:
            try:
                loop.remove_signal_handler(signal.SIGINT)
            except (NotImplementedError, RuntimeError):
                pass
            self.running_task = None
            self.state.turns += 1
            record_session(self.state)
        console.print()

    async def _stream(self, inputs: dict[str, Any]) -> None:
        assert self.renderer is not None
        r = self.renderer
        async for ns, mode, data in self.agent.astream(
            inputs,
            self.config,
            stream_mode=["messages", "updates"],
            subgraphs=True,
        ):
            if mode == "messages":
                chunk, meta = data
                # Streaming models send AIMessageChunks; non-streaming ones a full AIMessage.
                if ns or not isinstance(chunk, (AIMessageChunk, AIMessage)):
                    continue
                if (meta or {}).get("lc_source") == "summarization":
                    continue
                for block in _iter_blocks(chunk):
                    if block[0] == "text":
                        r.on_text(block[1])
                    elif block[0] == "reasoning":
                        r.on_reasoning(block[1])
            elif mode == "updates" and isinstance(data, dict):
                for update in data.values():
                    for msg in _update_messages(update):
                        if isinstance(msg, AIMessage):
                            if msg.usage_metadata:
                                self.state.usage.add(dict(msg.usage_metadata))
                            for call in msg.tool_calls:
                                r.on_tool_call(ns, call)
                        elif isinstance(msg, ToolMessage):
                            r.on_tool_result(ns, msg)

    # =========================================================================== approvals
    async def _approve(self, name: str, args: dict[str, Any], summary: str) -> tuple[Decision, str]:
        async with self.approval_lock:
            if self.state.yolo or name in self.state.session_allowed or name in self.state.always_allowed:
                return "once", ""
            r = self.renderer
            if r:
                r.pause()
            try:
                console.print(approval_panel(name, args, self.settings.cwd))
                options: list[tuple[str, str]] = [
                    ("once", "Yes"),
                    ("session", f"Yes, and don't ask again for {name} this session"),
                    ("always", f"Always allow {name} in this project"),
                    ("deny", "No, and tell j4pro what to do differently"),
                ]
                try:
                    decision = await ChoiceInput(
                        message=HTML("<b>Allow this action?</b>"),
                        options=options,
                        style=PT_STYLE,
                        symbol="❯",
                    ).prompt_async()
                except (KeyboardInterrupt, EOFError):
                    decision = "deny"
                feedback = ""
                if decision == "deny":
                    try:
                        feedback = await PromptSession[str]().prompt_async(
                            HTML("<ansiyellow>  feedback (enter to skip) › </ansiyellow>")
                        )
                    except (KeyboardInterrupt, EOFError):
                        feedback = ""
                elif decision == "always":
                    self.state.always_allowed.add(name)
                    self._save_project_permissions()
                return decision, feedback.strip()  # type: ignore[return-value]
            finally:
                if r:
                    r.resume()

    async def _approve_plan(self, plan: str) -> tuple[bool, str]:
        async with self.approval_lock:
            r = self.renderer
            if r:
                r.pause()
            try:
                console.print(plan_panel(plan))
                try:
                    choice = await ChoiceInput(
                        message=HTML("<b>Ready to build?</b>"),
                        options=[
                            ("auto", "Yes, and auto-accept file edits"),
                            ("manual", "Yes, and ask before each edit"),
                            ("no", "No, keep planning (give feedback)"),
                        ],
                        style=PT_STYLE,
                        symbol="❯",
                    ).prompt_async()
                except (KeyboardInterrupt, EOFError):
                    choice = "no"
                if choice == "no":
                    try:
                        feedback = await PromptSession[str]().prompt_async(
                            HTML("<ansiyellow>  what should change? › </ansiyellow>")
                        )
                    except (KeyboardInterrupt, EOFError):
                        feedback = ""
                    return False, feedback.strip()
                if choice == "auto":
                    self.state.session_allowed |= {"write_file", "edit_file"}
                console.print("[ok]⏵ Switched to build mode.[/]")
                return True, ""
            finally:
                if r:
                    r.resume()

    # =========================================================================== shell
    async def run_shell(self, command: str) -> None:
        if not command:
            return
        console.print(Text("! ", style=WARN) + Text(command, style="bold"))
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=self.settings.cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=300)
        except (TimeoutError, asyncio.CancelledError, KeyboardInterrupt):
            proc.kill()
            console.print("[warn]Killed.[/]")
            return
        output = out.decode(errors="replace")
        console.print(Text(output.rstrip() or "(no output)", style=DIM))
        clipped = output[-4000:]
        self.pending_shell.append(
            f"<shell-command>{command}</shell-command>\n<shell-output exit={proc.returncode}>\n"
            f"{clipped}\n</shell-output>"
        )
        console.print("[dim]  (output will be shared with j4pro in your next message)[/]")

    # =========================================================================== commands
    def _builtin_commands(self) -> dict[str, tuple[str, Any]]:
        return {
            "help": ("Show commands and shortcuts", self.cmd_help),
            "clear": ("Start a fresh conversation (frees all context)", self.cmd_clear),
            "new": ("Alias for /clear", self.cmd_clear),
            "compact": ("Summarize the conversation to free context [focus]", self.cmd_compact),
            "context": ("Show context window usage", self.cmd_context),
            "cost": ("Show token usage and cost for this session", self.cmd_cost),
            "model": ("Show or switch model: /model provider:model", self.cmd_model),
            "key": ("Set an API key: /key [provider]", self.cmd_key),
            "plan": ("Switch to plan mode (read-only)", self.cmd_plan),
            "build": ("Switch to build mode", self.cmd_build),
            "mode": ("Show or set mode: /mode plan|build", self.cmd_mode),
            "yolo": ("Toggle auto-approve of all tools", self.cmd_yolo),
            "todos": ("Show the current todo list", self.cmd_todos),
            "resume": ("Resume a previous session: /resume [id]", self.cmd_resume),
            "sessions": ("List recent sessions for this project", self.cmd_sessions),
            "mcp": ("Show MCP servers and tools", self.cmd_mcp),
            "skills": ("List available skills", self.cmd_skills),
            "commands": ("List custom slash commands", self.cmd_commands),
            "permissions": ("Show / reset tool permissions", self.cmd_permissions),
            "memory": ("Edit instructions: /memory [global|project]", self.cmd_memory),
            "init": ("Analyze this repo and write J4PRO.md", self.cmd_init),
            "reload": ("Reload settings, commands, skills", self.cmd_reload),
            "config": ("Show config file locations", self.cmd_config),
            "exit": ("Quit", self.cmd_exit),
            "quit": ("Quit", self.cmd_exit),
        }

    async def run_command(self, text: str) -> bool:
        name, _, args = text[1:].partition(" ")
        args = args.strip()
        if name in self.builtin:
            result = await self.builtin[name][1](args)
            return bool(result)
        if name in self.commands:
            cmd = self.commands[name]
            prompt = cmd.render(args)
            console.print(f"[dim]/{name} ({cmd.scope} command)[/]")
            await self._with_model(cmd.model, prompt)
            return False
        if name in self.skills:
            skill = self.skills[name]
            prompt = (
                f"Use the '{skill.name}' skill for this task. Read {skill.path} first and follow it."
                + (f"\n\nTask: {args}" if args else "")
            )
            await self.run_turn(prompt)
            return False
        console.print(f"[err]Unknown command /{name}.[/] [dim]Try /help.[/]")
        return False

    async def _with_model(self, model: str, prompt: str) -> None:
        if not model or model == self.state.model:
            await self.run_turn(prompt)
            return
        previous = self.state.model
        try:
            await self.cmd_model(model, quiet=True)
            await self.run_turn(prompt)
        finally:
            await self.cmd_model(previous, quiet=True)

    async def cmd_help(self, _: str) -> None:
        console.print("[accent]Commands[/]")
        for name, (desc, _fn) in self.builtin.items():
            if name in ("new", "quit"):
                continue
            console.print(f"  [accent2]/{name:<12}[/] {desc}")
        if self.commands:
            console.print("\n[accent]Custom commands[/]")
            for cmd in self.commands.values():
                console.print(f"  [accent2]/{cmd.name:<12}[/] {cmd.description} [dim]({cmd.scope})[/]")
        if self.skills:
            console.print("\n[accent]Skills[/] [dim](invoke with /name or let j4pro pick them)[/]")
            for skill in self.skills.values():
                console.print(f"  [accent2]/{skill.name:<12}[/] {skill.description[:90]}")
        console.print(
            "\n[accent]Shortcuts[/]\n"
            "  shift+tab   toggle plan / build mode\n"
            "  !command    run a shell command (output is shared next turn)\n"
            "  @path       mention a file (tab completes)\n"
            "  alt+enter   newline   ·   ctrl+c interrupt   ·   ctrl+d exit"
        )

    async def cmd_clear(self, _: str) -> None:
        self.state.new_thread()
        self.first_message_recorded = False
        console.clear()
        console.print("[ok]Started a new conversation.[/]")

    async def cmd_compact(self, args: str) -> None:
        focus = f" Focus the summary on: {args}." if args else ""
        before = self.state.context_tokens
        await self.run_turn(
            "Call the compact_conversation tool now to summarize our conversation so far."
            f"{focus} After it finishes, reply with just 'Compacted.'"
        )
        console.print(f"[dim]Context before: {fmt_tokens(before)} tokens.[/]")

    async def cmd_context(self, _: str) -> None:
        st = self.state
        snapshot = await self.agent.aget_state(self.config)
        messages = (snapshot.values or {}).get("messages", []) if snapshot else []
        width = 40
        filled = round(st.context_fraction * width)
        color = OK if st.context_fraction < 0.5 else WARN if st.context_fraction < 0.75 else ERR
        compact_at = float(self.settings.get("context.compact_at", 0.75))
        console.print(
            Text("  ")
            + Text("█" * filled, style=color)
            + Text("░" * (width - filled), style=DIM)
            + Text(f"  {fmt_tokens(st.context_tokens)} / {fmt_tokens(st.context_window)} ({st.context_fraction:.0%})")
        )
        console.print(
            f"  [dim]{len(messages)} messages in history · auto-compact at {compact_at:.0%} · "
            f"tool output > {self.settings.get('context.tool_output_token_limit')} tokens is offloaded to disk[/]"
        )

    async def cmd_cost(self, _: str) -> None:
        u = self.state.usage
        console.print(f"  input        {u.input_tokens:>12,}")
        console.print(f"  output       {u.output_tokens:>12,}")
        console.print(f"  cache read   {u.cache_read:>12,}")
        console.print(f"  cache write  {u.cache_write:>12,}")
        if u.reasoning:
            console.print(f"  reasoning    {u.reasoning:>12,}")
        cost = self.state.cost()
        if cost is None:
            hint = escape(f'[pricing."{self.state.model}"]')
            console.print(f"  [dim]Add {hint} (input/output USD per 1M tokens) to settings.toml to see cost.[/]")
        else:
            console.print(f"  [accent]cost         ${cost:>11.4f}[/]")

    async def cmd_model(self, args: str, quiet: bool = False) -> None:
        if not args:
            console.print(f"  current model: [accent2]{self.state.model}[/]")
            console.print("  [dim]switch with /model provider:model (tab completes)[/]")
            return
        previous = self.state.model
        if not quiet and not await self.ensure_api_key(args.strip()):
            console.print(f"[dim]  Staying on {previous}.[/]")
            return
        self.state.model = args.strip()
        try:
            self.rebuild_agent()
        except ModelError as exc:
            self.state.model = previous
            console.print(f"[err]{exc}[/]")
            return
        if not quiet:
            from j4pro_code.catalog import remember_model

            remember_model(self.state.model)
            console.print(f"[ok]Model → {self.state.model}[/] [dim](context {fmt_tokens(self.state.context_window)})[/]")

    async def ensure_api_key(self, spec: str, *, force: bool = False) -> bool:
        """Ask for the provider's API key if it is missing. False if the user cancels."""
        env = missing_api_key(spec, self.settings) if not force else api_key_env(spec, self.settings)
        if not env:
            return True
        console.print(f"  [warn]{env}[/] is needed for [accent2]{_esc_markup(spec)}[/].")
        try:
            value = await PromptSession[str]().prompt_async(
                HTML(f"  paste {env} <i>(hidden · saved to ~/.j4pro/.env · enter to skip)</i> › "),
                is_password=True,
            )
        except (KeyboardInterrupt, EOFError):
            return False
        value = value.strip()
        if not value:
            return False
        path = save_api_key(env, value)
        console.print(f"  [ok]✓ Saved {env} to {_tilde(path)}[/]")
        return True

    async def cmd_key(self, args: str) -> None:
        spec = args.strip() or self.state.model
        if ":" not in spec:
            spec = f"{spec}:_"
        if not api_key_env(spec, self.settings):
            console.print("[dim]  This provider doesn't use an API key env var.[/]")
            return
        if await self.ensure_api_key(spec, force=True) and spec.split(":")[0] == self.state.model.split(":")[0]:
            self.rebuild_agent()

    async def cmd_plan(self, _: str) -> None:
        self.state.mode = "plan"
        console.print("[warn]⏸ Plan mode — read-only until you approve a plan.[/]")

    async def cmd_build(self, _: str) -> None:
        self.state.mode = "build"
        console.print("[ok]⏵ Build mode.[/]")

    async def cmd_mode(self, args: str) -> None:
        if args in ("plan", "build"):
            await (self.cmd_plan if args == "plan" else self.cmd_build)("")
        else:
            console.print(f"  mode: {self.state.mode}")

    async def cmd_yolo(self, _: str) -> None:
        self.state.yolo = not self.state.yolo
        state = "[err]ON — tools run without asking[/]" if self.state.yolo else "[ok]off[/]"
        console.print(f"  auto-approve {state}")

    async def cmd_todos(self, _: str) -> None:
        snapshot = await self.agent.aget_state(self.config)
        todos = (snapshot.values or {}).get("todos") if snapshot else None
        if not todos:
            console.print("[dim]  No todos.[/]")
            return
        console.print(render_todos(todos))

    async def cmd_sessions(self, _: str) -> list[dict[str, Any]]:
        from j4pro_code.session import list_sessions

        sessions = list_sessions(self.settings.cwd)
        if not sessions:
            console.print("[dim]  No saved sessions for this directory.[/]")
            return []
        for i, s in enumerate(sessions, 1):
            when = time.strftime("%b %d %H:%M", time.localtime(s["updated"]))
            current = " [ok]●[/]" if s["id"] == self.state.thread_id else ""
            console.print(
                f"  [accent2]{i:>2}[/] [dim]{s['id']}  {when}  {s.get('turns', 0):>3} turns[/]  {s['title']}{current}"
            )
        return sessions

    async def cmd_resume(self, args: str) -> None:
        target: dict[str, Any] | None = None
        if args:
            target = find_session(args)
        else:
            sessions = await self.cmd_sessions("")
            if not sessions:
                return
            try:
                choice = await PromptSession[str]().prompt_async(HTML("<b>  resume # › </b>"))
            except (KeyboardInterrupt, EOFError):
                return
            if choice.strip().isdigit() and 0 < int(choice) <= len(sessions):
                target = sessions[int(choice) - 1]
            else:
                target = find_session(choice.strip())
        if not target:
            console.print("[err]  Session not found.[/]")
            return
        await self.resume_thread(target["id"])

    async def resume_thread(self, thread_id: str) -> None:
        self.state.thread_id = thread_id
        self.first_message_recorded = True
        snapshot = await self.agent.aget_state(self.config)
        messages = (snapshot.values or {}).get("messages", []) if snapshot else []
        console.print(f"[ok]Resumed session {thread_id}[/] [dim]({len(messages)} messages)[/]")
        shown = [m for m in messages if isinstance(m, (HumanMessage, AIMessage)) and m.text.strip()][-6:]
        for msg in shown:
            if isinstance(msg, HumanMessage):
                console.print(Text("❯ ", style=ACCENT) + Text(msg.text.strip()[:300], style="bold"))
            else:
                console.print(Markdown(msg.text.strip()[:1500]))
            console.print()
        last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage) and m.usage_metadata), None)
        if last_ai:
            meta = last_ai.usage_metadata or {}
            self.state.context_tokens = int(meta.get("input_tokens", 0)) + int(meta.get("output_tokens", 0))

    async def cmd_mcp(self, _: str) -> None:
        if not self.mcp.status:
            console.print("[dim]  No MCP servers. Add them to ~/.j4pro/mcp.json or .j4pro/mcp.json:[/]")
            console.print(
                '[dim]  {"mcpServers": {"name": {"command": "npx", "args": ["-y", "pkg"]}}}[/]'
            )
            return
        for s in self.mcp.status.values():
            mark = "[ok]●[/]" if s.ok else "[err]●[/]"
            console.print(f"  {mark} [accent2]{s.name}[/] [dim]{_tilde(Path(s.source)) if s.source else ''}[/]")
            if s.ok:
                console.print(f"    [dim]{', '.join(s.tools) or 'no tools'}[/]")
            else:
                console.print(f"    [err]{s.error}[/]")

    async def cmd_skills(self, _: str) -> None:
        if not self.skills:
            console.print("[dim]  No skills. Add folders with a SKILL.md to ~/.j4pro/skills or .j4pro/skills.[/]")
            return
        for skill in self.skills.values():
            console.print(f"  [accent2]{skill.name}[/] [dim]({skill.scope})[/] {skill.description[:100]}")

    async def cmd_commands(self, _: str) -> None:
        if not self.commands:
            console.print("[dim]  No custom commands. Add markdown files to ~/.j4pro/commands or .j4pro/commands.[/]")
            return
        for cmd in self.commands.values():
            hint = f" {cmd.argument_hint}" if cmd.argument_hint else ""
            console.print(f"  [accent2]/{cmd.name}{hint}[/] {cmd.description} [dim]({cmd.scope}: {_tilde(cmd.path)})[/]")

    async def cmd_permissions(self, args: str) -> None:
        if args == "reset":
            self.state.always_allowed = set(self.settings.get("permissions.allow", []) or [])
            self.state.session_allowed.clear()
            self._save_project_permissions()
            console.print("[ok]  Permissions reset.[/]")
            return
        console.print(f"  always allowed:  {', '.join(sorted(self.state.always_allowed)) or '—'}")
        console.print(f"  this session:    {', '.join(sorted(self.state.session_allowed)) or '—'}")
        console.print(f"  denied:          {', '.join(self.settings.get('permissions.deny', []) or []) or '—'}")
        console.print("  [dim]/permissions reset to clear saved approvals[/]")

    async def cmd_memory(self, args: str) -> None:
        target = HOME_DIR / "J4PRO.md" if args.strip() == "global" else self.settings.cwd / "J4PRO.md"
        if not target.exists():
            target.write_text("# Project instructions\n\n")
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        await asyncio.to_thread(subprocess.call, [*editor.split(), str(target)])
        self.rebuild_agent()
        console.print(f"[ok]  Saved {_tilde(target)}. Instructions reloaded.[/]")

    async def cmd_init(self, _: str) -> None:
        await self.run_turn(
            "Analyze this codebase and create (or improve) a J4PRO.md file in the project root. "
            "It is loaded into every future session, so keep it short (under ~80 lines) and high-signal:\n"
            "- what the project is and how it is organized (key directories)\n"
            "- exact commands to install, build, test, lint and run a single test\n"
            "- code style and conventions that are not obvious from the code\n"
            "- gotchas. Do not list every file. Do not invent commands you haven't verified exist."
        )
        self.rebuild_agent()

    async def cmd_reload(self, _: str) -> None:
        from j4pro_code.config import load_settings

        self.settings = load_settings(self.settings.cwd)
        self.state.allow_commands = list(self.settings.get("permissions.allow_commands", []) or [])
        self.state.pricing = dict(self.settings.get("pricing", {}) or {})
        self.reload_extensions()
        self.rebuild_agent()
        console.print(
            f"[ok]  Reloaded.[/] [dim]{len(self.commands)} commands · {len(self.skills)} skills[/]"
        )

    async def cmd_config(self, _: str) -> None:
        rows = [
            ("global settings", HOME_DIR / "settings.toml"),
            ("project settings", self.settings.project_dir / "settings.toml"),
            ("global instructions", HOME_DIR / "J4PRO.md"),
            ("project instructions", self.settings.cwd / "J4PRO.md"),
            ("mcp", HOME_DIR / "mcp.json"),
            ("commands", HOME_DIR / "commands"),
            ("skills", HOME_DIR / "skills"),
            ("sessions", HOME_DIR / "sessions.db"),
        ]
        for label, path in rows:
            mark = "[ok]✓[/]" if path.exists() else "[dim]·[/]"
            console.print(f"  {mark} {label:<22} [dim]{_tilde(path)}[/]")

    async def cmd_exit(self, _: str) -> bool:
        return True


# =============================================================================== helpers
def _iter_blocks(chunk: AIMessage) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    content = chunk.content
    if isinstance(content, str):
        if content:
            out.append(("text", content))
        return out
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


def _update_messages(update: Any) -> list[Any]:
    if not isinstance(update, dict):
        return []
    messages = update.get("messages")
    if messages is None:
        return []
    value = getattr(messages, "value", messages)  # unwrap Overwrite
    if isinstance(value, list):
        return value
    return [value]


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return _error_text(exc.exceptions[0])
    text = str(exc) or type(exc).__name__
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    lowered = text.lower()
    if status in (401, 403) or "authentication" in lowered or "api key" in lowered or "api_key" in lowered:
        return "Authentication failed — the API key is missing or invalid. Use /key to set it."
    if status == 429 or "rate limit" in lowered:
        return "Rate limited by the provider. Wait a moment and try again."
    return text if len(text) < 800 else text[:800] + "…"


def _tilde(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def _esc_markup(text: str) -> str:
    from rich.markup import escape as _e

    return _e(text)


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
