"""No test here runs a model. `runner` is injected everywhere it matters."""

from __future__ import annotations

import json
import shlex
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from pytest import MonkeyPatch

from onigiri import config, transcribe

Runner = Callable[[str, Mapping[str, str], int], str]


def test_run_cmd_expands_a_tilde_in_argv0(tmp_path: Path, monkeypatch: MonkeyPatch) -> None:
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


def test_run_cmd_quotes_substitutions_with_spaces(tmp_path: Path) -> None:
    target = tmp_path / "a file.txt"
    target.write_text("held\n", encoding="utf-8")
    out = transcribe.run_cmd("cat {audio}", {"audio": str(target)}, 10)
    assert out == "held\n"


def test_run_cmd_reports_a_missing_binary_actionably() -> None:
    with pytest.raises(transcribe.TranscribeError, match="not found"):
        transcribe.run_cmd("onigiri-no-such-binary {audio}", {"audio": "x"}, 10)


def test_run_cmd_reports_a_nonzero_exit_with_stderr() -> None:
    cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote('import sys; sys.stderr.write(\"boom\"); sys.exit(3)')}"
    with pytest.raises(transcribe.TranscribeError, match="exited 3.*boom"):
        transcribe.run_cmd(cmd, {}, 10)


def test_run_cmd_reports_a_timeout() -> None:
    cmd = f"{shlex.quote(sys.executable)} -c {shlex.quote('import time; time.sleep(5)')}"
    with pytest.raises(transcribe.TranscribeError, match="timed out"):
        transcribe.run_cmd(cmd, {}, 1)


def test_run_cmd_rejects_an_empty_template() -> None:
    with pytest.raises(transcribe.TranscribeError, match="empty command"):
        transcribe.run_cmd("   ", {}, 10)


def test_available_finds_a_program_on_path() -> None:
    assert transcribe.available("sh -x {audio}") is not None


def test_available_returns_none_for_a_missing_program() -> None:
    assert transcribe.available("onigiri-no-such-binary") is None


def test_available_returns_none_for_an_empty_command() -> None:
    assert transcribe.available("") is None


def test_parakeet_reader() -> None:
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


def test_openai_reader_carries_language() -> None:
    raw = {
        "text": "mow the lawn",
        "language": "en",
        "segments": [{"text": " mow the lawn", "start": 0.0, "end": 1.5}],
    }
    result = transcribe.READERS["openai-json"](raw)
    assert result.language == "en"
    assert result.segments[0].confidence is None


def test_whisper_cpp_reader_converts_milliseconds_to_seconds() -> None:
    raw = {
        "transcription": [
            {"offsets": {"from": 0, "to": 1500}, "text": " wash the car"},
            {"offsets": {"from": 1500, "to": 3000}, "text": " mow the lawn"},
        ]
    }
    result = transcribe.READERS["whisper-cpp"](raw)
    assert result.segments[1].start == 1.5
    assert result.text == "wash the car mow the lawn"


def test_apple_reader() -> None:
    raw = {"text": "pay the bills", "words": [
        {"text": "pay", "start": 0.0, "end": 0.3, "confidence": 0.9}]}
    result = transcribe.READERS["apple"](raw)
    assert result.text == "pay the bills"
    assert result.segments[0].confidence == 0.9


def _fake_runner(payload: dict[str, Any]) -> Runner:
    """A runner that writes ``payload`` as JSON into the {outdir} it is handed."""

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["outdir"], "result.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )
        return ""

    return runner


def test_transcribe_reads_the_json_the_backend_wrote(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    voice = config.Voice(backend="parakeet")
    result = transcribe.transcribe(
        audio, voice=voice,
        runner=_fake_runner({"text": "wash the car", "sentences": []}),
    )
    assert result.text == "wash the car"


def test_transcribe_rejects_an_unknown_backend(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(transcribe.TranscribeError, match="unknown backend"):
        transcribe.transcribe(
            audio, voice=config.Voice(backend="nope"), runner=_fake_runner({})
        )


def test_transcribe_errors_when_the_backend_wrote_no_json(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")

    def silent(template: str, subs: dict[str, str], timeout: int) -> str:
        return ""

    with pytest.raises(transcribe.TranscribeError, match="produced no JSON"):
        transcribe.transcribe(audio, voice=config.Voice(), runner=silent)


def test_transcribe_errors_on_malformed_json(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")

    def broken(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["outdir"], "result.json").write_text("{not json", encoding="utf-8")
        return ""

    with pytest.raises(transcribe.TranscribeError, match="not valid JSON"):
        transcribe.transcribe(audio, voice=config.Voice(), runner=broken)


# --- Findings from the whole-branch review -----------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        [1, 2, 3],
        "hello",
        None,
        42,
    ],
)
def test_transcribe_rejects_json_that_is_not_an_object(
    tmp_path: Path, payload: object
) -> None:
    # Whatever an external program wrote is untrusted. A reader raising
    # AttributeError here would escape `except TranscribeError` upstream and
    # strand the audio in the inbox instead of moving it to failed/.
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(transcribe.TranscribeError, match="expected an object"):
        transcribe.transcribe(
            audio, voice=config.Voice(), runner=_fake_runner(payload)
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"sentences": "nope"},
        {"sentences": ["abc"]},
        {"sentences": [{"start": "zz", "end": 1.0}]},
        {"sentences": [None]},
    ],
)
def test_transcribe_reports_a_misshapen_payload_as_a_transcribe_error(
    tmp_path: Path, payload: dict
) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(transcribe.TranscribeError, match="not shaped like"):
        transcribe.transcribe(
            audio, voice=config.Voice(), runner=_fake_runner(payload)
        )


