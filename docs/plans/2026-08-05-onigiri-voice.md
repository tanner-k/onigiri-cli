# Onigiri Voice Capture Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the gap between having a thought and it being tracked — speak into a microphone or drop an audio file, and the segments land as unfiled rows that `oni triage` already surfaces.

**Architecture:** One drain, two front doors. A dropped file and `oni capture` with no argument produce the same artifact in the same directory, so there is one code path. The pipeline is record → route → transcribe → segment → create, and each stage is a separate function so a wrong item can be attributed to a specific stage. The transcription backend is a **config command string** that writes JSON into a directory Onigiri owns, which is what makes a backend swap a config edit rather than a code change.

**Tech Stack:** Python 3.12+, stdlib only — `subprocess`, `shlex`, `shutil`, `json`, `tempfile`, `re`, `dataclasses`, `pathlib`, `tomllib`. **Zero new runtime dependencies.** `parakeet-mlx`, `whisper-cli`, and `ffmpeg` are external programs the user installs, not packages Onigiri depends on — exactly as `git` and `gh` already are.

**Spec:** `docs/spec.md` §§6, 9, 10, 14, 15.

**Prerequisite:** Core and routines are shipped. `config.py`, `keys.py`, `items.py`, `docs.py`, `links.py`, `query.py`, `cli.py` exist on disk and are the signatures this plan was written against.

## Global Constraints

- **Repo root:** the worktree at `/Users/tannerkunz/coding/onigiri/.claude/worktrees/voice-tracking-ui-plan-d5f967`. Every path below is relative to it.
- **Runtime dependencies: zero.** `[project.dependencies]` stays `[]`. Do not add `parakeet-mlx`, `openai-whisper`, `faster-whisper`, `pydub`, `soundfile`, or `numpy`. Every backend is a subprocess.
- **New modules:** `src/onigiri/transcribe.py`, `src/onigiri/segment.py`, `src/onigiri/capture.py`. 200–400 lines each, 800 hard maximum.
- **Import direction is one-way:** `segment` imports stdlib only. `transcribe` imports `config` and stdlib. `capture` imports `config`, `transcribe`, `segment`, `items`, `docs`, `links`, `keys`. Nothing imports `cli`.
- **The transcription contract is JSON written to a directory Onigiri creates**, never stdout and never a `.txt` beside the audio. The old claude-obsidian pipeline's `.txt` handoff worked only because two independent config keys happened to resolve to the same path; point `--output-dir` elsewhere and it failed silently with "produced no transcription." `transcribe()` passes `{outdir}` as a `tempfile.TemporaryDirectory` it owns, so the two keys cannot disagree.
- **`run_cmd` expands `~` on `argv[0]`.** Without it a config value like `~/.venvs/voice/bin/parakeet-mlx` raises an uncaught `FileNotFoundError`. This is a live bug in the pipeline being ported; do not port it forward.
- **`shell=False` throughout.** Substituted values go through `shlex.quote` before the template is `shlex.split`, so a path with spaces survives and a transcript can never reach a shell.
- **A capture is never lost.** Transcription failure or an empty transcript moves the audio to `failed/` and raises; the audio is **never deleted**, and `_move` never overwrites an existing file. A drain that writes zero items because every segment was too short is a success, not an error.
- **Nothing is written to the database before transcription succeeds.** A failed capture leaves the store byte-identical.
- **Do not split on pauses.** Spec §9.3 measured it: the largest token gaps are hesitations (3.52 s mid-sentence) while true task boundaries have the smallest gaps (0.48 s). Timestamps are carried on `Segment` because they cost one JSON key, but they do not drive splitting.
- **Voice captures use one key namespace, `INBOX`.** `items.create_item` with `parent_key=None` and no `project_slug` derives the slug from the title, so "wash the car" would mint a `WASH-THE-CAR` namespace per capture. Passing `project_slug="INBOX"` yields `INBOX-1`, `INBOX-2`, … and creates **no** project row — the slug is a key prefix, not an item. Spec §6's "no phantom rows polluting every project listing" is preserved.
- **The clock is injected, never frozen.** Every function that needs the time takes `at: str | None = None` and falls back to `keys.now()`. Do not add `freezegun` or `time-machine`.
- **No test runs a model, records audio, or opens a socket.** `transcribe()` takes an injectable `runner`; `capture()` takes an injectable `transcriber`; `record()` takes an injectable `runner`. Every test uses `tmp_path`.
- **Tests never write to the real `ONIGIRI_HOME`.** `tests/conftest.py` already forces it to `tmp_path` with an `autouse` fixture; do not defeat it.
- **Type hints on every function signature and every dataclass attribute.** Dataclasses are `frozen=True, slots=True`.
- **Coverage:** `--cov-fail-under=80`, currently 97%. No task may lower it.
- **Commits:** conventional commits (`feat:`, `fix:`, `test:`, `docs:`). No attribution trailer.

## File Structure

| File | Responsibility |
|---|---|
| `src/onigiri/segment.py` | **Create.** Split a transcript into candidate task strings. Pure, stdlib-only, no I/O. |
| `src/onigiri/transcribe.py` | **Create.** `Segment`/`Transcript` types, the four JSON readers, the config-string subprocess runner, backend availability. |
| `src/onigiri/capture.py` | **Create.** Routing, the drain, the recorder, and the moves to `done/`/`failed/`. The only module here that touches SQLite. |
| `src/onigiri/config.py` | **Modify.** Add the `Voice` settings dataclass and its `[voice]` parser. |
| `src/onigiri/cli.py` | **Modify.** Add `oni capture` and `oni doctor`. |
| `tests/test_segment.py` | **Create.** The 5-segment regression target and the edge cases the regex encodes. |
| `tests/test_transcribe.py` | **Create.** Reader shapes, `~` expansion, missing binary, timeout, the no-JSON error. |
| `tests/test_capture.py` | **Create.** Routing, landing, failure moves, idempotent re-drop. |
| `tests/fixtures/audio/sample.wav` | **Create.** The committed reference recording. |
| `tests/fixtures/audio/expected/sample.txt` | **Create.** The transcript it should produce. |
| `docs/voice.md` | **Create.** Setup, backends, config reference, failure table. |

---

### Task 1: The `[voice]` settings block

**Files:**
- Modify: `src/onigiri/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `config._typed`, `config.Settings` (existing).
- Produces: `config.Voice` frozen dataclass with fields `backend: str`, `transcribe: str`, `model: str`, `timeout: int`, `min_words: int`, `project: str`, `record: str`, `record_seconds: int`, `prefixes: tuple[tuple[str, str], ...]`. `config.Settings` gains `voice: Voice`. Module constant `config.VOICE_KINDS: tuple[str, ...] = ("task", "note", "goal", "event")`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_config.py`:

