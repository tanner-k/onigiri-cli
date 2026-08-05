"""Where Onigiri keeps its data, and the settings it reads from disk.

``config.toml`` lives beside the database so ``ONIGIRI_HOME`` relocates both
together — which is also what makes every test in this package hermetic.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_ICS_PORT = 8765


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


def config_path() -> Path:
    """Path to ``config.toml``. Creates nothing — reading is not writing."""
    return home() / "config.toml"


@dataclass(frozen=True, slots=True)
class Settings:
    """Everything Onigiri reads from ``config.toml``.

    ``ntfy_topic`` has no default on purpose: there is no correct topic to
    guess, and guessing one would publish your day to a public address.
    """

    ntfy_server: str = DEFAULT_NTFY_SERVER
    ntfy_topic: str | None = None
    ntfy_cache: bool = False
    ics_port: int = DEFAULT_ICS_PORT


def _typed(
    table: dict[str, object],
    section: str,
    key: str,
    want: type,
    default: object,
    source: Path,
) -> object:
    """One key, exactly typed, or a ValueError naming the file and the key.

    ``type(...) is want`` rather than ``isinstance``: ``isinstance(True, int)``
    is True, so ``port = true`` would otherwise silently become port 1.
    """
    if key not in table:
        return default
    value = table[key]
    if type(value) is not want:
        raise ValueError(
            f"{source}: [{section}].{key} must be {want.__name__}, "
            f"got {type(value).__name__}"
        )
    return value


def load(path: Path | None = None) -> Settings:
    """Read settings from ``config.toml``.

    Args:
        path: File to read. Defaults to :func:`config_path`.

    Returns:
        Parsed settings; every absent key keeps its default.

    Raises:
        ValueError: the file is not valid TOML, or a key has the wrong type.
            The message always names the file.
    """
    source = path or config_path()
    if not source.exists():
        return Settings()
    try:
        with source.open("rb") as handle:
            raw = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{source}: {exc}") from exc

    # `get(k, {})`, not `get(k) or {}`: the second folds a falsy wrong type
    # (ntfy = 0, ics = "") into an empty table and silently applies defaults,
    # instead of reaching the isinstance check below.
    ntfy = raw.get("ntfy", {})
    ics = raw.get("ics", {})
    if not isinstance(ntfy, dict):
        raise ValueError(f"{source}: [ntfy] must be a table")
    if not isinstance(ics, dict):
        raise ValueError(f"{source}: [ics] must be a table")

    return Settings(
        ntfy_server=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "server", str, DEFAULT_NTFY_SERVER, source
        ),
        ntfy_topic=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "topic", str, None, source
        ),
        ntfy_cache=_typed(  # type: ignore[arg-type]
            ntfy, "ntfy", "cache", bool, False, source
        ),
        ics_port=_typed(  # type: ignore[arg-type]
            ics, "ics", "port", int, DEFAULT_ICS_PORT, source
        ),
    )
