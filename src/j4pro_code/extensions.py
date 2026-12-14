"""Discovery of user-defined slash commands and skills."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[match.end():]


@dataclass
class CustomCommand:
    name: str
    description: str
    body: str
    scope: str
    path: Path
    argument_hint: str = ""
    model: str = ""

    def render(self, arguments: str) -> str:
        try:
            positional = shlex.split(arguments)
        except ValueError:
            positional = arguments.split()
        text = self.body.replace("$ARGUMENTS", arguments)
        for i, value in enumerate(positional, 1):
            text = text.replace(f"${i}", value)
        text = re.sub(r"\$\d+", "", text)
        if "$ARGUMENTS" not in self.body and arguments and not re.search(r"\$\d", self.body):
            text = f"{text.rstrip()}\n\n{arguments}"
        return text.strip()


def load_commands(dirs: list[tuple[Path, str]]) -> dict[str, CustomCommand]:
    """Load `*.md` commands. Subfolders namespace them: `git/commit.md` -> `/git:commit`."""
    commands: dict[str, CustomCommand] = {}
    for base, scope in dirs:
        for path in sorted(base.rglob("*.md")):
            rel = path.relative_to(base).with_suffix("")
            name = ":".join(rel.parts)
            try:
                meta, body = parse_frontmatter(path.read_text())
            except OSError:
                continue
            first_line = next((ln.strip() for ln in body.splitlines() if ln.strip()), "")
            commands[name] = CustomCommand(
                name=name,
                description=str(meta.get("description") or first_line[:80]),
                body=body,
                scope=scope,
                path=path,
                argument_hint=str(meta.get("argument-hint") or ""),
                model=str(meta.get("model") or ""),
            )
    return commands


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    scope: str


def load_skills(dirs: list[tuple[Path, str]]) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for base, scope in dirs:
        for skill_md in sorted(base.glob("*/SKILL.md")):
            try:
                meta, _ = parse_frontmatter(skill_md.read_text())
            except OSError:
                continue
            name = str(meta.get("name") or skill_md.parent.name)
            skills[name] = Skill(name, str(meta.get("description", "")), skill_md, scope)
    return skills