```python
def test_voice_defaults_when_absent(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[ntfy]\ntopic = 'x'\n", encoding="utf-8")
    voice = config.load(path).voice
    assert voice.backend == "parakeet"
    assert voice.project == "INBOX"
    assert voice.min_words == 3
    assert ("note to self", "note") in voice.prefixes


def test_voice_overrides_are_read(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[voice]\n"
        "backend = 'whisper-cpp'\n"
        "transcribe = 'whisper-cli -oj -of {out} -f {audio}'\n"
        "min_words = 5\n"
        "project = 'VOICE'\n",
        encoding="utf-8",
    )
    voice = config.load(path).voice
    assert voice.backend == "whisper-cpp"
    assert voice.transcribe == "whisper-cli -oj -of {out} -f {audio}"
    assert voice.min_words == 5
    assert voice.project == "VOICE"


def test_voice_prefixes_are_flattened_and_lowercased(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[voice.prefixes]\ntask = ['TODO', 'remind me to']\ngoal = ['goal']\n",
        encoding="utf-8",
    )
    assert config.load(path).voice.prefixes == (
        ("todo", "task"),
        ("remind me to", "task"),
        ("goal", "goal"),
    )


def test_voice_prefix_kind_must_be_known(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[voice.prefixes]\nepic = ['ship it']\n", encoding="utf-8")
    with pytest.raises(ValueError, match="epic"):
        config.load(path)


def test_voice_min_words_must_be_an_int(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[voice]\nmin_words = 'three'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="min_words must be int"):
        config.load(path)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_config.py -k voice -v`
Expected: FAIL with `AttributeError: 'Settings' object has no attribute 'voice'`

- [ ] **Step 3: Implement**

In `src/onigiri/config.py`, add after `DEFAULT_ICS_PORT`:

```python
DEFAULT_VOICE_BACKEND = "parakeet"
DEFAULT_VOICE_TRANSCRIBE = (
    "parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}"
)
DEFAULT_VOICE_MODEL = "mlx-community/parakeet-tdt-0.6b-v3"
DEFAULT_VOICE_TIMEOUT = 300
DEFAULT_VOICE_MIN_WORDS = 3
DEFAULT_VOICE_PROJECT = "INBOX"
DEFAULT_RECORD = (
    "ffmpeg -nostdin -f avfoundation -i :0 -ar 16000 -ac 1 -t {seconds} -y {audio}"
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
```

Add the dataclass **above** `Settings` — `Settings` refers to it in a default
factory, and defining it first keeps the file readable top to bottom:

```python
@dataclass(frozen=True, slots=True)
class Voice:
    """Voice capture settings.

    ``transcribe`` and ``record`` are command templates, not argv lists: a
    backend swap is a config edit, never a code change. ``{audio}``,
    ``{model}``, ``{outdir}``, ``{out}``, and ``{seconds}`` are substituted
    and shell-quoted before the string is split; nothing reaches a shell.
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
```

Add `voice` to `Settings` (as the last field, with a factory so the default is
built per instance):

```python
    ics_port: int = DEFAULT_ICS_PORT
    voice: Voice = field(default_factory=Voice)
```

Import `field` at the top: `from dataclasses import dataclass, field`.

Add the parser above `load`:

```python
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
        project=_typed(  # type: ignore[arg-type]
            table, "voice", "project", str, DEFAULT_VOICE_PROJECT, source),
        record=_typed(  # type: ignore[arg-type]
            table, "voice", "record", str, DEFAULT_RECORD, source),
        record_seconds=_typed(  # type: ignore[arg-type]
            table, "voice", "record_seconds", int, DEFAULT_RECORD_SECONDS, source),
        prefixes=_prefixes(table, source),
    )
```

In `load`, add `voice=_voice(raw, source),` as the last argument to the
`Settings(...)` constructor.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS, all tests including the pre-existing ones.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/config.py tests/test_config.py
git commit -m "feat(voice): read the [voice] settings block"
```

---

### Task 2: Segmentation

**Files:**
- Create: `src/onigiri/segment.py`
- Create: `tests/test_segment.py`
- Create: `tests/fixtures/audio/expected/sample.txt`

**Interfaces:**
- Consumes: nothing. Stdlib `re` only.
- Produces: `segment.segment(transcript: str, min_words: int = 3) -> tuple[str, ...]`.

The regex is ported verbatim from `claude-obsidian/scripts/tasks_audio.py:29-63`
(spec §12). It encodes three fixes that must not be re-derived, and each has a
test below: the `(?<!\d),(?!\d)` guard so `1,500` survives; leading-connective
stripping in a **loop**, because a comma before a connective strands `"and then"`
at the start of the *next* segment where the split regex cannot see it; and
`(?:\s+|$)` on the filler pattern so `"I need to"` collapses to empty and is
dropped by `min_words` instead of standing as an item.

- [ ] **Step 1: Write the fixture transcript**

Create `tests/fixtures/audio/expected/sample.txt`:

```
Hello, I am wanting to wash the car, mow the lawn, and then I need to email the recruiter.
I need to also renew the registration, pay the bills, and that's it.
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_segment.py`:

```python
"""The segmenter is the stage most likely to need tuning, so it is tested
against a recorded transcript rather than invented strings."""

from pathlib import Path

from onigiri.segment import segment

FIXTURE = Path(__file__).parent / "fixtures" / "audio" / "expected" / "sample.txt"


def test_recorded_sample_yields_five_items():
    assert segment(FIXTURE.read_text(encoding="utf-8")) == (
        "wash the car",
        "mow the lawn",
        "email the recruiter",
        "renew the registration",
        "pay the bills",
    )


def test_numbers_with_commas_are_not_split():
    assert segment("invoice them for 1,500 dollars") == ("invoice them for 1,500 dollars",)


def test_stacked_leading_fillers_are_peeled():
    # The comma boundary severs the comma before "and then", stranding it at the
    # head of the next segment where the split regex can no longer see it.
    assert segment("mow the lawn, and then I need to email the recruiter") == (
        "mow the lawn",
        "email the recruiter",
    )


def test_a_segment_that_is_entirely_filler_is_dropped():
    assert segment("I need to also file the taxes") == ("file the taxes",)


def test_fragments_under_min_words_are_dropped():
    assert segment("wash the car, ok, mow the lawn") == ("wash the car", "mow the lawn")


def test_min_words_is_honoured():
    assert segment("wash the car, sleep", min_words=4) == ()


def test_empty_transcript_yields_nothing():
    assert segment("") == ()
    assert segment("   \n  ") == ()
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `uv run pytest tests/test_segment.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'onigiri.segment'`

- [ ] **Step 4: Implement**

Create `src/onigiri/segment.py`:

