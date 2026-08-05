"""Voice memo to unfiled rows.

Two front doors — a file dropped by phone sync, and ``oni capture`` recording
from the microphone — produce the same artifact in the same directory, so there
is one drain. The stages are separate functions because a wrong item has to be
attributable to a specific stage.
"""

from __future__ import annotations

from pathlib import Path

#: Drop-folder name to capture kind. A bare `inbox/` routes by spoken prefix.
FOLDERS: dict[str, str] = {
    "tasks": "task",
    "notes": "note",
    "goals": "goal",
    "events": "event",
}


class CaptureError(Exception):
    """A capture could not be filed. The audio is always still on disk."""


def route(
    audio: Path, text: str, *, prefixes: tuple[tuple[str, str], ...]
) -> tuple[str, str]:
    """Decide what a capture becomes, and strip the prefix that said so.

    The drop folder wins over the spoken prefix when both are present, because
    the folder was chosen explicitly (spec §9.4). The prefix is stripped either
    way — it is filler in the title regardless of which signal routed it.

    Args:
        audio: Where the recording came from. Its parent directory is the
            folder signal.
        text: The transcript.
        prefixes: ``(phrase, kind)`` pairs, already lowercased by config.

    Returns:
        ``(kind, text)`` where kind is one of :data:`config.VOICE_KINDS` and
        text has any matched prefix removed.
    """
    body = text.strip()
    spoken: str | None = None
    # Longest first, so "note to self" beats a configured bare "note".
    for phrase, kind in sorted(prefixes, key=lambda pair: -len(pair[0])):
        head = body[: len(phrase)].lower()
        rest = body[len(phrase) :]
        if head == phrase and (rest == "" or rest[0].isspace()):
            spoken = kind
            body = rest.strip()
            break
    folder = FOLDERS.get(audio.parent.name.lower())
    return (folder or spoken or "task"), body