def test_run_cmd_reports_an_unparseable_template_by_name() -> None:
    # `oni doctor` exists to report a misconfiguration, so a stray quote must
    # not escape as a bare ValueError naming neither the file nor the key.
    with pytest.raises(transcribe.TranscribeError, match="could not be parsed"):
        transcribe.run_cmd("whisper-cli -f 'unclosed {audio}", {"audio": "x"}, 10)


def test_available_returns_none_for_an_unparseable_template() -> None:
    assert transcribe.available("whisper-cli 'unclosed") is None


def test_build_argv_does_not_reexpand_a_placeholder_inside_a_value() -> None:
    # Substituting into the string first let one value's text be scanned for
    # another value's placeholder.
    argv = transcribe.build_argv(
        "asr --model {model} {audio}",
        {"audio": "/inbox/{model}.wav", "model": "/models/m"},
    )
    assert argv == ["asr", "--model", "/models/m", "/inbox/{model}.wav"]


def test_build_argv_is_order_independent() -> None:
    # `{outdir}` used to become `<out>ir}` whenever `out` was substituted first.
    forward = transcribe.build_argv(
        "asr --output-dir {outdir} -of {out}", {"outdir": "/d", "out": "/d/memo"}
    )
    reverse = transcribe.build_argv(
        "asr --output-dir {outdir} -of {out}", {"out": "/d/memo", "outdir": "/d"}
    )
    assert forward == reverse == ["asr", "--output-dir", "/d", "-of", "/d/memo"]


def test_build_argv_keeps_shell_metacharacters_inert() -> None:
    # shell=False is the invariant; this is the test that would fail if a
    # future refactor reintroduced string interpolation into a shell.
    hostile = "/inbox/; rm -rf ~/$(whoami)`id`.wav"
    argv = transcribe.build_argv("asr {audio}", {"audio": hostile})
    assert argv == ["asr", hostile]


def test_build_argv_refuses_an_embedded_audio_slot() -> None:
    with pytest.raises(transcribe.TranscribeError, match="stand alone"):
        transcribe.build_argv("asr --file={audio}", {"audio": "/inbox/memo.wav"})


def test_build_argv_interpolates_the_slots_onigiri_generates() -> None:
    # outdir and out are paths this module made, so embedding them is fine.
    assert transcribe.build_argv(
        "asr --output-dir={outdir}", {"outdir": "/d"}
    ) == ["asr", "--output-dir=/d"]


def test_the_shape_guard_covers_every_reader_not_just_the_default(
    tmp_path: Path,
) -> None:
    audio = tmp_path / "memo.wav"
    audio.write_bytes(b"RIFF")
    with pytest.raises(transcribe.TranscribeError, match="not shaped like"):
        transcribe.transcribe(
            audio,
            voice=config.Voice(backend="whisper-cpp"),
            runner=_fake_runner({"transcription": [{"offsets": "nope", "text": "x"}]}),
        )


# --- Ground truth --------------------------------------------------------------

#: Real output from `parakeet-mlx --output-format json` on the committed
#: sample.wav, model mlx-community/parakeet-tdt-0.6b-v3, captured verbatim.
#: The reader below was originally written from a design document's prose
#: description of this shape, with no way to check it — the model was not
#: installed. This file is what closes that gap: it is not a hand-written
#: approximation of the payload, it is the payload.
REAL_PARAKEET = (
    Path(__file__).parent / "fixtures" / "audio" / "expected" / "sample.parakeet.json"
)


def test_the_parakeet_reader_handles_real_model_output() -> None:
    raw = json.loads(REAL_PARAKEET.read_text(encoding="utf-8"))
    result = transcribe.READERS["parakeet"](raw)

    assert result.text.startswith("Hello, I am wanting to wash the car")
    assert len(result.segments) == 2
    first = result.segments[0]
    assert first.text.startswith("Hello, I am wanting")
    assert first.start == 8.32
    assert first.end == 24.32
    assert first.confidence == 0.992


def test_real_output_carries_keys_the_reader_ignores() -> None:
    # Parakeet also emits `duration` and a per-token array. The reader takes
    # neither. This pins that ignoring them is deliberate — a future reader
    # that started raising on unknown keys would break against real output.
    raw = json.loads(REAL_PARAKEET.read_text(encoding="utf-8"))
    assert {"duration", "tokens"} <= set(raw["sentences"][0])
    assert transcribe.READERS["parakeet"](raw).segments[0].confidence == 0.992


def test_parakeet_emits_nothing_for_leading_silence() -> None:
    # The transducer property the backend was chosen for: the fixture has ~8s
    # of lead-in and Parakeet starts at 8.32s rather than inventing text there,
    # which is where Whisper's encoder-decoder routinely hallucinates.
    raw = json.loads(REAL_PARAKEET.read_text(encoding="utf-8"))
    assert transcribe.READERS["parakeet"](raw).segments[0].start > 8.0


def test_the_real_transcript_segments_into_the_documented_five_tasks() -> None:
    # The whole pipeline's contract, end to end from real model output:
    # tests/fixtures/audio/README.md promises these five.
    from onigiri.segment import segment

    raw = json.loads(REAL_PARAKEET.read_text(encoding="utf-8"))
    text = transcribe.READERS["parakeet"](raw).text
    assert segment(text) == (
        "wash the car",
        "mow the lawn",
        "email the recruiter",
        "renew the registration",
        "pay the bills",
    )