```python
"""Split a transcript into candidate items.

Deliberately dumb, and isolated so it can be tuned against real speech. The
patterns are the starting baseline carried from the claude-obsidian pipeline
with its recorded test cases (spec §12), not gospel — if real memos segment
badly, tune the patterns before reaching for a model.

Splitting on pauses instead of punctuation was tested and is a regression
(spec §9.3): the largest token gaps are hesitations, while true task
boundaries have the smallest gaps, because a speaker lists tasks without
pausing between them.
"""

from __future__ import annotations

import re

# Sentence terminators, spoken connectives, and commas. The comma boundary turns
# "wash the car, mow the lawn" into two items; the `(?<!\d)...(?!\d)` guard keeps
# it from cutting numbers like "1,500". Cost: "email them about the cut, then
# follow up" also splits — acceptable, since captured items are usually one clause.
_SPLIT = re.compile(
    r"(?:[.!?]+\s+)|(?:\s+(?:and then|after that|also|next)\s+)|(?:(?<!\d),(?!\d)\s+)",
    re.IGNORECASE,
)

# `(?:\s+|$)` so a piece that is ENTIRELY filler collapses to "" and is dropped by
# the min_words check — splitting "I need to also file the taxes" on the "also"
# connective otherwise leaves "I need to" standing as an item.
#
# Leading connectives (and, then, and then, …) are here because the comma boundary
# in _SPLIT can sever a comma that precedes a connective, stranding "and then" at
# the head of the *next* piece where _SPLIT no longer sees it. The re-strip loop in
# segment() then peels a stacked "and then I need to …" one layer at a time.
_FILLER = re.compile(
    r"^(?:um|uh|so|okay|ok|well|and then|and|then|but|remind me to"
    r"|i need to|i have to|i want to|i am wanting to|i should)(?:\s+|$)",
    re.IGNORECASE,
)


def segment(transcript: str, min_words: int = 3) -> tuple[str, ...]:
    """Split a transcript into candidate item titles.

    Args:
        transcript: Raw text from a transcription backend.
        min_words: Pieces with fewer words than this are dropped.

    Returns:
        Cleaned candidate titles, in spoken order. Empty when nothing survives.
    """
    out: list[str] = []
    for piece in _SPLIT.split(transcript):
        text = " ".join((piece or "").split()).strip(" .,;:!?")
        while True:
            stripped = _FILLER.sub("", text)
            if stripped == text:
                break
            text = stripped
        if len(text.split()) >= min_words:
            out.append(text)
    return tuple(out)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_segment.py -v`
Expected: PASS, 7 tests.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/segment.py tests/test_segment.py tests/fixtures/audio/expected/sample.txt
git commit -m "feat(voice): segment a transcript into candidate items"
```

---

### Task 3: Transcription backends

**Files:**
- Create: `src/onigiri/transcribe.py`
- Create: `tests/test_transcribe.py`

**Interfaces:**
- Consumes: `config.Voice` (Task 1).
- Produces:
  - `transcribe.Segment(text: str, start: float, end: float, confidence: float | None = None)` — frozen.
  - `transcribe.Transcript(text: str, segments: tuple[Segment, ...] = (), language: str | None = None)` — frozen.
  - `transcribe.TranscribeError(Exception)`.
  - `transcribe.run_cmd(template: str, subs: Mapping[str, str], timeout: int) -> str`.
  - `transcribe.available(cmd: str) -> str | None`.
  - `transcribe.READERS: dict[str, Callable[[dict], Transcript]]` with keys `parakeet`, `openai-json`, `whisper-cpp`, `apple`.
  - `transcribe.transcribe(audio: Path, *, voice: config.Voice, runner=run_cmd) -> Transcript`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_transcribe.py`:

```python
"""No test here runs a model. `runner` is injected everywhere it matters."""

import json
import shlex
import sys
from pathlib import Path

import pytest

from onigiri import config, transcribe


def test_run_cmd_expands_a_tilde_in_argv0(tmp_path, monkeypatch):
    # The bug this guards: a config value like `~/.venvs/voice/bin/parakeet-mlx`
    # raised an uncaught FileNotFoundError because only the *arguments* were
    # expanded, never the program itself.
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    script = home / "bin" / "echoer"
    script.write_text("#!/bin/sh\necho ran\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    assert transcribe.run_cmd("~/bin/echoer", {}, 10).strip() == "ran"


def test_run_cmd_quotes_substitutions_with_spaces(tmp_path):
    target = tmp_path / "a file.txt"
    target.write_text("held\n", encoding="utf-8")
    out = transcribe.run_cmd("cat {audio}", {"audio": str(target)}, 10)
    assert out == "held\n"


def test_run_cmd_reports_a_missing_binary_actionably():
    with pytest.raises(transcribe.TranscribeError, match="not found"):
        transcribe.run_cmd("onigiri-no-such-binary {audio}", {"audio": "x"}, 10)


def test_run_cmd_reports_a_nonzero_exit_with_stderr():
    cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote('import sys; sys.stderr.write(\"boom\"); sys.exit(3)')}"
    with pytest.raises(transcribe.TranscribeError, match="exited 3.*boom"):
        transcribe.run_cmd(cmd, {}, 10)


def test_run_cmd_reports_a_timeout():
    cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote('import time; time.sleep(5)')}"
    with pytest.raises(transcribe.TranscribeError, match="timed out"):
        transcribe.run_cmd(cmd, {}, 1)


def test_run_cmd_rejects_an_empty_template():
    with pytest.raises(transcribe.TranscribeError, match="empty command"):
        transcribe.run_cmd("   ", {}, 10)


def test_available_finds_a_program_on_path():
    assert transcribe.available("sh -x {audio}") is not None


def test_available_returns_none_for_a_missing_program():
    assert transcribe.available("onigiri-no-such-binary") is None


def test_available_returns_none_for_an_empty_command():
    assert transcribe.available("") is None


def test_parakeet_reader():
    raw = {
        "text": "wash the car",
        "sentences": [
            {"text": " wash the car", "start": 1.0, "end": 2.5, "confidence": 0.98}
        ],
    }
    result = transcribe.READERS["parakeet"](raw)
    assert result.text == "wash the car"
    assert result.segments == (
        transcribe.Segment(text="wash the car", start=1.0, end=2.5, confidence=0.98),
    )


def test_openai_reader_carries_language():
    raw = {
        "text": "mow the lawn",
        "language": "en",
        "segments": [{"text": " mow the lawn", "start": 0.0, "end": 1.5}],
    }
    result = transcribe.READERS["openai-json"](raw)
    assert result.language == "en"
    assert result.segments[0].confidence is None


def test_whisper_cpp_reader_converts_milliseconds_to_seconds():
    raw = {
        "transcription": [
            {"offsets": {"from": 0, "to": 1500}, "text": " wash the car"},
            {"offsets": {"from": 1500, "to": 3000}, "text": " mow the lawn"},
        ]
    }
    result = transcribe.READERS["whisper-cpp"](raw)
    assert result.segments[1].start == 1.5
    assert result.text == "wash the car mow the lawn"


def test_apple_reader():
    raw = {"text": "pay the bills", "words": [
        {"text": "pay", "start": 0.0, "end": 0.3, "confidence": 0.9}]}
    result = transcribe.READERS["apple"](raw)
    assert result.text == "pay the bills"
    assert result.segments[0].confidence == 0.9


def _fake_runner(payload: dict):
    """A runner that writes ``payload`` as JSON into the {outdir} it is handed."""

    def runner(template: str, subs, timeout: int) -> str:
        Path(subs["outdir"], "result.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
        return ""

    return runner


def test_transcribe_reads_the_json_the_backend_wrote(tmp_path):
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    voice = config.Voice(backend="parakeet")
    result = transcribe.transcribe(
        audio, voice=voice,
        runner=_fake_runner({"text": "wash the car", "sentences": []}),
    )
    assert result.text == "wash the car"


def test_transcribe_rejects_an_unknown_backend(tmp_path):
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(transcribe.TranscribeError, match="unknown backend"):
        transcribe.transcribe(
            audio, voice=config.Voice(backend="nope"), runner=_fake_runner({})
        )


def test_transcribe_errors_when_the_backend_wrote_no_json(tmp_path):
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")

    def silent(template, subs, timeout):
        return ""

    with pytest.raises(transcribe.TranscribeError, match="produced no JSON"):
        transcribe.transcribe(audio, voice=config.Voice(), runner=silent)


def test_transcribe_errors_on_malformed_json(tmp_path):
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")

    def broken(template, subs, timeout):
        Path(subs["outdir"], "result.json").write_text("{not json", encoding="utf-8")
        return ""

    with pytest.raises(transcribe.TranscribeError, match="not valid JSON"):
        transcribe.transcribe(audio, voice=config.Voice(), runner=broken)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_transcribe.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'onigiri.transcribe'`

