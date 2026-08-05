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


def run_cmd(template: str, subs: Mapping[str, str], timeout: int) -> str:
    """Format a command template and run it, returning stdout.

    Substituted values are shell-quoted before the string is split, so a path
    with spaces survives and nothing reaches a shell (``shell=False``).

    Raises:
        TranscribeError: empty template, missing program, non-zero exit, or
            timeout. The message always names the program.
    """
    formatted = template
    for key, value in subs.items():
        formatted = formatted.replace("{" + key + "}", shlex.quote(value))
    argv = shlex.split(formatted)
    if not argv:
        raise TranscribeError(f"empty command: {template!r}")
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
    """Resolved path to a command template's program, or None if absent."""
    argv = shlex.split(cmd)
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
        try:
            raw = json.loads(written[0].read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise TranscribeError(
                f"{voice.backend}: {written[0].name} is not valid JSON: {exc}"
            ) from exc
    return reader(raw)
