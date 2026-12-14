"""Non-interactive mode: `j4pro -p "prompt"` prints the final answer and exits."""

from __future__ import annotations

import sys
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from j4pro_code.agent import build_agent
from j4pro_code.config import HOME_DIR, Settings
from j4pro_code.mcp import MCPManager, load_mcp_config
from j4pro_code.session import Decision, SessionState, record_session


async def run_headless(settings: Settings, state: SessionState, prompt: str, *, verbose: bool = False) -> int:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    async def deny(name: str, args: dict[str, Any], summary: str) -> tuple[Decision, str]:
        print(f"[j4pro] denied (non-interactive, use --yolo): {summary}", file=sys.stderr)
        return "deny", "Running non-interactively; this action needs --yolo."

    async def plan_ok(plan: str) -> tuple[bool, str]:
        print(plan)
        return False, "Non-interactive run: stop after presenting the plan."

    state.approve = deny
    state.approve_plan = plan_ok
    state.allow_commands = list(settings.get("permissions.allow_commands", []) or [])

    mcp = MCPManager(load_mcp_config(settings.mcp_files()))
    tools = await mcp.start() if mcp.servers else []
    try:
        async with AsyncSqliteSaver.from_conn_string(str(HOME_DIR / "sessions.db")) as saver:
            agent, _ = build_agent(settings, state, extra_tools=tools, checkpointer=saver)
            record_session(state, prompt)
            config = {"configurable": {"thread_id": state.thread_id}, "recursion_limit": 500}
            final = ""
            async for ns, _mode, data in agent.astream(
                {"messages": [HumanMessage(content=prompt)]},
                config,
                stream_mode=["updates"],
                subgraphs=True,
            ):
                if not isinstance(data, dict):
                    continue
                for update in data.values():
                    messages = update.get("messages") if isinstance(update, dict) else None
                    messages = getattr(messages, "value", messages) or []
                    for msg in messages if isinstance(messages, list) else [messages]:
                        if isinstance(msg, AIMessage):
                            if msg.usage_metadata:
                                state.usage.add(dict(msg.usage_metadata))
                            if verbose:
                                for call in msg.tool_calls:
                                    print(f"[tool] {call['name']} {call.get('args')}", file=sys.stderr)
                            if not ns and msg.text and not msg.tool_calls:
                                final = msg.text
            state.turns += 1
            record_session(state)
            print(final)
            if verbose:
                u = state.usage
                print(f"[j4pro] tokens in={u.input_tokens} out={u.output_tokens} session={state.thread_id}", file=sys.stderr)
            return 0
    finally:
        await mcp.close()