- [ ] **Step 3: Implement**

Create `src/onigiri/transcribe.py`:

```python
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_transcribe.py -v`
Expected: PASS, 17 tests.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/transcribe.py tests/test_transcribe.py
git commit -m "feat(voice): transcribe through a configured backend that writes JSON"
```

---

### Task 4: Routing

**Files:**
- Create: `src/onigiri/capture.py`
- Create: `tests/test_capture.py`

**Interfaces:**
- Consumes: `config.Voice` (Task 1).
- Produces:
  - `capture.FOLDERS: dict[str, str]` mapping directory name to capture kind.
  - `capture.route(audio: Path, text: str, *, prefixes: tuple[tuple[str, str], ...]) -> tuple[str, str]` returning `(kind, text_without_prefix)`.
  - `capture.CaptureError(Exception)`.

Later tasks add `capture.capture` and `capture.record` to this module.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_capture.py`:

```python
from pathlib import Path

import pytest

from onigiri import capture, config, links, query, transcribe

PREFIXES = config.DEFAULT_PREFIXES


def test_a_bare_transcript_routes_to_task(tmp_path):
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "wash the car", prefixes=PREFIXES) == (
        "task", "wash the car")


def test_a_spoken_prefix_routes_and_is_stripped(tmp_path):
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "note to self the API is flaky", prefixes=PREFIXES) == (
        "note", "the API is flaky")


def test_the_longest_matching_prefix_wins(tmp_path):
    audio = tmp_path / "memo.wav"
    prefixes = (("note", "task"), ("note to self", "note"))
    assert capture.route(audio, "note to self buy milk", prefixes=prefixes) == (
        "note", "buy milk")


def test_prefix_matching_is_case_insensitive(tmp_path):
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "TODO wash the car", prefixes=PREFIXES) == (
        "task", "wash the car")


def test_the_drop_folder_wins_over_the_spoken_prefix(tmp_path):
    # You chose the folder explicitly; the prefix may just be how you talk.
    folder = tmp_path / "inbox" / "goals"
    folder.mkdir(parents=True)
    audio = folder / "memo.wav"
    kind, text = capture.route(audio, "todo ship the release", prefixes=PREFIXES)
    assert kind == "goal"
    # The prefix is still stripped — it is filler either way.
    assert text == "ship the release"


def test_an_unrecognised_folder_falls_back_to_the_prefix(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir(parents=True)
    audio = folder / "memo.wav"
    assert capture.route(audio, "goal ship the release", prefixes=PREFIXES) == (
        "goal", "ship the release")


def test_a_prefix_that_is_the_whole_transcript_leaves_empty_text(tmp_path):
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "todo", prefixes=PREFIXES) == ("task", "")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_capture.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'onigiri.capture'`

- [ ] **Step 3: Implement**

Create `src/onigiri/capture.py`:

```python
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_capture.py -v`
Expected: PASS, 7 tests.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/capture.py tests/test_capture.py
git commit -m "feat(voice): route a capture by drop folder or spoken prefix"
```

---

### Task 5: The drain — capture into SQLite

**Files:**
- Modify: `src/onigiri/capture.py`
- Test: `tests/test_capture.py`

**Interfaces:**
- Consumes: `capture.route` (Task 4), `transcribe.transcribe` / `transcribe.TranscribeError` (Task 3), `segment.segment` (Task 2), `config.Voice` (Task 1), and the existing `items.create_item`, `docs.create_note`, `docs.create_goal`, `links.create_link`, `keys.now`.
- Produces:
  - `capture.Result(audio: Path, kind: str, note_slug: str, item_keys: tuple[str, ...], goal_slug: str | None, moved_to: Path)` — frozen.
  - `capture.capture(conn, audio, *, voice, actor="human", at=None, transcriber=transcribe.transcribe) -> Result`.

Landing rules, all from spec §9 and §6:

| Kind | What is created |
|---|---|
| `task` | One unfiled task per segment, in the `INBOX` key namespace. |
| `event` | Same, but each item carries `type="event"` so the calendar view can find it once a human adds a due date during triage. Spoken date parsing is **not** in scope. |
| `note` | The transcript note only. |
| `goal` | A goal titled from the first segment, bodied with the full transcript. |

Every kind creates the transcript note, and every created row is linked to it
with `note documents row`. The note is the record; the items are the handles.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_capture.py`:

The imports this needs (`pytest`, `links`, `query`, `transcribe`) are already
at the head of the file from Task 4.

