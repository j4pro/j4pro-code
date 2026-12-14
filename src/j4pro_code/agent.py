"""Assemble the j4pro deep agent."""

from __future__ import annotations

import datetime as _dt
import hashlib
import platform
import subprocess
from pathlib import Path
from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, LocalShellBackend
from deepagents.middleware.filesystem import FilesystemMiddleware
from deepagents.middleware.subagents import DEFAULT_GENERAL_PURPOSE_DESCRIPTION, DEFAULT_SUBAGENT_PROMPT
from deepagents.middleware.summarization import (
    SummarizationMiddleware,
    SummarizationToolMiddleware,
    compute_summarization_defaults,
)
from langchain.agents.middleware import ModelRetryMiddleware, TodoListMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

from j4pro_code.config import HOME_DIR, Settings
from j4pro_code.middleware import J4ProMiddleware
from j4pro_code.models import catalog_pricing, context_window, load_model
from j4pro_code.session import SessionState
from j4pro_code.tools import make_plan_tools, make_web_tools

SYSTEM_PROMPT = """\
You are j4pro code, an interactive terminal coding agent. You help the user with
software engineering tasks: writing and fixing code, explaining codebases, running
commands, researching on the web.

# Environment
- Working directory: {cwd}
- Platform: {platform}
- Date: {date}
- Git repository: {is_git}
File tools take real paths. Prefer absolute paths under the working directory.

# How to work
- Be concise and direct. Output is rendered as markdown in a terminal.
- Read before you edit. Make the smallest change that fully solves the task, and
  follow the existing style of the codebase.
- For multi-step work, track progress with `write_todos`; keep exactly one item
  in progress and mark items done as you go.
- Use `grep`/`glob` to locate code instead of reading whole directories. Read files
  in ranges when they are large.
- Delegate broad research or independent sub-tasks to the `task` tool to keep your
  own context small.
- Verify your work (run tests, linters or the program) when it is practical.
- Never commit, push or do destructive operations unless the user asked for it.
- When a tool result says it was saved to a file, read only the parts you need.
- If the user rejects a tool call, don't retry it; adjust or ask.

# Narrate as you go
- Before each group of tool calls, write one short sentence (under ~15 words) saying
  what you are about to do and why, e.g. "Checking how the parser handles empty input."
  The UI shows these as step notes, so keep them brief; skip them for trivial repeats.
- Share a key finding in one line when it changes your approach.

# Finish with a summary
When a task involved tool calls, end with a short wrap-up: what you changed (files and
the gist of each change), how you verified it, and anything left for the user. Use a few
bullets, not a long report. For pure questions, just answer.
"""


def _is_git(cwd: Path) -> bool:
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "--is-inside-work-tree"],
                cwd=cwd,
                capture_output=True,
                timeout=3,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def _should_retry(exc: Exception) -> bool:
    """Retry transient provider errors only — never auth, bad-request or config errors."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and status in {400, 401, 403, 404, 413, 422}:
        return False
    return not isinstance(exc, (TypeError, ValueError, KeyError, ImportError, NotImplementedError))


def build_system_prompt(cwd: Path) -> str:
    return SYSTEM_PROMPT.format(
        cwd=cwd,
        platform=f"{platform.system()} {platform.release()}",
        date=_dt.date.today().isoformat(),
        is_git="yes" if _is_git(cwd) else "no",
    )


def build_agent(
    settings: Settings,
    state: SessionState,
    *,
    extra_tools: list[BaseTool] | None = None,
    checkpointer: Any = None,
    model: BaseChatModel | None = None,
) -> tuple[Any, BaseChatModel]:
    """Create the compiled agent graph for the current settings and session."""
    model = model or load_model(state.model, settings)
    state.context_window = context_window(model, settings, state.model)
    if state.model not in state.pricing and (price := catalog_pricing(state.model)):
        state.pricing[state.model] = price
    if not state.allow_commands:
        state.allow_commands = list(settings.get("permissions.allow_commands", []) or [])

    shell = LocalShellBackend(
        root_dir=settings.cwd,
        virtual_mode=False,
        timeout=int(settings.get("shell.timeout", 120)),
        max_output_bytes=int(settings.get("shell.max_output_bytes", 60_000)),
        inherit_env=True,
    )
    # Offloaded tool output and evicted history go to ~/.j4pro/offload/<project>/,
    # never into the user's repository.
    backend = CompositeBackend(default=shell, routes={}, artifacts_root=str(offload_dir(settings.cwd)))

    # --- token & memory management ---------------------------------------------------
    defaults = compute_summarization_defaults(model)
    has_window = bool((getattr(model, "profile", None) or {}).get("max_input_tokens"))
    compact_at = float(settings.get("context.compact_at", 0.75))
    keep = float(settings.get("context.keep", 0.10))
    if has_window:
        trigger: Any = ("fraction", compact_at)
        keep_size: Any = ("fraction", keep)
    else:
        window = state.context_window
        trigger = ("tokens", int(window * compact_at))
        keep_size = ("tokens", int(window * keep))
    summary_spec = settings.get("summary_model") or ""
    summary_model = load_model(summary_spec, settings) if summary_spec else model
    summarization = SummarizationMiddleware(
        summary_model,
        backend=backend,
        trigger=trigger,
        keep=keep_size,
        truncate_args_settings=defaults.get("truncate_args_settings"),
    )
    filesystem = FilesystemMiddleware(
        backend=backend,
        tool_token_limit_before_evict=int(settings.get("context.tool_output_token_limit", 8000)),
    )

    deny = list(settings.get("permissions.deny", []) or [])
    main_guard = J4ProMiddleware(state, deny)
    sub_guard = J4ProMiddleware(state, deny, track_context=False)

    tools: list[BaseTool] = [
        *make_web_tools(
            settings.get("web.search_provider", "auto"),
            int(settings.get("web.max_fetch_chars", 20_000)),
        ),
        *make_plan_tools(state),
        *(extra_tools or []),
    ]

    memory = [str(p) for p in settings.instruction_files()]
    skills = [str(d) for d, _ in settings.skill_dirs()] or None

    general_purpose: dict[str, Any] = {
        "name": "general-purpose",
        "description": DEFAULT_GENERAL_PURPOSE_DESCRIPTION,
        "system_prompt": DEFAULT_SUBAGENT_PROMPT,
        "model": model,
        "tools": [t for t in tools if t.name != "exit_plan_mode"],
        "middleware": [TodoListMiddleware(), sub_guard],
    }
    if skills:
        general_purpose["skills"] = skills

    agent = create_deep_agent(
        model=model,
        tools=tools,
        system_prompt=build_system_prompt(settings.cwd),
        middleware=[
            filesystem,
            summarization,
            SummarizationToolMiddleware(summarization),
            TodoListMiddleware(),
            ModelRetryMiddleware(max_retries=2, retry_on=_should_retry, on_failure="error"),
            main_guard,
        ],
        subagents=[general_purpose],
        skills=skills,
        memory=memory,
        backend=backend,
        checkpointer=checkpointer,
        name="j4pro",
    )
    return agent, model


def offload_dir(cwd: Path) -> Path:
    digest = hashlib.sha1(str(cwd).encode()).hexdigest()[:10]
    path = HOME_DIR / "offload" / f"{cwd.name}-{digest}"
    path.mkdir(parents=True, exist_ok=True)
    return path
