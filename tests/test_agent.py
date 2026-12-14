from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from tests.conftest import ScriptedModel


def _call(name: str, args: dict[str, Any], cid: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": cid, "type": "tool_call"}])


async def _run(agent: Any, text: str, thread: str = "t1") -> dict[str, Any]:
    return await agent.ainvoke(
        {"messages": [HumanMessage(content=text)]},
        {"configurable": {"thread_id": thread}, "recursion_limit": 50},
    )


def _setup(project: Path, model: ScriptedModel, **state_kwargs: Any):
    from langgraph.checkpoint.memory import InMemorySaver

    from j4pro_code.agent import build_agent
    from j4pro_code.config import load_settings
    from j4pro_code.session import SessionState

    settings = load_settings(project)
    state = SessionState(model="scripted:x", cwd=project, **state_kwargs)
    agent, _ = build_agent(settings, state, checkpointer=InMemorySaver(), model=model)
    return agent, state, settings


async def test_build_mode_write_requires_approval(j4home: Path, project: Path) -> None:
    target = project / "new.txt"
    model = ScriptedModel(
        responses=[
            _call("write_file", {"file_path": str(target), "content": "hi\n"}, "c1"),
            AIMessage(content="wrote it"),
        ]
    )
    agent, state, _ = _setup(project, model)
    asked: list[str] = []

    async def approve(name: str, args: dict[str, Any], summary: str):
        asked.append(name)
        return "once", ""

    state.approve = approve
    result = await _run(agent, "make a file")
    assert asked == ["write_file"]
    assert target.read_text() == "hi\n"
    assert result["messages"][-1].content == "wrote it"
    assert state.context_tokens == 1050


async def test_denied_write_does_not_touch_disk(j4home: Path, project: Path) -> None:
    target = project / "nope.txt"
    model = ScriptedModel(
        responses=[
            _call("write_file", {"file_path": str(target), "content": "x"}, "c1"),
            AIMessage(content="ok"),
        ]
    )
    agent, state, _ = _setup(project, model)

    async def deny(name: str, args: dict[str, Any], summary: str):
        return "deny", "use a different name"

    state.approve = deny
    result = await _run(agent, "make a file")
    assert not target.exists()
    tool_msgs = [m for m in result["messages"] if m.type == "tool"]
    assert "use a different name" in tool_msgs[0].content


async def test_plan_mode_hides_and_blocks_writes(j4home: Path, project: Path) -> None:
    target = project / "plan.txt"
    model = ScriptedModel(
        responses=[
            _call("write_file", {"file_path": str(target), "content": "x"}, "c1"),
            _call("execute", {"command": "rm -rf /tmp/whatever"}, "c2"),
            _call("execute", {"command": "ls"}, "c3"),
            AIMessage(content="here is my analysis"),
        ]
    )
    agent, state, _ = _setup(project, model, mode="plan")
    result = await _run(agent, "plan something")
    assert not target.exists()
    assert "write_file" not in model.seen_tools[0]
    assert "exit_plan_mode" in model.seen_tools[0]
    tool_msgs = [m for m in result["messages"] if m.type == "tool"]
    assert "Plan mode" in tool_msgs[0].content
    assert "read-only" in tool_msgs[1].content
    assert "hello.txt" in tool_msgs[2].content  # read-only ls actually ran
    system = model.seen_messages[0][0]
    assert "PLAN MODE" in str(system.content)


async def test_exit_plan_mode_switches_to_build(j4home: Path, project: Path) -> None:
    target = project / "built.txt"
    model = ScriptedModel(
        responses=[
            _call("exit_plan_mode", {"plan": "1. write built.txt"}, "c1"),
            _call("write_file", {"file_path": str(target), "content": "ok"}, "c2"),
            AIMessage(content="done"),
        ]
    )
    agent, state, _ = _setup(project, model, mode="plan")
    plans: list[str] = []

    async def approve_plan(plan: str):
        plans.append(plan)
        return True, ""

    async def approve(name: str, args: dict[str, Any], summary: str):
        return "once", ""

    state.approve_plan = approve_plan
    state.approve = approve
    await _run(agent, "do it")
    assert plans == ["1. write built.txt"]
    assert state.mode == "build"
    assert target.read_text() == "ok"
    assert "write_file" in model.seen_tools[1]


async def test_instruction_files_reach_system_prompt(j4home: Path, project: Path) -> None:
    (j4home / "J4PRO.md").write_text("GLOBAL-RULE-42")
    (project / "J4PRO.md").write_text("PROJECT-RULE-7")
    model = ScriptedModel(responses=[AIMessage(content="hi")])
    agent, _, _ = _setup(project, model)
    await _run(agent, "hello")
    system = str(model.seen_messages[0][0].content)
    assert "GLOBAL-RULE-42" in system
    assert "PROJECT-RULE-7" in system


async def test_session_allow_skips_second_prompt(j4home: Path, project: Path) -> None:
    model = ScriptedModel(
        responses=[
            _call("write_file", {"file_path": str(project / "a.txt"), "content": "a"}, "c1"),
            _call("write_file", {"file_path": str(project / "b.txt"), "content": "b"}, "c2"),
            AIMessage(content="done"),
        ]
    )
    agent, state, _ = _setup(project, model)
    asked: list[str] = []

    async def approve(name: str, args: dict[str, Any], summary: str):
        asked.append(name)
        return "session", ""

    state.approve = approve
    await _run(agent, "two files")
    assert asked == ["write_file"]
    assert (project / "b.txt").read_text() == "b"


async def test_large_tool_output_is_offloaded(j4home: Path, project: Path) -> None:
    big = project / "big.txt"
    big.write_text("\n".join(f"line {i} " + "x" * 80 for i in range(4000)))
    model = ScriptedModel(
        responses=[
            _call("execute", {"command": f"cat {big}"}, "c1"),
            AIMessage(content="done"),
        ]
    )
    agent, state, settings = _setup(project, model)
    result = await _run(agent, "show")
    tool_msg = next(m for m in result["messages"] if m.type == "tool")
    assert len(str(tool_msg.content)) < 60_000
    from j4pro_code.agent import offload_dir

    assert str(offload_dir(project)) in str(tool_msg.content) or "truncated" in str(tool_msg.content).lower()


async def test_auto_compaction_summarizes_old_history(j4home: Path, project: Path) -> None:
    (project / ".j4pro").mkdir()
    (project / ".j4pro" / "settings.toml").write_text("[context]\ncompact_at = 0.02\nkeep = 0.005\n")
    filler = "word " * 600
    model = ScriptedModel(
        responses=[AIMessage(content=f"answer one {filler}"), AIMessage(content=f"answer two {filler}")]
        + [AIMessage(content="SUMMARY-OF-EARLIER-WORK")]
        + [AIMessage(content="answer three")]
    )
    agent, state, _ = _setup(project, model)
    await _run(agent, f"first {filler}")
    await _run(agent, f"second {filler}")
    await _run(agent, "third")
    last_prompt = " ".join(str(m.content) for m in model.seen_messages[-1])
    assert "SUMMARY-OF-EARLIER-WORK" in last_prompt
    assert "answer one" not in last_prompt


async def test_subagent_writes_also_need_approval(j4home: Path, project: Path) -> None:
    target = project / "from_sub.txt"
    model = ScriptedModel(
        responses=[
            _call("task", {"description": "write the file", "subagent_type": "general-purpose"}, "m1"),
            _call("write_file", {"file_path": str(target), "content": "sub"}, "s1"),
            AIMessage(content="sub done"),
            AIMessage(content="main done"),
        ]
    )
    agent, state, _ = _setup(project, model)
    asked: list[str] = []

    async def deny(name: str, args: dict[str, Any], summary: str):
        asked.append(name)
        return "deny", ""

    state.approve = deny
    await _run(agent, "delegate")
    assert asked == ["write_file"]
    assert not target.exists()