```python
def _stub(text: str):
    """A transcriber that returns fixed text without running anything."""

    def transcriber(audio, *, voice, runner=None):
        return transcribe.Transcript(text=text)

    return transcriber


def _boom(message: str = "backend died"):
    def transcriber(audio, *, voice, runner=None):
        raise transcribe.TranscribeError(message)

    return transcriber


def _audio(tmp_path: Path, name: str = "memo.wav", folder: str = "inbox") -> Path:
    directory = tmp_path / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"RIFF")
    return path


def test_a_memo_becomes_unfiled_tasks_and_a_transcript_note(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), actor="voice",
        at="2026-08-05T09:00:00",
        transcriber=_stub("wash the car, mow the lawn"),
    )
    assert result.kind == "task"
    assert result.item_keys == ("INBOX-1", "INBOX-2")
    unfiled = query.unfiled(conn)
    assert [i.title for i in unfiled["items"]] == ["wash the car", "mow the lawn"]
    assert [i.parent_id for i in unfiled["items"]] == [None, None]
    notes = unfiled["notes"]
    assert len(notes) == 1
    assert notes[0].slug == result.note_slug
    assert notes[0].body == "wash the car, mow the lawn"
    assert notes[0].kind == "transcript"


def test_captured_items_are_linked_to_their_transcript(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"),
    )
    found = links.links_for(conn, result.note_slug, predicate="documents")
    assert len(found) == 1


def test_no_project_row_is_created_for_the_inbox_namespace(conn, tmp_path):
    audio = _audio(tmp_path)
    capture.capture(conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"))
    assert conn.execute("SELECT 1 FROM item WHERE key = 'INBOX'").fetchone() is None
    assert query.list_items(conn, kind="project") == []


def test_an_events_folder_stamps_the_item_type(conn, tmp_path):
    audio = _audio(tmp_path, folder="inbox/events")
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("dentist on Thursday"),
    )
    assert result.kind == "event"
    item = query.list_items(conn)[0]
    assert item.type == "event"
    assert item.due is None  # spoken dates are not parsed


def test_a_note_route_creates_only_the_note(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(),
        transcriber=_stub("note to self the API is flaky and slow"),
    )
    assert result.kind == "note"
    assert result.item_keys == ()
    assert query.list_items(conn) == []
    # The note body is the raw transcript, prefix included — it is the record
    # of what was said. Only titles and items get the routing word stripped.
    note = query.unfiled(conn)["notes"][0]
    assert note.body == "note to self the API is flaky and slow"
    assert note.title == "the API is flaky and slow"


def test_a_goal_route_creates_a_goal_titled_from_the_first_segment(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(),
        transcriber=_stub("goal ship the release, then take a week off"),
    )
    assert result.kind == "goal"
    assert result.goal_slug is not None
    goal = query.unfiled(conn)["goals"][0]
    assert goal.title == "ship the release"
    assert "take a week off" in goal.body


def test_the_audio_moves_to_done_on_success(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"))
    assert not audio.exists()
    assert result.moved_to == audio.parent / "done" / "memo.wav"
    assert result.moved_to.exists()


def test_a_transcription_failure_moves_the_audio_to_failed_and_writes_nothing(
    conn, tmp_path
):
    audio = _audio(tmp_path)
    with pytest.raises(capture.CaptureError, match="backend died"):
        capture.capture(conn, audio, voice=config.Voice(), transcriber=_boom())
    assert (audio.parent / "failed" / "memo.wav").exists()
    assert not audio.exists()
    assert query.list_items(conn) == []
    assert query.unfiled(conn)["notes"] == []


def test_an_empty_transcript_moves_to_failed(conn, tmp_path):
    audio = _audio(tmp_path)
    with pytest.raises(capture.CaptureError, match="no speech"):
        capture.capture(conn, audio, voice=config.Voice(), transcriber=_stub("   "))
    assert (audio.parent / "failed" / "memo.wav").exists()
    assert query.unfiled(conn)["notes"] == []


def test_every_segment_too_short_is_a_success_with_no_items(conn, tmp_path):
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("ok. sure. yes."))
    assert result.item_keys == ()
    assert result.moved_to.parent.name == "done"
    # The transcript is still kept — nothing spoken is ever lost.
    assert query.unfiled(conn)["notes"][0].body == "ok. sure. yes."


def test_moving_never_overwrites_an_earlier_capture(conn, tmp_path):
    first = _audio(tmp_path)
    capture.capture(conn, first, voice=config.Voice(), transcriber=_stub("wash the car"))
    second = _audio(tmp_path)  # same name, dropped again
    result = capture.capture(
        conn, second, voice=config.Voice(), transcriber=_stub("mow the lawn"))
    done = sorted(p.name for p in (tmp_path / "inbox" / "done").iterdir())
    assert done == ["memo-2.wav", "memo.wav"]
    assert result.moved_to.name == "memo-2.wav"


def test_a_missing_file_is_a_clear_error(conn, tmp_path):
    with pytest.raises(capture.CaptureError, match="no such file"):
        capture.capture(
            conn, tmp_path / "gone.wav", voice=config.Voice(),
            transcriber=_stub("x"),
        )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_capture.py -v`
Expected: FAIL with `AttributeError: module 'onigiri.capture' has no attribute 'capture'`

- [ ] **Step 3: Implement**

Add to `src/onigiri/capture.py` — extend the imports first:

```python
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from onigiri import config, docs, items, keys, links, segment, transcribe
```

Then append below `route`:

```python
#: Longest note title taken from a transcript before it is cut.
TITLE_CHARS = 60


@dataclass(frozen=True, slots=True)
class Result:
    """What one capture produced."""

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
        CaptureError: the file is missing, the backend failed, or the
            transcript held no speech.
    """
    audio = Path(audio)
    if not audio.is_file():
        raise CaptureError(f"{audio}: no such file")
    ts = at or keys.now()

    try:
        transcript = transcriber(audio, voice=voice)
        text = transcript.text.strip()
        if not text:
            raise transcribe.TranscribeError("no speech in the recording")
    except transcribe.TranscribeError as exc:
        kept = _move(audio, "failed")
        raise CaptureError(f"{audio.name}: {exc} — audio kept at {kept}") from exc

    kind, body = route(audio, text, prefixes=voice.prefixes)
    note = docs.create_note(
        conn,
        title=_note_title(body or text, audio),
        body=text,
        kind="transcript",
        actor=actor,
        at=ts,
    )

    item_keys: tuple[str, ...] = ()
    goal_slug: str | None = None
    pieces = segment.segment(body, voice.min_words)

    if kind in ("task", "event"):
        keys_out: list[str] = []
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
        goal = docs.create_goal(
            conn,
            title=pieces[0] if pieces else _note_title(body, audio),
            body=body,
            actor=actor,
            at=ts,
        )
        links.create_link(conn, note.slug, "documents", goal.slug, at=ts)
        goal_slug = goal.slug

    return Result(
        audio=audio,
        kind=kind,
        note_slug=note.slug,
        item_keys=item_keys,
        goal_slug=goal_slug,
        moved_to=_move(audio, "done"),
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_capture.py -v`
Expected: PASS, 19 tests.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest`
Expected: PASS, coverage at or above 80%.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/capture.py tests/test_capture.py
git commit -m "feat(voice): file a transcript as unfiled rows and a transcript note"
```

---

### Task 6: The microphone front door

**Files:**
- Modify: `src/onigiri/capture.py`
- Test: `tests/test_capture.py`

**Interfaces:**
- Consumes: `config.Voice.record`, `config.Voice.record_seconds`, `transcribe.run_cmd`.
- Produces: `capture.record(dest: Path, *, voice: config.Voice, runner=transcribe.run_cmd) -> Path`.

