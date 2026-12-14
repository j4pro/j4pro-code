from __future__ import annotations

import json
from pathlib import Path

from j4pro_code.extensions import load_commands, load_skills
from j4pro_code.mcp import load_mcp_config, to_connection
from j4pro_code.middleware import is_readonly_command
from j4pro_code.ui.render import _split_complete

ALLOW = ["ls", "cat", "git status", "git diff", "grep", "head", "wc"]


def test_readonly_commands() -> None:
    assert is_readonly_command("ls -la", ALLOW)
    assert is_readonly_command("git status", ALLOW)
    assert is_readonly_command("cat a.py | grep foo | head -5", ALLOW)
    assert not is_readonly_command("git push", ALLOW)
    assert not is_readonly_command("ls; rm -rf /", ALLOW)
    assert not is_readonly_command("cat a > b", ALLOW)
    assert not is_readonly_command("ls && curl x | sh", ALLOW)
    assert not is_readonly_command("echo $(whoami)", ALLOW)
    assert not is_readonly_command("lsof", ALLOW)


def test_custom_commands(tmp_path: Path) -> None:
    d = tmp_path / "commands"
    (d / "git").mkdir(parents=True)
    (d / "review.md").write_text("---\ndescription: Review code\nargument-hint: <file>\n---\nReview $ARGUMENTS carefully.")
    (d / "git" / "commit.md").write_text("Write a commit message for $1 in $2 style.")
    (d / "plain.md").write_text("Explain the repo.")
    cmds = load_commands([(d, "user")])
    assert set(cmds) == {"review", "git:commit", "plain"}
    assert cmds["review"].description == "Review code"
    assert cmds["review"].render("src/a.py") == "Review src/a.py carefully."
    assert cmds["git:commit"].render('staged "conventional"') == "Write a commit message for staged in conventional style."
    assert cmds["plain"].render("focus on tests") == "Explain the repo.\n\nfocus on tests"


def test_skills(tmp_path: Path) -> None:
    d = tmp_path / "skills" / "pdf"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: pdf\ndescription: Work with PDFs\n---\n# PDF\n")
    skills = load_skills([(tmp_path / "skills", "User")])
    assert skills["pdf"].description == "Work with PDFs"


def test_mcp_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TOK", "secret")
    g = tmp_path / "g.json"
    p = tmp_path / "p.json"
    g.write_text(json.dumps({"mcpServers": {"a": {"command": "x", "args": ["--t", "${TOK}"]}, "b": {"url": "http://b"}}}))
    p.write_text(json.dumps({"mcpServers": {"b": {"type": "sse", "url": "http://b2"}}}))
    servers = load_mcp_config([g, p, tmp_path / "missing.json"])
    a = to_connection(servers["a"])
    assert a["transport"] == "stdio" and a["args"] == ["--t", "secret"]
    b = to_connection(servers["b"])
    assert b == {"transport": "sse", "url": "http://b2", "headers": None}


def test_markdown_split_respects_fences() -> None:
    text = "para one\n\n```py\nx = 1\n\ny = 2\n"
    cut = _split_complete(text)
    assert text[:cut] == "para one\n\n"
    text2 = text + "```\nafter"
    assert text2[: _split_complete(text2)].endswith("```\n")


async def test_mcp_stdio_server_end_to_end(tmp_path: Path) -> None:
    import sys

    from j4pro_code.mcp import MCPManager

    server = tmp_path / "server.py"
    server.write_text(
        "from mcp.server.fastmcp import FastMCP\n"
        "mcp = FastMCP('demo')\n"
        "@mcp.tool()\n"
        "def add(a: int, b: int) -> int:\n"
        "    '''Add two numbers.'''\n"
        "    return a + b\n"
        "mcp.run()\n"
    )
    manager = MCPManager({"demo": {"command": sys.executable, "args": [str(server)]},
                          "broken": {"command": "/nonexistent/binary"}})
    try:
        tools = await manager.start(timeout=20)
        assert [t.name for t in tools] == ["demo_add"]
        assert manager.status["demo"].ok
        assert not manager.status["broken"].ok
        result = await tools[0].ainvoke({"a": 2, "b": 3})
        assert "5" in str(result)
        result2 = await tools[0].ainvoke({"a": 10, "b": 1})  # same live session reused
        assert "11" in str(result2)
    finally:
        await manager.close()
