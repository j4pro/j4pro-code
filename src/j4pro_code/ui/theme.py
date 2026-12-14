"""Colors, glyphs and the startup banner."""

from __future__ import annotations

from rich.console import Console
from rich.theme import Theme

ACCENT = "#c084fc"  # violet
ACCENT_2 = "#38bdf8"  # sky
OK = "#4ade80"
WARN = "#facc15"
ERR = "#f87171"
DIM = "#7c7f93"

THEME = Theme(
    {
        "accent": f"bold {ACCENT}",
        "accent2": ACCENT_2,
        "ok": OK,
        "warn": WARN,
        "err": ERR,
        "dim": DIM,
        "tool": f"bold {ACCENT_2}",
        "tool.arg": "#cbd5e1",
        "thinking": f"italic {DIM}",
        "mode.build": f"bold {OK}",
        "mode.plan": f"bold {WARN}",
        "markdown.code": f"{ACCENT_2}",
        "markdown.h1": f"bold {ACCENT}",
        "markdown.h2": f"bold {ACCENT}",
        "markdown.link": ACCENT_2,
    }
)

console = Console(theme=THEME, highlight=False, soft_wrap=False)

LOGO = r"""
     _  _  _                                    _
    (_)| || |   _ __   _ __  ___     ___  ___  __| | ___
    | || || |_ | '_ \ | '__|/ _ \   / __|/ _ \/ _` |/ _ \
    | ||__   _|| |_) || |  | (_) | | (__| (_) | (_| |  __/
   _/ |   |_|  | .__/ |_|   \___/   \___|\___/\__,_|\___|
  |__/         |_|
"""

GRADIENT = ["#a78bfa", "#b48afb", "#c084fc", "#d08af5", "#e879f9", "#f472b6"]


def print_banner(model: str, cwd: str, extras: list[str]) -> None:
    lines = [ln for ln in LOGO.splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        console.print(line, style=f"bold {GRADIENT[i % len(GRADIENT)]}", highlight=False)
    console.print()
    console.print(f"  [dim]model[/]  [accent2]{model}[/]")
    console.print(f"  [dim]cwd  [/]  {cwd}")
    for extra in extras:
        console.print(f"  [dim]{extra}[/]")
    console.print(
        "\n  [dim]/help for commands · shift+tab plan/build · ! for shell · @ to mention files · "
        "ctrl+c to interrupt[/]\n"
    )