`ffmpeg` records until you press `q` or the `-t` guard fires, so a forgotten
session cannot fill the disk. The guard is the reason `record_seconds` exists.

**The nonzero-exit tolerance is deliberate, not sloppiness.** Interrupting
`ffmpeg` with Ctrl-C leaves a complete, playable file and an exit status of
255. Treating that as a failure would throw away a recording the user just
made — the one thing this whole module promises never to do. So a nonzero exit
with a non-empty file on disk is a success; a nonzero exit with no file is not.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_capture.py`:

```python
def test_record_writes_where_it_was_told(tmp_path):
    dest = tmp_path / "inbox" / "2026-08-05T09-00-00.wav"

    def runner(template, subs, timeout):
        Path(subs["audio"]).write_bytes(b"RIFFdata")
        return ""

    assert capture.record(dest, voice=config.Voice(), runner=runner) == dest
    assert dest.read_bytes() == b"RIFFdata"


def test_record_passes_the_runaway_guard_to_the_command(tmp_path):
    dest = tmp_path / "memo.wav"
    seen: dict[str, str] = {}

    def runner(template, subs, timeout):
        seen.update(subs)
        Path(subs["audio"]).write_bytes(b"RIFF")
        return ""

    capture.record(dest, voice=config.Voice(record_seconds=42), runner=runner)
    assert seen["seconds"] == "42"


def test_record_keeps_a_file_left_by_an_interrupted_ffmpeg(tmp_path):
    # Ctrl-C leaves a complete recording and exit status 255. Throwing that
    # away would lose a capture, which is the one thing this must never do.
    dest = tmp_path / "memo.wav"

    def runner(template, subs, timeout):
        Path(subs["audio"]).write_bytes(b"RIFFdata")
        raise transcribe.TranscribeError("ffmpeg exited 255: Exiting normally")

    assert capture.record(dest, voice=config.Voice(), runner=runner) == dest


def test_record_reports_a_failure_that_left_no_audio(tmp_path):
    dest = tmp_path / "memo.wav"

    def runner(template, subs, timeout):
        raise transcribe.TranscribeError("ffmpeg: not found")

    with pytest.raises(capture.CaptureError, match="not found"):
        capture.record(dest, voice=config.Voice(), runner=runner)


def test_record_reports_a_failure_that_left_an_empty_file(tmp_path):
    dest = tmp_path / "memo.wav"

    def runner(template, subs, timeout):
        Path(subs["audio"]).write_bytes(b"")
        raise transcribe.TranscribeError("ffmpeg exited 1: no audio device")

    with pytest.raises(capture.CaptureError, match="no audio device"):
        capture.record(dest, voice=config.Voice(), runner=runner)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_capture.py -k record -v`
Expected: FAIL with `AttributeError: module 'onigiri.capture' has no attribute 'record'`

- [ ] **Step 3: Implement**

Append to `src/onigiri/capture.py`:

```python
#: Grace on top of the runaway guard before the subprocess itself is killed.
RECORD_GRACE_S = 30


