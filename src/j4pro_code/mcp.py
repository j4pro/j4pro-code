"""MCP servers: read mcp.json files and keep one live session per server.

Accepted format (same shape as Claude Code / Cursor)::

    {
      "mcpServers": {
        "github":  {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
                    "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}"}},
        "docs":    {"type": "http", "url": "https://example.com/mcp",
                    "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"}},
        "legacy":  {"type": "sse", "url": "http://localhost:8000/sse"},
        "off":     {"command": "foo", "disabled": true}
      }
    }
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.tools import BaseTool

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def load_mcp_config(files: list[Path]) -> dict[str, dict[str, Any]]:
    """Merge server definitions; later files override earlier ones by name."""
    servers: dict[str, dict[str, Any]] = {}
    for path in files:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid MCP config {path}: {exc}") from exc
        for name, spec in (data.get("mcpServers") or data.get("servers") or {}).items():
            servers[name] = {**spec, "_source": str(path)}
    return servers


def to_connection(spec: dict[str, Any]) -> dict[str, Any]:
    spec = _expand({k: v for k, v in spec.items() if not k.startswith("_")})
    kind = spec.get("type") or spec.get("transport") or ("stdio" if "command" in spec else "http")
    if kind == "stdio":
        env = {**os.environ, **(spec.get("env") or {})}
        conn: dict[str, Any] = {
            "transport": "stdio",
            "command": spec["command"],
            "args": spec.get("args", []),
            "env": env,
        }
        if cwd := spec.get("cwd"):
            conn["cwd"] = cwd
        return conn
    if kind in ("http", "streamable_http", "streamable-http"):
        return {"transport": "streamable_http", "url": spec["url"], "headers": spec.get("headers")}
    if kind == "sse":
        return {"transport": "sse", "url": spec["url"], "headers": spec.get("headers")}
    if kind in ("ws", "websocket"):
        return {"transport": "websocket", "url": spec["url"]}
    raise ValueError(f"Unknown MCP transport '{kind}'")


@dataclass
class ServerStatus:
    name: str
    ok: bool
    tools: list[str] = field(default_factory=list)
    error: str = ""
    source: str = ""


class MCPManager:
    """Owns the MCP sessions for the lifetime of the REPL."""

    def __init__(self, servers: dict[str, dict[str, Any]]) -> None:
        self.servers = servers
        self.status: dict[str, ServerStatus] = {}
        self.tools: list[BaseTool] = []
        self._stack = AsyncExitStack()

    async def start(self, timeout: float = 30.0) -> list[BaseTool]:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        from langchain_mcp_adapters.tools import load_mcp_tools

        enabled = {n: s for n, s in self.servers.items() if not s.get("disabled")}
        if not enabled:
            return []
        connections: dict[str, Any] = {}
        for name, spec in enabled.items():
            try:
                connections[name] = to_connection(spec)
            except (KeyError, ValueError) as exc:
                self.status[name] = ServerStatus(name, False, error=str(exc), source=spec.get("_source", ""))
        client = MultiServerMCPClient(connections)

        for name in connections:
            source = enabled[name].get("_source", "")
            try:
                session = await asyncio.wait_for(
                    self._stack.enter_async_context(client.session(name)), timeout
                )
                tools = await load_mcp_tools(session, server_name=name, tool_name_prefix=True)
            except Exception as exc:  # noqa: BLE001 - one bad server must not kill the app
                self.status[name] = ServerStatus(name, False, error=_short(exc), source=source)
                continue
            self.tools.extend(tools)
            self.status[name] = ServerStatus(name, True, [t.name for t in tools], source=source)
        return self.tools

    async def close(self) -> None:
        try:
            await self._stack.aclose()
        except Exception:  # noqa: BLE001
            pass


def _short(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return _short(exc.exceptions[0])
    text = str(exc) or type(exc).__name__
    return text.splitlines()[0][:200]
