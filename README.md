<p align="center">
  <img src="docs/assets/banner.png" alt="j4pro code: a terminal coding agent for any model" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/PYTHON-3.11%2B-3d8eff?style=for-the-badge&labelColor=2b3440&logo=python&logoColor=white" alt="PYTHON 3.11%2B">
  <img src="https://img.shields.io/badge/LANGCHAIN-1.6-1c9b6c?style=for-the-badge&labelColor=2b3440&logo=langchain&logoColor=white" alt="LANGCHAIN 1.6">
  <img src="https://img.shields.io/badge/DEEP%20AGENTS-0.7-7c3aed?style=for-the-badge&labelColor=2b3440" alt="DEEP%20AGENTS 0.7">
  <img src="https://img.shields.io/badge/TEXTUAL-8.2-ff3b4e?style=for-the-badge&labelColor=2b3440" alt="TEXTUAL 8.2">
  <img src="https://img.shields.io/badge/RICH-15-f5a524?style=for-the-badge&labelColor=2b3440" alt="RICH 15">
  <img src="https://img.shields.io/badge/UV-PACKAGED-de5fe9?style=for-the-badge&labelColor=2b3440&logo=uv&logoColor=white" alt="UV PACKAGED">
  <img src="https://img.shields.io/badge/MCP-READY-0891b2?style=for-the-badge&labelColor=2b3440&logo=modelcontextprotocol&logoColor=white" alt="MCP READY">
  <img src="https://img.shields.io/badge/MODELS.DEV-300%2B%20PROVIDERS-2a72f0?style=for-the-badge&labelColor=2b3440" alt="MODELS.DEV 300%2B%20PROVIDERS">
  <img src="https://img.shields.io/badge/PYTEST-25%20PASSING-4fd67a?style=for-the-badge&labelColor=2b3440&logo=pytest&logoColor=white" alt="PYTEST 25%20PASSING">
</p>

<h3 align="center">A terminal coding agent for any LLM, with its own harness and a Kali-style TUI.</h3>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#use">Use</a> ·
  <a href="#models-and-providers">Models</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#tokens-and-long-sessions">Long sessions</a> ·
  <a href="#development">Development</a>
</p>

<p align="center">
  <img src="docs/assets/done.png" alt="A finished task: the timeline, changed files and the live sidebar" width="100%">
</p>

