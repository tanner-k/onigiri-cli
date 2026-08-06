"""Audio in, :class:`Transcript` out — by way of a program the user installed.

Every backend worth having is a CLI that emits JSON; only the shape varies. So
there is no plugin protocol here, just a dict of four short readers (spec §9.2).
A plugin protocol would be one real implementation — "run a subprocess" —
wearing four hats. Promote to entry points only if a library-only backend ever
appears.

The contract is **JSON written into a directory Onigiri creates**. The pipeline
this was ported from handed off a `.txt` file beside the audio, which worked only
because two independent config keys happened to resolve to the same path; point
`--output-dir` elsewhere and it failed silently. Owning `{outdir}` here means the
two keys cannot disagree.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from onigiri import config


class TranscribeError(Exception):
    """A backend could not be run, or did not produce a readable transcript."""


@dataclass(frozen=True, slots=True)
class Segment:
    """One timed span of speech.

    ``confidence`` is carried because a low-confidence capture is a good
    candidate for review rather than a silently wrong item. Diarization and
    logprobs are not carried — single speaker, no need.
    """

    text: str
    start: float
    end: float
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class Transcript:
    """What a backend produced. Empty ``segments`` means text-only."""

    text: str
    segments: tuple[Segment, ...] = ()
    language: str | None = None


#: Slots whose value must land as its own argv element rather than being
#: interpolated into a larger one. A voice memo's filename is chosen by whoever
#: can drop a file in the inbox, so it is substituted the way
#: :func:`runner.build_argv` substitutes ``{target}``: swapped for a whole
#: token, never parsed.
STANDALONE_SLOTS = frozenset({"audio"})


def build_argv(template: str, subs: Mapping[str, str]) -> list[str]:
    """Split a command template, then swap placeholders element by element.

    Splitting **first** is the whole point. Interpolating into the string and
    splitting afterwards — which is what this used to do — has two failure
    modes that quoting does not close: one value's text gets scanned for
    another value's placeholder, so an audio path containing ``{model}`` comes
    back with the model spliced into it; and the result depends on the order of
    ``subs``, so ``{outdir}`` silently becomes ``<out>ir}`` when ``out`` is
    substituted first. Swapping whole elements makes both impossible, and a
    filename containing ``;`` or ``$()`` stays one inert argument.

    Args:
        template: Command line with ``{name}`` placeholders.
        subs: Values to substitute, by placeholder name.

    Returns:
        The argv to execute.

    Raises:
        TranscribeError: the template is empty, unparseable, or embeds a
            standalone-only slot inside a larger argument.
    """
    try:
        parts = shlex.split(template)
    except ValueError as exc:
        raise TranscribeError(
            f"command template {template!r} could not be parsed: {exc}"
        ) from exc
    if not parts:
        raise TranscribeError(f"empty command: {template!r}")

    for slot in STANDALONE_SLOTS:
        marker = "{" + slot + "}"
        if slot in subs and marker not in parts and any(marker in p for p in parts):
            raise TranscribeError(
                f"command template {template!r} embeds {marker} inside another"
                f" argument; it has to stand alone, because Onigiri substitutes"
                f" an argv element and does not interpolate strings"
            )

    argv: list[str] = []
    for part in parts:
        whole = next((k for k in subs if part == "{" + k + "}"), None)
        if whole is not None:
            argv.append(subs[whole])
            continue
        for key, value in subs.items():
            if key not in STANDALONE_SLOTS:
                part = part.replace("{" + key + "}", value)
        argv.append(part)
    return argv


def run_cmd(template: str, subs: Mapping[str, str], timeout: int) -> str:
    """Substitute a command template and run it, returning stdout.

    Raises:
        TranscribeError: unparseable or empty template, missing program,
            non-zero exit, or timeout. The message always names the program or
            the template.
    """
    argv = build_argv(template, subs)
    # Expand `~` on the program itself, not only on the arguments. Without this
    # a config value like `~/.venvs/voice/bin/parakeet-mlx` raises an uncaught
    # FileNotFoundError instead of running.
    argv[0] = os.path.expanduser(argv[0])
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise TranscribeError(
            f"{argv[0]}: not found — install it, or point [voice] at one you have"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise TranscribeError(f"{argv[0]}: timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise TranscribeError(
            f"{argv[0]} exited {proc.returncode}: {proc.stderr.strip()[:400]}"
        )
    return proc.stdout


def available(cmd: str) -> str | None:
    """Resolved path to a command template's program, or None if absent.

    A probe never raises: an unparseable template has no program to find, and
    ``oni doctor`` exists to report that rather than die of it.
    """
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return None
    if not argv:
        return None
    return shutil.which(os.path.expanduser(argv[0]))


def _read_parakeet(raw: dict) -> Transcript:
    """``{"text": ..., "sentences": [{text, start, end, confidence}]}``"""
    segments = tuple(
        Segment(
            text=str(s.get("text", "")).strip(),
            start=float(s.get("start", 0.0)),
            end=float(s.get("end", 0.0)),
            confidence=s.get("confidence"),
        )
        for s in raw.get("sentences", ())
    )
    return Transcript(text=str(raw.get("text", "")).strip(), segments=segments)


def _read_openai(raw: dict) -> Transcript:
    """mlx_whisper / openai: ``{"text": ..., "segments": [...], "language": ...}``"""
    segments = tuple(
        Segment(
            text=str(s.get("text", "")).strip(),
            start=float(s.get("start", 0.0)),
            end=float(s.get("end", 0.0)),
        )
        for s in raw.get("segments", ())
    )
    return Transcript(
        text=str(raw.get("text", "")).strip(),
        segments=segments,
        language=raw.get("language"),
    )


def _read_whisper_cpp(raw: dict) -> Transcript:
    """whisper.cpp: ``{"transcription": [{offsets: {from, to}, text}]}``, ms."""
    segments = tuple(
        Segment(
            text=str(t.get("text", "")).strip(),
            start=float(t.get("offsets", {}).get("from", 0)) / 1000.0,
            end=float(t.get("offsets", {}).get("to", 0)) / 1000.0,
        )
        for t in raw.get("transcription", ())
    )
    # whisper.cpp has no whole-transcript field; join the spans.
    return Transcript(
        text=" ".join(s.text for s in segments if s.text).strip(), segments=segments
    )


def _read_apple(raw: dict) -> Transcript:
    """Apple speech-analyzer: ``{"text": ..., "words": [{start, end, text, confidence}]}``"""
    segments = tuple(
        Segment(
            text=str(w.get("text", "")).strip(),
            start=float(w.get("start", 0.0)),
            end=float(w.get("end", 0.0)),
            confidence=w.get("confidence"),
        )
        for w in raw.get("words", ())
    )
    return Transcript(text=str(raw.get("text", "")).strip(), segments=segments)


READERS: dict[str, Callable[[dict], Transcript]] = {
    "parakeet": _read_parakeet,
    "openai-json": _read_openai,
    "whisper-cpp": _read_whisper_cpp,
    "apple": _read_apple,
}


def transcribe(
    audio: Path,
    *,
    voice: config.Voice,
    runner: Callable[[str, Mapping[str, str], int], str] = run_cmd,
) -> Transcript:
    """Run the configured backend over ``audio`` and read what it wrote.

    Raises:
        TranscribeError: unknown backend, the program failed, it wrote no JSON,
            or the JSON was malformed.
    """
    reader = READERS.get(voice.backend)
    if reader is None:
        raise TranscribeError(
            f"[voice].backend: unknown backend {voice.backend!r}; "
            f"expected one of {', '.join(sorted(READERS))}"
        )
    with tempfile.TemporaryDirectory(prefix="onigiri-asr-") as tmp:
        outdir = Path(tmp)
        runner(
            voice.transcribe,
            {
                "audio": str(audio),
                "model": os.path.expanduser(voice.model),
                "outdir": str(outdir),
                "out": str(outdir / audio.stem),
            },
            voice.timeout,
        )
        written = sorted(outdir.glob("*.json"))
        if not written:
            raise TranscribeError(
                f"{voice.backend}: produced no JSON in {outdir}. Does "
                f"[voice].transcribe write JSON to {{outdir}} or {{out}}?"
            )
        name = written[0].name
        try:
            raw = json.loads(written[0].read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise TranscribeError(
                f"{voice.backend}: {name} is not valid JSON: {exc}"
            ) from exc

    # The readers are deliberately dumb about shape — they are six lines each,
    # and a plugin protocol was rejected precisely so they could stay that way.
    # The guard belongs here, at the boundary: whatever an external program
    # wrote is untrusted, and a reader raising AttributeError would escape
    # `except TranscribeError` upstream and strand the audio in the inbox.
    if not isinstance(raw, dict):
        raise TranscribeError(
            f"{voice.backend}: {name} holds a JSON {type(raw).__name__},"
            f" expected an object"
        )
    try:
        return reader(raw)
    except (AttributeError, TypeError, ValueError, KeyError) as exc:
        raise TranscribeError(
            f"{voice.backend}: {name} is not shaped like {voice.backend}"
            f" output: {type(exc).__name__}: {exc}"
        ) from exc
