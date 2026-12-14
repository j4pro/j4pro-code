"""Mutable per-session state shared by the UI, middleware and tools."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from j4pro_code.config import HOME_DIR

Mode = Literal["build", "plan"]
Decision = Literal["once", "session", "always", "deny"]

# Approval callback: (tool_name, args, summary) -> decision (+ optional feedback text)
ApprovalFn = Callable[[str, dict[str, Any], str], Awaitable[tuple[Decision, str]]]
PlanApprovalFn = Callable[[str], Awaitable[tuple[bool, str]]]


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0

    def add(self, meta: dict[str, Any] | None) -> None:
        if not meta:
            return
        self.input_tokens += int(meta.get("input_tokens") or 0)
        self.output_tokens += int(meta.get("output_tokens") or 0)
        details = meta.get("input_token_details") or {}
        self.cache_read += int(details.get("cache_read") or 0)
        self.cache_write += int(details.get("cache_creation") or 0)
        out_details = meta.get("output_token_details") or {}
        self.reasoning += int(out_details.get("reasoning") or 0)

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class SessionState:
    model: str
    cwd: Path
    mode: Mode = "build"
    yolo: bool = False
    thread_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    session_allowed: set[str] = field(default_factory=set)
    always_allowed: set[str] = field(default_factory=set)
    denied: set[str] = field(default_factory=set)
    allow_commands: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    context_tokens: int = 0  # size of the last prompt sent by the main agent
    context_window: int = 128_000
    turns: int = 0
    approve: ApprovalFn | None = None
    approve_plan: PlanApprovalFn | None = None
    pricing: dict[str, Any] = field(default_factory=dict)

    @property
    def context_fraction(self) -> float:
        return min(1.0, self.context_tokens / max(1, self.context_window))

    def cost(self) -> float | None:
        price = self.pricing.get(self.model)
        if not price:
            return None
        u = self.usage
        uncached = max(0, u.input_tokens - u.cache_read - u.cache_write)
        return (
            uncached * float(price.get("input", 0))
            + u.cache_read * float(price.get("cache_read", price.get("input", 0)))
            + u.cache_write * float(price.get("cache_write", price.get("input", 0)))
            + u.output_tokens * float(price.get("output", 0))
        ) / 1_000_000

    def new_thread(self) -> None:
        self.thread_id = uuid.uuid4().hex[:12]
        self.context_tokens = 0
        self.turns = 0


# --- session index -------------------------------------------------------------------

INDEX_FILE = HOME_DIR / "sessions.json"


def _read_index() -> list[dict[str, Any]]:
    try:
        return json.loads(INDEX_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return []


def record_session(state: SessionState, first_message: str | None = None) -> None:
    """Insert/update the session in the index used by /resume."""
    entries = _read_index()
    now = time.time()
    for entry in entries:
        if entry["id"] == state.thread_id:
            entry["updated"] = now
            entry["model"] = state.model
            entry["turns"] = state.turns
            break
    else:
        title = (first_message or "untitled").strip().splitlines()[0][:80] if first_message else "untitled"
        entries.append(
            {
                "id": state.thread_id,
                "cwd": str(state.cwd),
                "title": title,
                "model": state.model,
                "created": now,
                "updated": now,
                "turns": state.turns,
            }
        )
    entries.sort(key=lambda e: e["updated"], reverse=True)
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(entries[:500], indent=1))


def list_sessions(cwd: Path | None = None, limit: int = 20) -> list[dict[str, Any]]:
    entries = _read_index()
    if cwd is not None:
        entries = [e for e in entries if e.get("cwd") == str(cwd)]
    return entries[:limit]


def find_session(prefix: str) -> dict[str, Any] | None:
    for entry in _read_index():
        if entry["id"].startswith(prefix):
            return entry
    return None