def record(
    dest: Path,
    *,
    voice: config.Voice,
    runner: Callable[..., str] = transcribe.run_cmd,
) -> Path:
    """Record from the microphone into ``dest``.

    Recording runs until you stop it, with ``record_seconds`` as a runaway
    guard so a forgotten session cannot fill the disk.

    A nonzero exit that still left audio on disk is treated as success:
    interrupting ``ffmpeg`` with Ctrl-C writes a complete file and returns 255,
    and discarding that would lose a recording the user just made.

    Raises:
        CaptureError: the recorder failed and left no usable audio.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        runner(
            voice.record,
            {"audio": str(dest), "seconds": str(voice.record_seconds)},
            voice.record_seconds + RECORD_GRACE_S,
        )
    except transcribe.TranscribeError as exc:
        if not (dest.exists() and dest.stat().st_size > 0):
            raise CaptureError(f"recording failed: {exc}") from exc
    return dest
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_capture.py -v`
Expected: PASS, 24 tests.

- [ ] **Step 5: Commit**

```bash
git add src/onigiri/capture.py tests/test_capture.py
git commit -m "feat(voice): record from the microphone into the drop zone"
```

---

### Task 7: `oni capture` and `oni doctor`

**Files:**
- Modify: `src/onigiri/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `capture.capture`, `capture.record`, `capture.CaptureError`, `transcribe.available`, `transcribe.READERS`, `config.load`, `config.db_path`, `config.config_path`.
- Produces: two new subcommands. `oni capture [FILE] [--json] [--actor A]` and `oni doctor [--json]`.

`oni capture` with no FILE records into `$ONIGIRI_HOME/inbox/<timestamp>.wav`
first, then drains it — same code path from there on.

`oni doctor` exists because a fresh clone should be told what to install rather
than handed a traceback (spec §9.2). It exits 1 when the configured
transcription backend is unavailable, so a launchd job can detect the condition.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cli.py`:

```python
def test_doctor_reports_a_missing_backend(home, capsys, monkeypatch):
    (home / "config.toml").write_text(
        "[voice]\ntranscribe = 'onigiri-no-such-binary {audio}'\n", encoding="utf-8"
    )
    assert run("doctor", "--json") == 1
    report = json.loads(capsys.readouterr().out)
    assert report["transcribe"]["available"] is False
    assert report["transcribe"]["backend"] == "parakeet"


def test_doctor_is_green_when_the_backend_resolves(home, capsys):
    (home / "config.toml").write_text(
        "[voice]\nbackend = 'whisper-cpp'\ntranscribe = 'sh {audio}'\n",
        encoding="utf-8",
    )
    assert run("doctor", "--json") == 0
    report = json.loads(capsys.readouterr().out)
    assert report["transcribe"]["available"] is True


def test_doctor_rejects_an_unknown_backend(home, capsys):
    (home / "config.toml").write_text(
        "[voice]\nbackend = 'nope'\n", encoding="utf-8")
    assert run("doctor", "--json") == 1
    assert json.loads(capsys.readouterr().out)["transcribe"]["known"] is False


def test_capture_files_a_dropped_file(home, capsys, monkeypatch):
    from onigiri import cli as cli_mod
    from onigiri import transcribe as transcribe_mod

    audio = home / "inbox" / "memo.wav"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"RIFF")

    # `_capture` passes `transcribe.transcribe` explicitly, so patching the
    # name on the module the CLI reads is what takes effect.
    monkeypatch.setattr(
        cli_mod.transcribe, "transcribe",
        lambda a, *, voice, runner=None: transcribe_mod.Transcript(
            text="wash the car, mow the lawn"),
    )

    assert run("capture", str(audio), "--json", "--actor", "agent:claude") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["item_keys"] == ["INBOX-1", "INBOX-2"]
    assert payload["kind"] == "task"


def test_capture_reports_a_missing_file_as_a_user_error(home, capsys):
    assert run("capture", str(home / "gone.wav")) == 2
    assert "no such file" in capsys.readouterr().err
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_cli.py -k "doctor or capture" -v`
Expected: FAIL with argparse exiting 2 on the unknown command `doctor`.

- [ ] **Step 3: Implement**

In `src/onigiri/cli.py`, extend the module imports to include `capture`,
`config`, and `transcribe`.

Add the subparsers inside `_build_parser`, beside `triage`:

```python
    cap = sub.add_parser(
        "capture", parents=[common],
        help="voice memo to unfiled rows; records from the mic with no FILE")
    cap.add_argument("file", nargs="?", help="audio file; omit to record")

    sub.add_parser("doctor", parents=[common],
                   help="what is installed, what is missing")
```

Add the helpers above `_dispatch`:

```python
def _doctor(as_json: bool) -> int:
    """Report what a voice capture would need and whether it is here."""
    settings = config.load()
    voice = settings.voice
    resolved = transcribe.available(voice.transcribe)
    known = voice.backend in transcribe.READERS
    report = {
        "home": str(config.home()),
        "database": str(config.db_path()),
        "config": str(config.config_path()),
        "transcribe": {
            "backend": voice.backend,
            "known": known,
            "command": voice.transcribe,
            "path": resolved,
            "available": resolved is not None,
        },
        "record": {
            "command": voice.record,
            "path": transcribe.available(voice.record),
            "available": transcribe.available(voice.record) is not None,
        },
    }
    if as_json:
        _emit(report, True, "")
    else:
        for label, block in (("transcribe", report["transcribe"]),
                             ("record", report["record"])):
            mark = "ok " if block["available"] else "MISSING"
            print(f"{mark} {label}: {block['path'] or block['command']}")
        if not known:
            print(f"MISSING backend: {voice.backend!r} is not a known reader")
    return 0 if (known and report["transcribe"]["available"]) else 1


def _capture(args, conn) -> int:
    voice = config.load().voice
    if args.file:
        audio = pathlib.Path(args.file)
    else:
        stamp = keys.now().replace(":", "-")
        audio = capture.record(
            config.home() / "inbox" / f"{stamp}.wav", voice=voice)
    result = capture.capture(
        conn, audio, voice=voice, actor=args.actor,
        transcriber=transcribe.transcribe,
    )
    _emit(
        _d(result),
        args.json,
        f"{result.kind}: {len(result.item_keys)} item(s), note {result.note_slug}",
    )
    return 0
```

Add the two cases to the `match args.cmd` block in `_dispatch`:

```python
        case "capture":
            return _capture(args, conn)
        case "doctor":
            return _doctor(args.json)
```

Add `capture.CaptureError` and `transcribe.TranscribeError` to the exception
tuple caught in `main()` so both exit 2 with `error: ...` rather than a
traceback.

`_d` cannot serialize `Result` as written. Its dataclass branch returns
`dataclasses.asdict(obj)` directly, and `asdict` deep-copies non-dataclass
values unchanged — so `Result`'s two `Path` fields arrive at `json.dumps` as
`PosixPath` and raise `TypeError`. Route the converted dict back through `_d`
so the walk reaches them, and stringify `Path` in the scalar branch:

```python
def _d(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        # Back through _d: asdict converts nested dataclasses but copies
        # everything else verbatim, so Path fields need the walk below.
        return _d(dataclasses.asdict(obj))
    if isinstance(obj, list):
        return [_d(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _d(v) for k, v in obj.items()}
    if isinstance(obj, pathlib.Path):
        return str(obj)
    return obj
```

Add a regression test for it in `tests/test_cli.py`:

```python
def test_d_stringifies_paths_inside_dataclasses():
    import dataclasses as dc
    import pathlib

    @dc.dataclass(frozen=True)
    class Holder:
        where: pathlib.Path

    assert cli._d(Holder(pathlib.Path("/tmp/x"))) == {"where": "/tmp/x"}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_cli.py -v`
Expected: PASS, including the pre-existing CLI tests.

- [ ] **Step 5: Run the whole suite**

Run: `uv run pytest`
Expected: PASS, coverage at or above 80%.

- [ ] **Step 6: Commit**

```bash
git add src/onigiri/cli.py tests/test_cli.py
git commit -m "feat(voice): add oni capture and oni doctor"
```

---

### Task 8: The committed fixture and the contract documentation

**Files:**
- Create: `tests/fixtures/audio/sample.wav`
- Create: `tests/fixtures/audio/README.md`
- Create: `docs/voice.md`
- Modify: `README.md`
- Modify: `CLAUDE.md`
- Modify: `.gitignore`

- [ ] **Step 1: Copy the reference recording**

```bash
mkdir -p tests/fixtures/audio
cp ~/claude-obsidian/tests/fixtures/audio/sample.wav tests/fixtures/audio/sample.wav
```

Verify it is the expected recording:

```bash
ls -l tests/fixtures/audio/sample.wav
```
Expected: about 1.1 MB.

- [ ] **Step 2: Write the fixture README**

Create `tests/fixtures/audio/README.md`:

```markdown
# Audio fixtures

`sample.wav` is the reference recording. It says:

> Hello, I am wanting to wash the car, mow the lawn, and then I need to email
> the recruiter. I need to also renew the registration, pay the bills, and
> that's it.

It must segment into exactly five items: `wash the car`, `mow the lawn`,
`email the recruiter`, `renew the registration`, `pay the bills`. That
assertion lives in `tests/test_segment.py` and runs from
`expected/sample.txt` — **no test reads the audio**, so the suite needs no
model and stays fast.

The audio is here for manual verification of the transcription stage, which
no automated test covers:

    oni capture tests/fixtures/audio/sample.wav --json

Drop your own recordings in this directory; everything except `sample.wav`,
this README, and `expected/` is gitignored, so personal memos never enter git.
```

- [ ] **Step 3: Add the gitignore rules**

Append to `.gitignore`:

```
# Personal recordings — the committed fixture and its transcript are the
# only audio in git.
tests/fixtures/audio/*
!tests/fixtures/audio/README.md
!tests/fixtures/audio/sample.wav
!tests/fixtures/audio/expected/
```

Verify the fixture is still tracked:

```bash
git check-ignore -v tests/fixtures/audio/sample.wav; echo "exit=$?"
```
Expected: `exit=1` (not ignored).

- [ ] **Step 4: Write the contract documentation**

Create `docs/voice.md`:

````markdown
# Voice capture

    oni capture memo.wav        # file a recording
    oni capture                 # record from the mic, then file it
    oni doctor                  # what is installed, what is missing

A capture becomes unfiled rows plus one note holding the full transcript.
`oni triage` surfaces all of it. Nothing spoken is ever discarded: the note is
written even when every segment was too short to become an item.

## Setup

Onigiri has no runtime dependencies and does not install a speech model. The
backend is a program you install; `oni doctor` tells you whether it is there.

    uv tool install parakeet-mlx          # default, Apple Silicon
    brew install ffmpeg                   # only for `oni capture` with no file

`ffmpeg` needs Microphone permission the first time, granted once in System
Settings → Privacy & Security → Microphone.

## Configuration

`~/.local/share/onigiri/config.toml` (or `$ONIGIRI_HOME/config.toml`):

```toml
[voice]
backend    = "parakeet"
transcribe = "parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}"
model      = "mlx-community/parakeet-tdt-0.6b-v3"
timeout    = 300
min_words  = 3
project    = "INBOX"

[voice.prefixes]
task = ["todo", "remind me to"]
note = ["note to self", "idea"]
goal = ["goal"]
```

`{audio}`, `{model}`, `{outdir}`, and `{out}` are substituted and shell-quoted;
nothing reaches a shell. **The backend must write JSON**, into `{outdir}` or to
`{out}.json`.

### Backends

| `backend` | Reads | Command |
|---|---|---|
| `parakeet` | `{"text", "sentences": [...]}` | `parakeet-mlx --model {model} --output-format json --output-dir {outdir} {audio}` |
| `whisper-cpp` | `{"transcription": [...]}` | `whisper-cli -m {model} -f {audio} -oj -of {out}` |
| `openai-json` | `{"text", "segments": [...]}` | `mlx_whisper --model {model} --output-format json --output-dir {outdir} {audio}` |
| `apple` | `{"text", "words": [...]}` | `speech-analyzer --json {audio}` |

`parakeet` is the default on measurement, not preference: 5.66 WER against
whisper-large-v3's 6.55 at roughly 13× real time, and — being a transducer — it
structurally cannot hallucinate text into leading silence, where an
encoder-decoder routinely invents it. `whisper-cpp` is the portable fallback for
non-Apple hardware. See `docs/spec.md` §9.1 for the full comparison.

## Routing

A capture becomes a task, a note, a goal, or an event. Two signals:

- **Drop folder** — `inbox/tasks/`, `inbox/notes/`, `inbox/goals/`, `inbox/events/`
- **Spoken prefix** — "todo …", "note to self …", "remind me to …"

The folder wins when both are present, because you chose it explicitly. A bare
`inbox/` routes by prefix; anything unrouted becomes a task.

An `event` is a task carrying `type = "event"`. Spoken dates are **not** parsed
— add the due date during triage. The `event` table is immutable telemetry and
is never an inbox.

## What can go wrong

| Condition | Behavior |
|---|---|
| Backend not installed | `oni doctor` names it and exits 1. `oni capture` exits 2 with the resolved path. |
| Backend exits non-zero | Audio moves to `failed/`, database untouched. |
| Backend writes no JSON | Audio moves to `failed/`, with the `{outdir}` it was given. |
| Empty transcript | Audio moves to `failed/`. Nothing is written. |
| Every segment under `min_words` | Audio moves to `done/`, transcript note kept, zero items. Not an error. |
| Same file dropped twice | Processed twice. `done/` keeps both, the second suffixed `-2`. |
| Recording interrupted with Ctrl-C | The partial file is kept and filed. |

Audio is never deleted, and a move never overwrites.
````

- [ ] **Step 5: Update the two indexes**

In `README.md`, replace the Status line:

```markdown
Core (schema + CLI), the test gate, the routines, and voice capture. The web UI
and charts are separate plans.
```

Add a section after "The test gate":

```markdown
## Voice

    oni capture memo.wav       # transcribe and file as unfiled rows
    oni capture                # record from the mic first
    oni doctor                 # what is installed, what is missing

Backends are config command strings, so swapping one is an edit, not a code
change. See [docs/voice.md](docs/voice.md).
```

In `CLAUDE.md`, add to the agent command list:

```
    oni capture memo.wav --json           voice memo → unfiled rows
    oni doctor --json                     what is installed, what is missing
```

- [ ] **Step 6: Verify the docs match the code**

```bash
uv run oni doctor
diff -q CLAUDE.md AGENTS.md
```
Expected: `doctor` prints one line per stage; `diff` is silent (AGENTS.md is a
symlink and CI asserts this).

- [ ] **Step 7: Run the whole suite**

Run: `uv run pytest`
Expected: PASS, coverage at or above 80%.

- [ ] **Step 8: Commit**

```bash
git add tests/fixtures/audio docs/voice.md README.md CLAUDE.md .gitignore
git commit -m "docs(voice): the capture contract, backends, and the reference fixture"
```

---

## Manual verification

The suite deliberately runs from transcripts, so the transcription stage itself
has no automated coverage. Exercise it once by hand, after installing a backend:

```bash
uv run oni doctor
uv run oni capture tests/fixtures/audio/sample.wav --json
uv run oni triage --json
```

Expect five unfiled tasks — `wash the car`, `mow the lawn`, `email the
recruiter`, `renew the registration`, `pay the bills` — one transcript note, and
`tests/fixtures/audio/done/sample.wav` on disk. Then confirm the note is
searchable:

```bash
uv run oni search "recruiter" --json
```

## Self-Review

**Spec coverage.** §9 pipeline: record (Task 6), route (Task 4), transcribe
(Task 3), segment (Task 2), create (Task 5). §9.1 backends: the four readers
and the default, Task 3 and Task 8. §9.2 no plugin protocol, `Transcript`
dataclass, `available()` with `expanduser`: Task 3. §9.3 keep the regex, do not
split on pauses: Task 2, with the reasoning in the module docstring. §9.4
routing: Task 4. §9.5 failure rules: Task 5, and the table in Task 8. §6 the
inbox is a state: Task 5 creates parentless tasks and untriaged notes. §10
zero-model default: Onigiri installs and runs with no backend present; `oni
doctor` reports the gap. §14 error boundaries: `TranscribeError` and
`CaptureError` both land as exit 2 with a message naming the file. §15 the
three invariants that belong to this plan — `segment()` reproduces five
segments, a `~` backend path resolves, a missing backend is actionable — are
tested in Tasks 2, 3, and 7.

**Not in this plan, deliberately.** Tagging (§9 "tag" stage) needs the `label`
table from §4.4, which ships as Task 1 of the web plan. Building a tagger now
would mean a tagger with no vocabulary and no meaningful test. Captures arrive
untagged and are filed through `oni triage` until then. The experiment log and
`--debug`/`--report` loop from the claude-obsidian Layer 3 design are also out:
they exist to A/B prompts, and there is no prompt here yet.

**Placeholder scan.** No TBDs. Every step carries the code or the exact command
and its expected output.

**Type consistency.** `config.Voice` field names are identical in Tasks 1, 3, 4,
5, 6, and 7. `transcribe.Transcript`/`Segment` field names match between the
readers (Task 3), the `_stub` helper (Task 5), and the CLI monkeypatch (Task 7).
`capture.Result` field names match between Task 5's definition, Task 5's tests,
and Task 7's `_d(result)` serialization. `route` returns `(kind, text)` in Tasks
4 and 5 alike.
