"""Settings, paths and instruction-file discovery for j4pro code.

Layout::

    ~/.j4pro/
        settings.toml        global settings
        J4PRO.md             global instructions (always loaded)
        mcp.json             global MCP servers
        commands/*.md        global slash commands
        skills/<name>/SKILL.md
        sessions.db          conversation checkpoints
        sessions.json        session index (titles, cwd, model)
        offload/             large tool outputs written to disk

    <project>/
        J4PRO.md / AGENTS.md project instructions
        .j4pro/settings.toml project settings (override global)
        .j4pro/mcp.json      project MCP servers
        .j4pro/commands/*.md project slash commands
        .j4pro/skills/       project skills
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_NAME = "j4pro code"
HOME_DIR = Path(os.environ.get("J4PRO_HOME", Path.home() / ".j4pro")).expanduser()

DEFAULT_SETTINGS: dict[str, Any] = {
    "model": "anthropic:claude-sonnet-4-6",
    # Model used for summarizing old history (cheaper is fine). Empty = main model.
    "summary_model": "",
    "temperature": None,
    "max_tokens": None,
    "context": {
        # Auto-summarize when context reaches this fraction of the model window.
        "compact_at": 0.75,
        # Fraction of the window kept verbatim after summarizing.
        "keep": 0.10,
        # Fallback window size when the model doesn't advertise one.
        "fallback_window": 128_000,
        # Tool results larger than this (tokens) are written to disk instead.
        "tool_output_token_limit": 8_000,
    },
    "permissions": {
        # Tools that never need approval in build mode.
        "allow": [],
        # Tools that are always denied.
        "deny": [],
        # Shell command prefixes that never need approval.
        "allow_commands": [
            "ls", "pwd", "cat", "head", "tail", "wc", "git status", "git diff",
            "git log", "git show", "git branch", "rg", "grep", "find", "which",
            "echo", "tree",
        ],
    },
    "shell": {"timeout": 120, "max_output_bytes": 60_000},
    "web": {"search_provider": "auto", "max_fetch_chars": 20_000},
    "ui": {"show_thinking": True, "compact_tool_output": True},
    # Optional per-model pricing in USD per 1M tokens, e.g.
    # [pricing."anthropic:claude-sonnet-4-6"]
    # input = 3.0
    # output = 15.0
    # cache_read = 0.3
    "pricing": {},
    # Custom OpenAI-compatible providers, e.g.
    # [providers.lmstudio]
    # base_url = "http://localhost:1234/v1"
    # api_key_env = "LMSTUDIO_API_KEY"
    "providers": {},
    # Extra keyword args passed to init_chat_model per provider prefix.
    "model_kwargs": {},
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:  # pragma: no cover - surfaced in UI
        raise ConfigError(f"Could not parse {path}: {exc}") from exc


class ConfigError(RuntimeError):
    """Raised when a settings file is invalid."""


@dataclass
class Settings:
    """Merged settings for one run."""

    cwd: Path
    data: dict[str, Any] = field(default_factory=dict)

    # --- convenience accessors -------------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def model(self) -> str:
        return str(self.data["model"])

    @property
    def project_dir(self) -> Path:
        return self.cwd / ".j4pro"

    # --- discovery -------------------------------------------------------------
    def instruction_files(self) -> list[Path]:
        """Instruction files loaded into the system prompt, global first."""
        files = [HOME_DIR / "J4PRO.md"]
        for name in ("AGENTS.md", "J4PRO.md", ".j4pro/J4PRO.md"):
            files.append(self.cwd / name)
        return files

    def skill_dirs(self) -> list[tuple[Path, str]]:
        dirs = [(HOME_DIR / "skills", "User"), (self.project_dir / "skills", "Project")]
        return [(d, label) for d, label in dirs if d.is_dir()]

    def command_dirs(self) -> list[tuple[Path, str]]:
        dirs = [(HOME_DIR / "commands", "user"), (self.project_dir / "commands", "project")]
        return [(d, label) for d, label in dirs if d.is_dir()]

    def mcp_files(self) -> list[Path]:
        return [HOME_DIR / "mcp.json", self.project_dir / "mcp.json", self.cwd / ".mcp.json"]


def load_settings(cwd: Path | None = None) -> Settings:
    cwd = (cwd or Path.cwd()).resolve()
    data = _deep_merge(DEFAULT_SETTINGS, _load_toml(HOME_DIR / "settings.toml"))
    data = _deep_merge(data, _load_toml(cwd / ".j4pro" / "settings.toml"))
    if env_model := os.environ.get("J4PRO_MODEL"):
        data["model"] = env_model
    return Settings(cwd=cwd, data=data)


DEFAULT_GLOBAL_INSTRUCTIONS = """\
# Global instructions for j4pro code

These instructions apply to every project. Edit freely.

- Be concise. Prefer small, focused changes.
- Explain risky operations before running them.
"""

DEFAULT_SETTINGS_TOML = """\
# j4pro code settings. Project settings in .j4pro/settings.toml override these.

# Any LangChain `provider:model` string, e.g.
#   anthropic:claude-sonnet-4-6   openai:gpt-5.5   google_genai:gemini-2.5-pro
#   ollama:qwen3-coder            groq:llama-3.3-70b-versatile
#   mistralai:mistral-large-latest bedrock_converse:...   openrouter:anthropic/claude-sonnet-4.6
model = "anthropic:claude-sonnet-4-6"

[context]
compact_at = 0.75            # auto-summarize at 75% of the context window
keep = 0.10                  # keep the most recent 10% verbatim
tool_output_token_limit = 8000

[permissions]
allow = []                   # tool names that never ask, e.g. ["write_file", "edit_file"]
deny = []

# [providers.lmstudio]       # any OpenAI-compatible server → model = "lmstudio:<model>"
# base_url = "http://localhost:1234/v1"
# api_key_env = "LMSTUDIO_API_KEY"

# [pricing."anthropic:claude-sonnet-4-6"]   # USD per 1M tokens, enables cost display
# input = 3.0
# output = 15.0
# cache_read = 0.3
"""


def ensure_home() -> None:
    """Create ~/.j4pro with starter files on first run."""
    HOME_DIR.mkdir(parents=True, exist_ok=True)
    for sub in ("commands", "skills", "offload"):
        (HOME_DIR / sub).mkdir(exist_ok=True)
    instructions = HOME_DIR / "J4PRO.md"
    if not instructions.exists():
        instructions.write_text(DEFAULT_GLOBAL_INSTRUCTIONS)
    settings = HOME_DIR / "settings.toml"
    if not settings.exists():
        settings.write_text(DEFAULT_SETTINGS_TOML)