j4pro code is its own harness: the UI, modes, permissions, commands, skills, MCP wiring,
sessions and token accounting are written here. The agent loop runs on
[LangChain Deep Agents](https://github.com/langchain-ai/deepagents).

## Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/working.png" alt="The agent at work">
      <p><b>A live timeline.</b> Every request becomes a rail: thinking, <code>[*]</code> step
      notes, tool calls with inline diffs, and a pulsing status while the agent works.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/approval.png" alt="Approving an edit">
      <p><b>You stay in control.</b> Edits and shell commands ask first: allow once, for the
      session, or always in this project. <b>Plan</b> mode is read-only.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/welcome.png" alt="The welcome screen">
      <p><b>Any model.</b> 300+ providers and 10,000+ models from models.dev, plus local
      Ollama and LM Studio. Switch with <code>ctrl+o</code>.</p>
    </td>
    <td width="50%" valign="top">
      <p>🧭 <b>Plan ⇄ build</b> modes with a plan review step</p>
      <p>🧩 <b>MCP servers</b>, custom <b>slash commands</b> and <b>skills</b></p>
      <p>🗂️ <b>Sessions</b> saved per project: continue or resume any of them</p>
      <p>📉 <b>Auto-compaction</b> and tool-output offloading for long sessions</p>
      <p>💸 <b>Live cost</b> and context tracking from catalog prices</p>
      <p>🤖 <b>Subagents</b> for broad research in their own context</p>
      <p>⌨️ <b>Headless mode</b>: <code>j4pro -p "…"</code> for scripts and pipes</p>
    </td>
  </tr>
</table>

## Install

**macOS and Linux**

```bash
curl -fsSL https://github.com/j4pro/j4pro-code/releases/latest/download/install.sh | bash
```

**Windows** (PowerShell)

```powershell
irm https://github.com/j4pro/j4pro-code/releases/latest/download/install.ps1 | iex
```

The installer picks the build for your system, checks its SHA-256, puts the app in
`~/.j4pro/app` (Windows: `%LOCALAPPDATA%\j4pro`) and links `j4pro` into `~/.local/bin`,
adding that to your PATH if needed. Run it again to upgrade. Options:
`J4PRO_VERSION=v0.1.0` for a specific release, `J4PRO_INSTALL_DIR` / `J4PRO_BIN_DIR`
to change locations, `J4PRO_NO_MODIFY_PATH=1` to leave your shell profile alone.

The binaries bundle Python and every provider package, so nothing else is needed.
You can also download them yourself from the
[latest release](https://github.com/j4pro/j4pro-code/releases/latest):

| system | file |
|---|---|
| macOS, Apple silicon | `j4pro-macos-arm64.tar.gz` |
| macOS, Intel | `j4pro-macos-x64.tar.gz` |
| Linux x64 (glibc 2.35+) | `j4pro-linux-x64.tar.gz` |
| Linux arm64 (glibc 2.35+) | `j4pro-linux-arm64.tar.gz` |
| Windows x64 | `j4pro-windows-x64.zip` |

Each archive holds a `j4pro/` folder; run `j4pro/j4pro` (or `j4pro\j4pro.exe`).
`SHA256SUMS` lists every checksum. To uninstall: `rm -rf ~/.j4pro/app ~/.local/bin/j4pro`
(your settings and sessions in `~/.j4pro` stay).

### From source

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv tool install . --with langchain-anthropic          # or any providers you use
uv tool install . --with langchain-ollama --with langchain-groq
# from this folder during development:
uv run j4pro
```

Anthropic, OpenAI and Google Gemini support is installed by default. Other providers are
optional extras: `aws ollama groq mistral deepseek xai openrouter fireworks together cohere`,
or `all` for every one of them.

## Use

`j4pro` opens a full-screen terminal app in one theme, "Kali" (navy, Kali blue, red
highlights). Each request is drawn as a timeline: a rail from your message, through every tool
call and diff, to a list of the changed files with +/− counts and a summary line (tools, files
changed, tokens, time). While the agent works, the
rail pulses and running tools spin. The header shows the project and git branch, plus the context
gauge, cost and model when the sidebar is hidden. On terminals 130+ columns wide a sidebar of live cards appears: session,
context (with the auto-compact marker and a per-turn trend), current activity, plan, changed files,
MCP servers and rotating tips. Popup dialogs
handle models, providers, sessions, commands, approvals and plans. The old scrolling
interface is still there as `j4pro --classic`.

| key | action |
|---|---|
| `tab` | switch **build** ⇄ **plan** |
| `ctrl+o` | pick a model |
| `ctrl+l` | connect a provider |
| `ctrl+p` | command palette |
| `ctrl+s` | sessions |
| `ctrl+n` | new session |
| `ctrl+b` | toggle the sidebar (`/status` opens the same info as a popup) |
| `esc` | interrupt the agent |
| `shift+enter` / `ctrl+j` | newline |
| `/` | slash commands (pop-up menu) · `!cmd` shell · `@path` mention a file |

```bash
j4pro                                   # interactive
j4pro "explain this repo"               # interactive, with a first message
j4pro -m openai:gpt-5.5                 # pick a model
j4pro --plan                            # start in plan mode
j4pro -c                                # continue the last session in this folder
j4pro -r 3f9a2c                         # resume a session by id
j4pro -p "summarize CHANGELOG.md"       # non-interactive: print the answer and exit
git diff | j4pro -p "write a commit message"
```

API keys come from the environment, `~/.j4pro/.env` or `./.env`. If a key is missing, j4pro asks for it
and saves it to `~/.j4pro/.env` (or run `/key`). Supported variables:
(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`, `GROQ_API_KEY`, …).
Web search uses DuckDuckGo, or Tavily when `TAVILY_API_KEY` is set.

### Keys (classic UI)

| key | action |
|---|---|
| `shift+tab` | toggle **plan** ⇄ **build** mode |
| `!cmd` | run a shell command yourself; its output is shared with the agent on your next message |
| `@path` | mention a file (tab-completes) |
| `alt+enter` / `ctrl+j` | newline |
| `ctrl+c` | interrupt the agent; press it twice at the prompt to quit |

### Modes

- **build**: the agent can do everything. File writes, edits and non-read-only shell
  commands ask first: *Yes* / *Yes for this session* / *Always in this project* /
  *No, with feedback*. `--yolo` or `/yolo` turns asking off.
- **plan**: read-only. Write tools are hidden from the model, and only shell commands on
  the read-only list are allowed. The agent ends by calling `exit_plan_mode`. You review
  the plan and either approve it (with or without auto-accepting edits) or send feedback.

### Slash commands

`/help /clear /compact [focus] /context /cost /model [provider:model] /key [provider] /plan /build /mode
/yolo /todos /resume /sessions /mcp /skills /commands /permissions /memory /init /reload
/config /exit`

## Models and providers

j4pro reads the provider and model list from **[models.dev](https://models.dev)**, the
catalog opencode uses: over 300 providers and 10,000 models, each with its context window,
abilities and prices. The list is saved to `~/.j4pro/cache/models.json` and refreshed
once a day (`/refresh-models` refreshes it now). A running local Ollama is detected too.

- **`ctrl+o` / `/model`** opens the model picker. It shows your recent models and every
  model from providers you've connected. Typing searches every provider. Picking a model
  from a provider that isn't connected asks for its API key first.
- **`ctrl+l` / `/connect`** lists all providers. Pick one, paste its key (saved to
  `~/.j4pro/.env`, readable only by you), then choose one of its models.
- The model you used last is used again next time. `-m provider:model` overrides it.
- Prices from the catalog drive the cost display, so no setup is needed.

Model ids are `provider:model` using the models.dev provider id:

```
anthropic:claude-sonnet-4-6   openai:gpt-5.5   google:gemini-2.5-pro   deepseek:deepseek-v4-pro
openrouter:anthropic/claude-sonnet-4.6   groq:…   xai:…   mistral:…   zai:…   moonshotai:…
fireworks-ai:…   ollama:qwen3-coder   lmstudio:…   amazon-bedrock:…   github-copilot:…
```

Big providers use their native LangChain package when it's installed. The rest of the
catalog works through each provider's OpenAI-compatible (or Anthropic-compatible) API.
LangChain names like `google_genai:` still work. For a server that isn't in the catalog:

```toml
[providers.myserver]
base_url = "http://localhost:8000/v1"
api_key_env = "MYSERVER_API_KEY"   # optional
```

## Configuration

```
~/.j4pro/
  settings.toml     global settings (created on first run)
  J4PRO.md          global instructions, loaded in every session
  mcp.json          global MCP servers
  commands/         global slash commands (*.md)
  skills/           global skills (<name>/SKILL.md)
  sessions.db       saved conversations
  offload/          large tool outputs and summarized history (outside your repo)

<project>/
  J4PRO.md, AGENTS.md   project instructions (/init writes one for you)
  .j4pro/settings.toml  project overrides
  .j4pro/mcp.json       project MCP servers (.mcp.json works too)
  .j4pro/commands/      project slash commands
  .j4pro/skills/        project skills
```

### Instructions

`~/.j4pro/J4PRO.md` is your **global instructions file**. It is added to the system prompt
in every project, followed by the project's `AGENTS.md` / `J4PRO.md`. Edit them with
`/memory global` and `/memory`.

### Custom slash commands

`~/.j4pro/commands/review.md` becomes `/review`. A file in a subfolder,
`git/commit.md`, becomes `/git:commit`.

```markdown
---
description: Review a file for bugs
argument-hint: <file>
model: anthropic:claude-opus-4-7   # optional: run this command on another model
---
Review $ARGUMENTS for correctness bugs. Report only real problems.
```

`$ARGUMENTS` is replaced by everything you typed after the command, and `$1`, `$2`, … by
the individual words.

### Skills

A skill is a folder holding a `SKILL.md` (the same format Claude Code uses):

```markdown
---
name: release-notes
description: Write release notes from git history in our house style
---
# Release notes
1. Run `git log --oneline <last-tag>..HEAD` …
```

Only each skill's name and description go into the prompt. The agent reads the full
skill when a task matches it, and you can force one with `/release-notes <task>`.

### MCP servers

```json
{
  "mcpServers": {
    "github": {
      "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"}
    },
    "docs":   {"type": "http", "url": "https://example.com/mcp",
               "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"}},
    "local":  {"type": "sse", "url": "http://localhost:8000/sse"},
    "paused": {"command": "foo", "disabled": true}
  }
}
```

Each server keeps one session open for the whole run. Tools are named
`<server>_<tool>` and ask for approval in build mode, unless you add them to
`permissions.allow`. Run `/mcp` to see each server's status and tools.

## Tokens and long sessions

- **Auto-compaction.** When the prompt reaches `context.compact_at` (default 75%) of
  the model's context window, older turns are summarized and the most recent
  `context.keep` (10%) stays word for word. The full older history is saved to
  `~/.j4pro/offload/…`, and the summary points to it, so the agent can re-read
  details. `/compact [focus]` does the same on demand. `summary_model` lets you use a
  cheaper model for summaries.
- **Tool output offloading.** Any tool result over `context.tool_output_token_limit`
  (8k tokens) is saved to a file. Only a preview and the file path go into the context.
  `web_fetch` returns pages in chunks with an `offset` parameter.
- **Old tool arguments get trimmed.** Large `write_file` / `edit_file` arguments in
  older turns are cut short before a full compaction is needed.
- **Prompt caching** is automatic for Anthropic (and Bedrock or Fireworks when installed).
  OpenAI and Gemini cache stable prefixes on their own, so the system prompt stays the
  same from turn to turn.
- **Subagents** (`task`) do broad research in their own context and return only a
  summary.
- **Lazy skills.** Only skill descriptions sit in the prompt until a skill is used.
- **Visibility.** The status bar shows mode, model, how full the context is, tokens in
  and out, cache hits and cost. `/context` and `/cost` show the details. Add prices to
  see cost:

```toml
[pricing."anthropic:claude-sonnet-4-6"]   # USD per 1M tokens
input = 3.0
output = 15.0
cache_read = 0.3
cache_write = 3.75
```

## Development

```bash
uv sync --group dev
uv run pytest
uv tool run ruff check src tests
```

### Releases

Every push to `main` (except docs-only changes) runs
[`.github/workflows/release.yml`](.github/workflows/release.yml): tests, then a PyInstaller
build on macOS (arm64, x64), Linux (x64, arm64) and Windows (x64), each smoke-tested, then a
GitHub release with the archives, their checksums and the two installers. The tag is
`v<version>` from `pyproject.toml`, or `v<version>-build.<n>` when that tag already exists, so
bump the version (in `pyproject.toml` and `src/j4pro_code/__init__.py`) for a clean release.

Build a binary for your own machine with:

```bash
uv sync --no-dev --extra all --extra anthropic --extra google
uv pip install pyinstaller
uv run --no-sync python scripts/build_binary.py   # → dist/j4pro-<os>-<arch>.tar.gz
```

`tests/conftest.py` has `ScriptedModel`, a fake chat model that replays tool calls.
The agent tests use it to run real turns (approvals, plan mode, subagents, compaction,
offloading) without calling an API.

Code map: `cli.py` (entry point) · `agent.py` (assembles the deep agent) ·
`middleware.py` (modes and permissions) · `models.py` (providers) · `mcp.py` ·
`extensions.py` (commands and skills) · `session.py` (state and session index) ·
`tools/` (web, plan) · `tui/` (full-screen app, sidebar, dialogs, theme) · `ui/` (classic REPL,
renderer, completion).
