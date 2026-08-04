"""Where Onigiri keeps its data."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """Onigiri's data directory. ``ONIGIRI_HOME`` overrides the default."""
    env = os.environ.get("ONIGIRI_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "share" / "onigiri"


def db_path() -> Path:
    """Path to the database, creating its directory if needed."""
    directory = home()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "onigiri.db"
