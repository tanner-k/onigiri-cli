from pathlib import Path

import pytest

from onigiri import capture, config, links, query, transcribe

PREFIXES = config.DEFAULT_PREFIXES


def test_a_bare_transcript_routes_to_task(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "wash the car", prefixes=PREFIXES) == (
        "task", "wash the car")


def test_a_spoken_prefix_routes_and_is_stripped(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "note to self the API is flaky", prefixes=PREFIXES) == (
        "note", "the API is flaky")


def test_the_longest_matching_prefix_wins(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    prefixes = (("note", "task"), ("note to self", "note"))
    assert capture.route(audio, "note to self buy milk", prefixes=prefixes) == (
        "note", "buy milk")


def test_prefix_matching_is_case_insensitive(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "TODO wash the car", prefixes=PREFIXES) == (
        "task", "wash the car")


def test_the_drop_folder_wins_over_the_spoken_prefix(tmp_path: Path) -> None:
    # You chose the folder explicitly; the prefix may just be how you talk.
    folder = tmp_path / "inbox" / "goals"
    folder.mkdir(parents=True)
    audio = folder / "memo.wav"
    kind, text = capture.route(audio, "todo ship the release", prefixes=PREFIXES)
    assert kind == "goal"
    # The prefix is still stripped — it is filler either way.
    assert text == "ship the release"


def test_an_unrecognised_folder_falls_back_to_the_prefix(tmp_path: Path) -> None:
    folder = tmp_path / "inbox"
    folder.mkdir(parents=True)
    audio = folder / "memo.wav"
    assert capture.route(audio, "goal ship the release", prefixes=PREFIXES) == (
        "goal", "ship the release")


def test_a_prefix_that_is_the_whole_transcript_leaves_empty_text(tmp_path: Path) -> None:
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "todo", prefixes=PREFIXES) == ("task", "")


def test_a_prefix_does_not_match_inside_a_longer_word(tmp_path: Path) -> None:
    # The word-boundary guard ensures "todo" does not match in "todoist".
    # Without the `rest[0].isspace()` check, a naive `startswith` would match.
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, "todoist is down", prefixes=PREFIXES) == (
        "task", "todoist is down")
