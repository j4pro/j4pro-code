"""Drive the full-screen UI with Textual's pilot and a scripted model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from tests.conftest import ScriptedModel
from tests.test_catalog import SAMPLE


def _call(name, args, cid):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": cid, "type": "tool_call"}])


async def _wait(pilot, cond, tries: int = 60) -> bool:
    for _ in range(tries):
        await pilot.pause(0.05)
        if cond():
            return True
    return False


@pytest.fixture
def tui(j4home: Path, project: Path, monkeypatch: pytest.MonkeyPatch):
    import j4pro_code.catalog as cat
    import j4pro_code.engine as eng
    from j4pro_code.agent import build_agent
    from j4pro_code.config import load_settings
    from j4pro_code.session import SessionState
    from j4pro_code.tui.app import J4ProApp

    cat.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    cat.CACHE_FILE.write_text(json.dumps(SAMPLE))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "x")
    monkeypatch.delenv("ACME_API_KEY", raising=False)
    (project / "app.py").write_text("print('hi')\n")
    model = ScriptedModel(responses=[
        _call("edit_file", {"file_path": str(project / "app.py"), "old_string": "print('hi')",
                            "new_string": "print('yo')"}, "c1"),
        AIMessage(content="Done **editing**."),
    ])
    monkeypatch.setattr(eng, "build_agent", lambda s, st, **kw: build_agent(s, st, **{**kw, "model": model}))
    engine = eng.Engine(load_settings(project), SessionState(model="deepseek:deepseek-chat", cwd=project))
    return J4ProApp(engine), project


async def test_turn_with_approval(tui) -> None:
    from j4pro_code.tui.dialogs import ApprovalDialog
    from j4pro_code.tui.widgets import AssistantMessage, ToolCall

    app, project = tui
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait(pilot, lambda: app.engine.agent is not None)
        await pilot.press(*"edit it", "enter")
        assert await _wait(pilot, lambda: isinstance(app.screen, ApprovalDialog))
        await pilot.press("y")
        assert await _wait(pilot, lambda: not app.working)
        assert (project / "app.py").read_text() == "print('yo')\n"
        assert app.query(ToolCall) and app.query(AssistantMessage)
        assert "app.py" in app.modified


async def test_model_picker_connects_provider(tui) -> None:
    from j4pro_code.tui.dialogs import KeyDialog, PickerDialog

    app, _ = tui
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait(pilot, lambda: app.engine.agent is not None)
        await pilot.press("ctrl+o")
        assert await _wait(pilot, lambda: isinstance(app.screen, PickerDialog))
        await pilot.press(*"acme", "enter")
        assert await _wait(pilot, lambda: isinstance(app.screen, KeyDialog))
        await pilot.press(*"k123", "enter")
        assert await _wait(pilot, lambda: app.state.model == "acme:acme-1")
        assert app.state.context_window == 64000
        from j4pro_code.catalog import recent_models

        assert recent_models()[0] == "acme:acme-1"


async def test_mode_toggle_and_slash_menu(tui) -> None:
    app, _ = tui
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait(pilot, lambda: app.engine.agent is not None)
        await pilot.press("tab")
        assert app.state.mode == "plan"
        await pilot.press("/", "y", "o")
        await pilot.pause(0.1)
        assert app.query_one("#slash-menu").has_class("visible")
        await pilot.press("enter")
        assert await _wait(pilot, lambda: app.state.yolo)


async def test_thinking_steps_and_run_summary(j4home: Path, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import j4pro_code.catalog as cat
    import j4pro_code.engine as eng
    from j4pro_code.agent import build_agent
    from j4pro_code.config import load_settings
    from j4pro_code.session import SessionState
    from j4pro_code.tui.app import J4ProApp
    from j4pro_code.tui.widgets import AssistantMessage, ChangedFiles, Reasoning, StepNote

    cat.CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    cat.CACHE_FILE.write_text(json.dumps(SAMPLE))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "x")
    (project / "notes.txt").write_text("hello\n")
    model = ScriptedModel(responses=[
        AIMessage(content=[{"type": "thinking", "thinking": "I should read the notes first. Then answer."},
                           {"type": "text", "text": "Reading the notes file."}],
                  tool_calls=[{"name": "read_file", "args": {"file_path": str(project / "notes.txt")},
                               "id": "r1", "type": "tool_call"}]),
        AIMessage(content="- **notes.txt** says hello\n- Nothing changed"),
    ])
    monkeypatch.setattr(eng, "build_agent", lambda s, st, **kw: build_agent(s, st, **{**kw, "model": model}))
    engine = eng.Engine(load_settings(project), SessionState(model="deepseek:deepseek-chat", cwd=project))
    app = J4ProApp(engine)
    async with app.run_test(size=(120, 40)) as pilot:
        await _wait(pilot, lambda: app.engine.agent is not None)
        await pilot.press(*"what do the notes say", "enter")
        assert await _wait(pilot, lambda: app.turns == 1 and not app.working)
        reasoning = app.query_one(Reasoning)
        assert reasoning.done and "thought" in str(reasoning.render())
        assert "Reading the notes file." in str(app.query_one(StepNote).render())
        assert app.query(AssistantMessage)  # the final wrap-up stays a full message
        assert app.turn is not None and app.turn.counts.get("read") == 1
        assert not app.query(ChangedFiles)  # a read-only turn lists no changed files


def test_list_results_are_parsed(tmp_path: Path) -> None:
    from j4pro_code.tui.widgets import ToolCall, path_list

    tool = ToolCall("glob", {"pattern": "*.md"}, tmp_path)
    tool.state, tool.result = "done", str([f"{tmp_path}/README.md", f"{tmp_path}/docs/a.md",
                                          f"{tmp_path}/.venv/lib/x/NOTICE.md"])
    assert tool.items() == ["README.md", "docs/a.md", ".venv/lib/x/NOTICE.md"]
    assert tool._summary().plain == "3 files"
    listed = path_list(tool.items())
    assert listed is not None
    assert "README.md" in listed.plain and "NOTICE" not in listed.plain and "1 in .venv/caches hidden" in listed.plain
    grep = ToolCall("grep", {"pattern": "x"}, tmp_path)
    grep.state, grep.result = "done", f"{tmp_path}/a.py\n{tmp_path}/b.py\n"
    assert grep._summary().plain == "2 matches"
    empty = ToolCall("ls", {"path": "src"}, tmp_path)
    empty.state, empty.result = "done", "No files found"
    assert empty.items() == [] and empty._summary().plain == "0 items"


async def test_sidebar_auto_and_toggle(tui) -> None:
    from j4pro_code.tui.sidebar import Sidebar

    app, _ = tui
    async with app.run_test(size=(160, 44)) as pilot:
        await _wait(pilot, lambda: app.engine.agent is not None)
        bar = app.query_one(Sidebar)
        assert bar.display  # wide terminal: shown automatically
        await pilot.press(*"edit it", "enter")
        for _ in range(80):
            await pilot.pause(0.05)
            if app.screen is not app.screen_stack[0]:
                await pilot.press("y")
            if not app.working and app.turns:
                break
        await pilot.pause(0.2)
        assert app.turns == 1 and "app.py" in app.file_stats
        from j4pro_code.tui.widgets import ChangedFiles

        listed = app.query_one(ChangedFiles).content
        assert "Changed files: 1" in str(listed.renderables[0])
        assert bar.cards["files"].display and bar.cards["activity"].display
        await pilot.press("ctrl+b")
        assert not bar.display
        await pilot.press("ctrl+b")
        assert bar.display
        app.sidebar_pref = None  # back to automatic
        await pilot.resize_terminal(100, 40)
        await pilot.pause(0.2)
        assert not bar.display  # narrow terminal: hidden


def test_empty_code_fences_are_dropped() -> None:
    from j4pro_code.tui.widgets import strip_empty_fences

    assert strip_empty_fences("Code map: cli.py\n\n```\n```") == "Code map: cli.py"
    assert strip_empty_fences("done\n\n```bash\n\n```\nnext") == "done\n\nnext"
    assert strip_empty_fences("tail\n\n```") == "tail"  # dangling opener
    kept = "a\n\n```py\nx = 1\n```"
    assert strip_empty_fences(kept) == kept
