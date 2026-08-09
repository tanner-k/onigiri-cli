"""Where Onigiri keeps its data, and the settings it reads from disk.

``config.toml`` lives beside the database so ``ONIGIRI_HOME`` relocates both
together — which is also what makes every test in this package hermetic.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

#: A key namespace has to be alphanumeric, because ``keys.next_key`` scans
#: existing keys with ``^([A-Za-z0-9]+)(?:-(\d+))?$`` and a namespace outside
#: that shape makes every existing key invisible to it — so the counter stays
#: at zero and the same key is issued twice. Duplicated here rather than
#: imported because this module depends on nothing inside onigiri; the copy is
#: kept honest by ``test_voice_project_shape_matches_keys_next_key``.
_PROJECT_RE = re.compile(r"^[A-Za-z0-9]+$")

DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_ICS_PORT = 8765

DEFAULT_VOICE_BACKEND = "parakeet"
DEFAULT_VOICE_TRANSCRIBE = (
    "parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}"
)
DEFAULT_VOICE_MODEL = "mlx-community/parakeet-tdt-0.6b-v3"
DEFAULT_VOICE_TIMEOUT = 300
DEFAULT_VOICE_MIN_WORDS = 3
DEFAULT_VOICE_PROJECT = "INBOX"
DEFAULT_RECORD = (
    # No -nostdin: ffmpeg has to read the terminal for `q` to stop a
    # recording. This command is only ever run interactively, by
    # `oni capture` with no file, so there is no unattended caller whose
    # stdin it could steal.
    "ffmpeg -hide_banner -f avfoundation -i :0 -ar 16000 -ac 1"
    " -t {seconds} -y {audio}"
)
DEFAULT_RECORD_SECONDS = 300

#: What a capture may become. ``event`` is a task carrying ``type='event'`` —
#: the ``event`` table is immutable telemetry and is never an inbox (spec §6).
VOICE_KINDS: tuple[str, ...] = ("task", "note", "goal", "event")

#: Spoken openings that route a capture. Matched longest-first, so
#: "note to self" wins over a bare "note" if a user configures both.
DEFAULT_PREFIXES: tuple[tuple[str, str], ...] = (
    ("note to self", "note"),
    ("remind me to", "task"),
    ("idea", "note"),
    ("goal", "goal"),
    ("todo", "task"),
)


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
class Voice:
    """Voice capture settings.

    ``transcribe`` and ``record`` are command templates, not argv lists: a
    backend swap is a config edit, never a code change. The template is split
    into argv elements first, and ``{audio}``, ``{model}``, ``{outdir}``,
    ``{out}``, and ``{seconds}`` are then swapped in whole-element, never
    interpolated into the string — see :func:`onigiri.transcribe.build_argv`.
    Nothing is quoted because nothing reaches a shell: ``subprocess.run`` is
    called with the argv list directly, ``shell=False``.
    """

    backend: str = DEFAULT_VOICE_BACKEND
    transcribe: str = DEFAULT_VOICE_TRANSCRIBE
    model: str = DEFAULT_VOICE_MODEL
    timeout: int = DEFAULT_VOICE_TIMEOUT
    min_words: int = DEFAULT_VOICE_MIN_WORDS
    project: str = DEFAULT_VOICE_PROJECT
    record: str = DEFAULT_RECORD
    record_seconds: int = DEFAULT_RECORD_SECONDS
    prefixes: tuple[tuple[str, str], ...] = DEFAULT_PREFIXES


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
    voice: Voice = field(default_factory=Voice)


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


def _prefixes(table: dict[str, object], source: Path) -> tuple[tuple[str, str], ...]:
    """Flatten ``[voice.prefixes]`` into (phrase, kind) pairs.

    TOML groups phrases under the kind they route to, which reads well; the
    matcher wants pairs. Lowercased here so the match site never has to.
    """
    raw = table.get("prefixes")
    if raw is None:
        return DEFAULT_PREFIXES
    if not isinstance(raw, dict):
        raise ValueError(f"{source}: [voice.prefixes] must be a table")
    pairs: list[tuple[str, str]] = []
    for kind, phrases in raw.items():
        if kind not in VOICE_KINDS:
            raise ValueError(
                f"{source}: [voice.prefixes].{kind} is not a capture kind; "
                f"expected one of {', '.join(VOICE_KINDS)}"
            )
        if not isinstance(phrases, list) or any(type(p) is not str for p in phrases):
            raise ValueError(
                f"{source}: [voice.prefixes].{kind} must be a list of strings"
            )
        pairs.extend((p.strip().lower(), kind) for p in phrases if p.strip())
    return tuple(pairs)


def _project(table: dict[str, object], source: Path) -> str:
    """The key namespace voice captures land in, checked for shape.

    Rejected at load rather than at the second capture: a namespace like
    ``voice-memos`` files the first item fine and then collides forever, which
    surfaces as a capture failure hours later and nowhere near its cause.
    """
    value = _typed(table, "voice", "project", str, DEFAULT_VOICE_PROJECT, source)
    if not _PROJECT_RE.match(str(value)):
        raise ValueError(
            f"{source}: [voice].project must be letters and digits only, got"
            f" {value!r} — a key namespace becomes a key prefix like"
            f" {DEFAULT_VOICE_PROJECT}-1, so it cannot contain a hyphen, a"
            f" space, or an underscore"
        )
    return str(value)


def _voice(raw: dict[str, object], source: Path) -> Voice:
    table = raw.get("voice", {})
    if not isinstance(table, dict):
        raise ValueError(f"{source}: [voice] must be a table")
    return Voice(
        backend=_typed(  # type: ignore[arg-type]
            table, "voice", "backend", str, DEFAULT_VOICE_BACKEND, source),
        transcribe=_typed(  # type: ignore[arg-type]
            table, "voice", "transcribe", str, DEFAULT_VOICE_TRANSCRIBE, source),
        model=_typed(  # type: ignore[arg-type]
            table, "voice", "model", str, DEFAULT_VOICE_MODEL, source),
        timeout=_typed(  # type: ignore[arg-type]
            table, "voice", "timeout", int, DEFAULT_VOICE_TIMEOUT, source),
        min_words=_typed(  # type: ignore[arg-type]
            table, "voice", "min_words", int, DEFAULT_VOICE_MIN_WORDS, source),
        project=_project(table, source),
        record=_typed(  # type: ignore[arg-type]
            table, "voice", "record", str, DEFAULT_RECORD, source),
        record_seconds=_typed(  # type: ignore[arg-type]
            table, "voice", "record_seconds", int, DEFAULT_RECORD_SECONDS, source),
        prefixes=_prefixes(table, source),
    )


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
        voice=_voice(raw, source),
    )
