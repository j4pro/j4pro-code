"""The j4pro color palette: "Kali", a security-terminal look: deep navy, Kali blue, red highlights.

There is one theme on purpose. Widgets read colors from `P` at render time, and the
stylesheet gets the same values as `$j-*` CSS variables.
"""

from __future__ import annotations

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str  # app background (deep polar night)
    panel: str  # raised surfaces: header, input, cards
    element: str  # inputs and code blocks inside panels
    border: str  # hairlines and the timeline rail
    fg: str
    muted: str  # secondary text
    faint: str  # tertiary text
    primary: str  # frost: focus, build mode, links
    secondary: str  # deeper frost: headings, labels
    accent: str  # metasploit red: the agent mark
    ok: str
    warn: str  # plan mode
    err: str
    orange: str
    side_bg: str  # sidebar surface (darker navy)
    side_card: str  # sidebar cards
    side_border: str  # sidebar card borders
    diff_add_bg: str
    diff_del_bg: str
    on_primary: str  # text on a primary-colored background
    logo: tuple[str, ...]
    syntax: str = "nord"


KALI = Palette(
    name="Kali",
    bg="#0d1824",  # kali terminal navy
    panel="#122131",
    element="#182b3e",
    border="#24394f",
    fg="#e3eaf2",
    muted="#8a9bb0",
    faint="#55687d",
    primary="#3d8eff",  # kali blue: [*] markers, focus, build mode
    secondary="#6fb5ff",  # light blue
    accent="#ff3b4e",  # metasploit red
    ok="#4fd67a",  # [+] green
    warn="#f5c542",  # plan mode
    err="#ff5566",
    orange="#ff8c42",
    side_bg="#0a121b",
    side_card="#111e2c",
    side_border="#1d2f42",
    diff_add_bg="#0f2d1e",
    diff_del_bg="#3a1420",
    on_primary="#06101a",
    logo=("#1f6feb", "#3d8eff", "#5aa6ff", "#7cc0ff", "#ff5c6c", "#ff3b4e"),
    syntax="one-dark",
)
# the signature gradient: kali blues, cyclic
KALI_STOPS = ("#2a72f0", "#3d8eff", "#6fb5ff", "#9fd0ff", "#6fb5ff")
PLAN_STOPS = ("#f5c542", "#ff8c42", "#ff3b4e")


class _Live:
    """Attribute access to the palette (P.primary, P.muted, …)."""

    palette = KALI

    def __getattr__(self, name: str) -> str:
        return getattr(self.palette, name)

    def css_variables(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for f in fields(self.palette):
            value = getattr(self.palette, f.name)
            if isinstance(value, str) and value.startswith("#"):
                out[f"j-{f.name.replace('_', '-')}"] = value
        return out


P = _Live()


def textual_theme():
    """A Textual Theme so built-in widgets (Markdown, code fences) match the palette."""
    from textual.theme import Theme

    p = KALI
    return Theme(
        name="j4pro-kali", primary=p.primary, secondary=p.secondary, accent=p.accent,
        warning=p.warn, error=p.err, success=p.ok, foreground=p.fg, background=p.bg,
        surface=p.panel, panel=p.element, dark=True,
    )


__all__ = ["KALI", "KALI_STOPS", "PLAN_STOPS", "P", "Palette", "textual_theme"]
