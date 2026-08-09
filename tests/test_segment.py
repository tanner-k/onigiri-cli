"""The segmenter is the stage most likely to need tuning, so it is tested
against a recorded transcript rather than invented strings."""

from __future__ import annotations

from pathlib import Path

from onigiri.segment import segment

FIXTURE = Path(__file__).parent / "fixtures" / "audio" / "expected" / "sample.txt"


def test_recorded_sample_yields_five_items() -> None:
    assert segment(FIXTURE.read_text(encoding="utf-8")) == (
        "wash the car",
        "mow the lawn",
        "email the recruiter",
        "renew the registration",
        "pay the bills",
    )


def test_numbers_with_commas_are_not_split() -> None:
    assert segment("invoice them for 1,500 dollars") == ("invoice them for 1,500 dollars",)


def test_stacked_leading_fillers_are_peeled() -> None:
    # The comma boundary severs the comma before "and then", stranding it at the
    # head of the next segment where the split regex can no longer see it.
    assert segment("mow the lawn, and then I need to email the recruiter") == (
        "mow the lawn",
        "email the recruiter",
    )


def test_a_segment_that_is_entirely_filler_is_dropped() -> None:
    assert segment("I need to also file the taxes") == ("file the taxes",)


def test_fragments_under_min_words_are_dropped() -> None:
    assert segment("wash the car, ok, mow the lawn") == ("wash the car", "mow the lawn")


def test_min_words_is_honoured() -> None:
    assert segment("wash the car, sleep", min_words=4) == ()


def test_empty_transcript_yields_nothing() -> None:
    assert segment("") == ()
    assert segment("   \n  ") == ()
