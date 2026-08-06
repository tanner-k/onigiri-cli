"""Voice memo to unfiled rows.

Two front doors — a file dropped by phone sync, and ``oni capture`` recording
from the microphone — produce the same artifact in the same directory, so there
is one drain. The stages are separate functions because a wrong item has to be
attributable to a specific stage.
"""

from __future__ import annotations

import contextlib
import signal
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from onigiri import config, docs, items, keys, links, segment, transcribe

#: Drop-folder name to capture kind. A bare `inbox/` routes by spoken prefix.
FOLDERS: dict[str, str] = {
    "tasks": "task",
    "notes": "note",
    "goals": "goal",
    "events": "event",
}


class CaptureError(Exception):
    """A capture could not be filed. The audio is always still on disk."""


#: What may follow a spoken routing prefix. Whitespace is the obvious case;
#: the punctuation matters because a real transcriber writes one. Parakeet
#: renders "note to self, buy milk" as "Note to self, buy milk" — with the
#: comma the speaker's pause implies — so a boundary of whitespace-only sent
#: every punctuated memo down the task path instead. The same characters are
#: stripped off the front of what remains, so the title does not open with a
#: dangling comma.
_AFTER_PREFIX = " \t\n,.:;—-"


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
        if head == phrase and (rest == "" or rest[0] in _AFTER_PREFIX):
            spoken = kind
            body = rest.lstrip(_AFTER_PREFIX).strip()
            break
    folder = FOLDERS.get(audio.parent.name.lower())
    return (folder or spoken or "task"), body


#: Longest note title taken from a transcript before it is cut.
TITLE_CHARS = 60


@dataclass(frozen=True, slots=True)
class Result:
    """What one capture produced.

    ``audio`` is where the recording came *from* and no longer exists by the
    time this is returned; ``moved_to`` is where it is now. Both are reported
    because the source path is what a drop-folder routing decision was made on.
    """

    audio: Path
    kind: str
    note_slug: str
    item_keys: tuple[str, ...]
    goal_slug: str | None
    moved_to: Path


def _move(audio: Path, folder: str) -> Path:
    """Move ``audio`` into a sibling folder without ever overwriting.

    Audio is never deleted, and a re-dropped file with a colliding name is
    parked beside its predecessor rather than on top of it.
    """
    destination = audio.parent / folder
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / audio.name
    n = 1
    while target.exists():
        n += 1
        target = destination / f"{audio.stem}-{n}{audio.suffix}"
    audio.rename(target)
    return target


def _note_title(text: str, audio: Path) -> str:
    """A scannable title for the transcript note."""
    head = " ".join(text.split())[:TITLE_CHARS].strip()
    return head or f"capture {audio.stem}"


