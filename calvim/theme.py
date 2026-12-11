"""Omarchy theme -> Textual theme, so calvim follows `omarchy theme set` live."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from textual.theme import Theme

STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
COLORS_FILE = STATE / "omarchy/current/theme/colors.toml"

FALLBACK = {
    "mode": "dark", "accent": "#7aa2f7", "selection": "#292e42", "muted": "#414868",
    "background": "#1a1b26", "dark_background": "#13141c", "lighter_background": "#24283b",
    "foreground": "#a9b1d6", "dark_foreground": "#565f89", "bright_foreground": "#c0caf5",
    "red": "#f7768e", "yellow": "#e0af68", "green": "#9ece6a", "cyan": "#449dab",
    "blue": "#7aa2f7", "magenta": "#ad8ee6", "orange": "#eb927b",
}


def colors_mtime() -> float:
    try:
        return COLORS_FILE.stat().st_mtime
    except OSError:
        return 0.0


def load_palette() -> dict[str, str]:
    palette = dict(FALLBACK)
    try:
        data = tomllib.loads(COLORS_FILE.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return palette
    for key, value in data.items():
        if isinstance(value, str) and (value.startswith("#") and len(value) in (4, 7, 9) or key == "mode"):
            palette[key] = value
    return palette


def textual_theme(palette: dict[str, str], name: str = "omarchy") -> Theme:
    return Theme(
        name=name,
        dark=palette.get("mode", "dark") != "light",
        primary=palette["accent"],
        secondary=palette["cyan"],
        accent=palette["accent"],
        warning=palette["yellow"],
        error=palette["red"],
        success=palette["green"],
        foreground=palette["foreground"],
        background=palette["background"],
        surface=palette.get("lighter_background", palette["background"]),
        panel=palette.get("dark_background", palette["background"]),
        boost=palette.get("selection"),
        variables={
            "block-cursor-background": palette["accent"],
            "block-cursor-foreground": palette["background"],
            "input-selection-background": palette.get("selection", palette["accent"]),
            "footer-key-foreground": palette["accent"],
            "border": palette.get("muted", palette["accent"]),
            "border-blurred": palette.get("muted", palette["accent"]),
        },
    )


# Calendar colors when a calendar names none: the theme's own hues.
CALENDAR_HUES = ["accent", "cyan", "green", "yellow", "blue", "orange", "magenta", "red"]
