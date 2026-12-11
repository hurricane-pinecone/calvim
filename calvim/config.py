"""Settings in ~/.config/calvim/config.toml: flat `key = "value"` lines."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "calvim"
CONFIG_FILE = CONFIG_DIR / "config.toml"


def load_config() -> dict:
    try:
        return tomllib.loads(CONFIG_FILE.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_config(config: dict) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'{k} = "{str(v).replace(chr(34), "")}"' for k, v in config.items()]
    CONFIG_FILE.write_text("\n".join(lines) + "\n")