def capture(
    conn: sqlite3.Connection,
    audio: Path,
    *,
    voice: config.Voice,
    actor: str = "human",
    at: str | None = None,
    transcriber: Callable[..., transcribe.Transcript] = transcribe.transcribe,
) -> Result:
    """Transcribe one recording and file what it said.

    Nothing is written to the database until transcription has succeeded, so a
    failed capture leaves the store byte-identical and the audio in ``failed/``.
    Row creation itself is not transactional (each call commits on its own),
    so a failure after the note is written can leave a partial set of rows —
    see the ``CaptureError`` raised in that case, which leaves the audio in
    place instead of moving it.

    Args:
        conn: Open connection.
        audio: The recording. Moved to ``done/`` or ``failed/`` before return.
        voice: Backend, segmentation, and routing settings.
        actor: Attribution for every event written.
        at: Injected clock.
        transcriber: Injected so no test needs a model.

    Returns:
        What was created, and where the audio ended up.

    Raises:
        CaptureError: the file is missing, the backend failed, the
            transcript held no speech, or row creation failed partway
            through (rows already committed are left for manual cleanup and
            the audio is left in its original location, not moved).
    """
    audio = Path(audio)
    if not audio.is_file():
        raise CaptureError(f"{audio}: no such file")
    ts = at or keys.now()
    # Hoisted above the try so a failure partway through the item loop below
    # still leaves an accurate count for the partial-write message — this is
    # the whole mitigation for capture not being transactional, so it has to
    # report what actually landed, not what would have landed on success.
    keys_out: list[str] = []

    try:
        transcript = transcriber(audio, voice=voice)
        text = transcript.text.strip()
        if not text:
            raise transcribe.TranscribeError("no speech in the recording")
    except transcribe.TranscribeError as exc:
        kept = _move(audio, "failed")
        raise CaptureError(f"{audio.name}: {exc} — audio kept at {kept}") from exc

    kind, body = route(audio, text, prefixes=voice.prefixes)

    note_slug: str | None = None
    try:
        note = docs.create_note(
            conn,
            title=_note_title(body or text, audio),
            body=text,
            kind="transcript",
            actor=actor,
            at=ts,
        )
        note_slug = note.slug

        item_keys: tuple[str, ...] = ()
        goal_slug: str | None = None
        pieces = segment.segment(body, voice.min_words)

        if kind in ("task", "event"):
            for piece in pieces:
                item = items.create_item(
                    conn,
                    kind="task",
                    title=piece,
                    project_slug=voice.project,
                    type="event" if kind == "event" else None,
                    actor=actor,
                    at=ts,
                )
                links.create_link(conn, note.slug, "documents", item.key, at=ts)
                keys_out.append(item.key)
            item_keys = tuple(keys_out)
        elif kind == "goal":
            # The note keeps the raw transcript (prefix included); every
            # created row — goal, task, event — gets the routing word
            # stripped, same as the titles above. Deliberate, not an
            # oversight.
            goal = docs.create_goal(
                conn,
                title=pieces[0] if pieces else _note_title(body, audio),
                body=body,
                actor=actor,
                at=ts,
            )
            links.create_link(conn, note.slug, "documents", goal.slug, at=ts)
            goal_slug = goal.slug
    except Exception as exc:
        # items/docs/links each commit internally, so a failure partway
        # through leaves some rows already written. There is no transaction
        # to roll back (that would mean restructuring the shared service
        # layer every caller funnels through), so the honest move is to
        # surface what happened rather than let the raw exception propagate.
        # The audio is deliberately left where it is, not moved to
        # `failed/` — this isn't a transcription failure, the transcript is
        # fine, and a human needs to reconcile the partial rows before the
        # file is safe to re-drop.
        if note_slug is None:
            # Nothing reached the store, so there is nothing to reconcile.
            raise CaptureError(
                f"{audio.name}: nothing was filed — {exc}. Audio left at {audio}."
            ) from exc
        raise CaptureError(
            f"{audio.name}: capture partially written (note {note_slug!r} and "
            f"{len(keys_out)} item(s) landed) — {exc}. Audio left at {audio} "
            f"pending manual cleanup of those rows."
        ) from exc

    return Result(
        audio=audio,
        kind=kind,
        note_slug=note.slug,
        item_keys=item_keys,
        goal_slug=goal_slug,
        moved_to=_move(audio, "done"),
    )


@contextlib.contextmanager
def _sigint_belongs_to_the_recorder() -> Iterator[None]:
    """Let Ctrl-C stop the recording without killing the capture.

    Ctrl-C reaches every process in the foreground group, so ``ffmpeg`` gets a
    SIGINT — which is what stops it, and what we want — and so does this
    process, where Python turns it into a ``KeyboardInterrupt``. Catching that
    around the recorder is not enough: the flag is set by a C-level handler and
    the exception surfaces at the next bytecode boundary, which in practice was
    *after* the recorder returned, inside the transcription subprocess. The
    recording was made and then thrown away with a traceback.

    So for the duration of the recording, SIGINT is ignored here and handled
    only by the recorder. The previous handler is always restored.

    Falls back to doing nothing off the main thread, where ``signal.signal``
    raises — only tests call it from there, and they inject a fake recorder.
    """
    try:
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


#: Grace on top of the runaway guard before the subprocess itself is killed.
RECORD_GRACE_S = 30


def record(
    dest: Path,
    *,
    voice: config.Voice,
    runner: Callable[..., str] = transcribe.run_cmd,
) -> Path:
    """Record from the microphone into ``dest``.

    Stop it with ``q`` or with Ctrl-C; ``record_seconds`` is a runaway guard so
    a forgotten session cannot fill the disk. Either way the recording so far
    is kept and filed — the two keys a person actually presses both have to
    mean "stop and use it", not "throw it away".

    Both arrive as failures and are treated as success when audio survived:
    Ctrl-C reaches ``ffmpeg`` as SIGINT, which finalises the file and exits
    255, and also reaches this process as ``KeyboardInterrupt``. Discarding
    either would lose a recording the user just made, which is the one thing
    this module promises never to do.

    Raises:
        CaptureError: the recorder failed and left no usable audio.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    with _sigint_belongs_to_the_recorder():
        try:
            runner(
                voice.record,
                {"audio": str(dest), "seconds": str(voice.record_seconds)},
                voice.record_seconds + RECORD_GRACE_S,
            )
        except (transcribe.TranscribeError, KeyboardInterrupt) as exc:
            # KeyboardInterrupt is a BaseException and needs naming explicitly.
            # It should not arrive here at all while the context manager is
            # active, but an injected runner in a test can still raise it.
            if not (dest.exists() and dest.stat().st_size > 0):
                raise CaptureError(f"recording failed: {exc}") from exc
    return dest
