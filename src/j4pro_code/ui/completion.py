"""Tab completion for slash commands, models and @file mentions."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document

from j4pro_code.models import SUGGESTED_MODELS

if TYPE_CHECKING:
    from j4pro_code.ui.app import App

IGNORED_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", "dist", "build"}


class J4ProCompleter(Completer):
    def __init__(self, app: App) -> None:
        self.app = app
        self._files: list[str] | None = None

    def _project_files(self) -> list[str]:
        if self._files is None:
            root = self.app.settings.cwd
            files: list[str] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")]
                rel_dir = Path(dirpath).relative_to(root)
                for d in dirnames:
                    files.append(str(rel_dir / d) + "/")
                for f in filenames:
                    files.append(str(rel_dir / f))
                if len(files) > 20_000:
                    break
            self._files = [f.removeprefix("./") for f in files]
        return self._files

    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Iterable[Completion]:
        text = document.text_before_cursor

        if text.startswith("/") and " " not in text:
            prefix = text[1:]
            entries: list[tuple[str, str]] = [(n, d) for n, (d, _) in self.app.builtin.items()]
            entries += [(c.name, c.description) for c in self.app.commands.values()]
            entries += [(s.name, "skill · " + s.description) for s in self.app.skills.values()]
            for name, desc in entries:
                if name.startswith(prefix):
                    yield Completion("/" + name, start_position=-len(text), display_meta=desc[:60])
            return

        if text.startswith("/model "):
            arg = text[len("/model "):]
            options = list(dict.fromkeys([*SUGGESTED_MODELS, *self.app.settings.get("pricing", {}).keys()]))
            for provider in self.app.settings.get("providers", {}) or {}:
                options.append(f"{provider}:")
            for option in options:
                if option.startswith(arg):
                    yield Completion(option, start_position=-len(arg))
            return

        if text.startswith(("/memory ", "/mode ", "/permissions ")):
            cmd, arg = text.split(" ", 1)
            choices = {
                "/memory": ["global", "project"],
                "/mode": ["plan", "build"],
                "/permissions": ["reset"],
            }[cmd]
            for c in choices:
                if c.startswith(arg):
                    yield Completion(c, start_position=-len(arg))
            return

        word = document.get_word_before_cursor(WORD=True)
        if word.startswith("@"):
            query = word[1:].lower()
            count = 0
            for path in self._project_files():
                if query in path.lower():
                    yield Completion("@" + path, start_position=-len(word))
                    count += 1
                    if count >= 50:
                        break
