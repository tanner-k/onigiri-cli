import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from onigiri import capture, config, items, links, query, transcribe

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


def _stub(text: str) -> Callable[..., transcribe.Transcript]:
    """A transcriber that returns fixed text without running anything."""

    def transcriber(
        audio: Path, *, voice: config.Voice, runner: object = None
    ) -> transcribe.Transcript:
        return transcribe.Transcript(text=text)

    return transcriber


def _boom(message: str = "backend died") -> Callable[..., transcribe.Transcript]:
    def transcriber(
        audio: Path, *, voice: config.Voice, runner: object = None
    ) -> transcribe.Transcript:
        raise transcribe.TranscribeError(message)

    return transcriber


def _audio(tmp_path: Path, name: str = "memo.wav", folder: str = "inbox") -> Path:
    directory = tmp_path / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"RIFF")
    return path


def test_a_memo_becomes_unfiled_tasks_and_a_transcript_note(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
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


def test_captured_items_are_linked_to_their_transcript(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"),
    )
    found = links.links_for(conn, result.note_slug, predicate="documents")
    assert len(found) == 1


def test_no_project_row_is_created_for_the_inbox_namespace(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    capture.capture(conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"))
    assert conn.execute("SELECT 1 FROM item WHERE key = 'INBOX'").fetchone() is None
    assert query.list_items(conn, kind="project") == []


def test_an_events_folder_stamps_the_item_type(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path, folder="inbox/events")
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("dentist on Thursday"),
    )
    assert result.kind == "event"
    item = query.list_items(conn)[0]
    assert item.type == "event"
    assert item.due is None  # spoken dates are not parsed


def test_a_note_route_creates_only_the_note(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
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


def test_the_audio_moves_to_done_on_success(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"))
    assert not audio.exists()
    assert result.moved_to == audio.parent / "done" / "memo.wav"
    assert result.moved_to.exists()


def test_a_transcription_failure_moves_the_audio_to_failed_and_writes_nothing(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    with pytest.raises(capture.CaptureError, match="backend died"):
        capture.capture(conn, audio, voice=config.Voice(), transcriber=_boom())
    assert (audio.parent / "failed" / "memo.wav").exists()
    assert not audio.exists()
    assert query.list_items(conn) == []
    assert query.unfiled(conn)["notes"] == []


def test_an_empty_transcript_moves_to_failed(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    with pytest.raises(capture.CaptureError, match="no speech"):
        capture.capture(conn, audio, voice=config.Voice(), transcriber=_stub("   "))
    assert (audio.parent / "failed" / "memo.wav").exists()
    assert query.unfiled(conn)["notes"] == []


def test_every_segment_too_short_is_a_success_with_no_items(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    audio = _audio(tmp_path)
    result = capture.capture(
        conn, audio, voice=config.Voice(), transcriber=_stub("ok. sure. yes."))
    assert result.item_keys == ()
    assert result.moved_to.parent.name == "done"
    # The transcript is still kept — nothing spoken is ever lost.
    assert query.unfiled(conn)["notes"][0].body == "ok. sure. yes."


def test_moving_never_overwrites_an_earlier_capture(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    first = _audio(tmp_path)
    capture.capture(conn, first, voice=config.Voice(), transcriber=_stub("wash the car"))
    second = _audio(tmp_path)  # same name, dropped again
    result = capture.capture(
        conn, second, voice=config.Voice(), transcriber=_stub("mow the lawn"))
    done = sorted(p.name for p in (tmp_path / "inbox" / "done").iterdir())
    assert done == ["memo-2.wav", "memo.wav"]
    assert result.moved_to.name == "memo-2.wav"


def test_a_missing_file_is_a_clear_error(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    with pytest.raises(capture.CaptureError, match="no such file"):
        capture.capture(
            conn, tmp_path / "gone.wav", voice=config.Voice(),
            transcriber=_stub("x"),
        )


def test_a_partial_write_is_reported_and_leaves_the_audio_in_place(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fails on the *third* of four segments, so two items land before the
    error — pinning that the reported count is what actually committed, not
    the permanently-zero count `item_keys` held before the fix (it was only
    assigned after the loop finished, so an exception mid-loop left it `()`)."""
    audio = _audio(tmp_path)
    real_create_item = items.create_item
    calls = {"n": 0}

    def flaky_create_item(*args: object, **kwargs: object) -> items.Item:
        calls["n"] += 1
        if calls["n"] == 3:
            raise sqlite3.IntegrityError("boom")
        return real_create_item(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(items, "create_item", flaky_create_item)

    with pytest.raises(capture.CaptureError, match="memo.wav") as excinfo:
        capture.capture(
            conn, audio, voice=config.Voice(),
            transcriber=_stub(
                "wash the car, mow the lawn, walk the dog, feed the cat"
            ),
        )
    assert "partial" in str(excinfo.value)
    assert "2 item(s) landed" in str(excinfo.value)

    # Not moved to done/ or failed/ — a human has to reconcile the rows first.
    assert audio.exists()
    assert audio.parent == tmp_path / "inbox"
    assert not (tmp_path / "inbox" / "done").exists()
    assert not (tmp_path / "inbox" / "failed").exists()

    # The first two items and the transcript note already committed and stay put.
    assert [i.title for i in query.list_items(conn)] == [
        "wash the car", "mow the lawn",
    ]
    notes = query.unfiled(conn)["notes"]
    assert len(notes) == 1
    assert notes[0].body == "wash the car, mow the lawn, walk the dog, feed the cat"


def test_a_goal_route_creates_a_goal_titled_from_the_first_segment(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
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
    # Rows get the routing prefix stripped; the note keeps the raw transcript.
    assert not goal.body.startswith("goal ")
    note = query.unfiled(conn)["notes"][0]
    assert note.body.startswith("goal ")


def test_record_writes_where_it_was_told(tmp_path: Path) -> None:
    dest = tmp_path / "inbox" / "2026-08-05T09-00-00.wav"

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["audio"]).write_bytes(b"RIFFdata")
        return ""

    assert capture.record(dest, voice=config.Voice(), runner=runner) == dest
    assert dest.read_bytes() == b"RIFFdata"


def test_record_passes_the_runaway_guard_to_the_command(tmp_path: Path) -> None:
    dest = tmp_path / "memo.wav"
    seen: dict[str, str] = {}

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        seen.update(subs)
        Path(subs["audio"]).write_bytes(b"RIFF")
        return ""

    capture.record(dest, voice=config.Voice(record_seconds=42), runner=runner)
    assert seen["seconds"] == "42"


def test_record_keeps_a_file_left_by_an_interrupted_ffmpeg(tmp_path: Path) -> None:
    # Ctrl-C leaves a complete recording and exit status 255. Throwing that
    # away would lose a capture, which is the one thing this must never do.
    dest = tmp_path / "memo.wav"

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["audio"]).write_bytes(b"RIFFdata")
        raise transcribe.TranscribeError("ffmpeg exited 255: Exiting normally")

    assert capture.record(dest, voice=config.Voice(), runner=runner) == dest


def test_record_reports_a_failure_that_left_no_audio(tmp_path: Path) -> None:
    dest = tmp_path / "memo.wav"

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        raise transcribe.TranscribeError("ffmpeg: not found")

    with pytest.raises(capture.CaptureError, match="not found"):
        capture.record(dest, voice=config.Voice(), runner=runner)


def test_record_reports_a_failure_that_left_an_empty_file(tmp_path: Path) -> None:
    dest = tmp_path / "memo.wav"

    def runner(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["audio"]).write_bytes(b"")
        raise transcribe.TranscribeError("ffmpeg exited 1: no audio device")

    with pytest.raises(capture.CaptureError, match="no audio device"):
        capture.record(dest, voice=config.Voice(), runner=runner)


# --- Findings from the whole-branch review -----------------------------------


def test_a_misshapen_backend_payload_moves_the_audio_to_failed(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    # Before the boundary guard, a reader raising AttributeError escaped
    # `except TranscribeError` here and stranded the audio in the inbox.
    audio = _audio(tmp_path)

    def bad_json(a: Path, *, voice: config.Voice, runner: object = None) -> None:
        Path(tmp_path, "out.json").write_text("[1,2,3]", encoding="utf-8")
        raise transcribe.TranscribeError("memo.json holds a JSON list")

    with pytest.raises(capture.CaptureError):
        capture.capture(conn, audio, voice=config.Voice(), transcriber=bad_json)
    assert (audio.parent / "failed" / "memo.wav").exists()
    assert query.list_items(conn) == []


def test_a_second_capture_reuses_the_namespace_without_colliding(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    # The bug config._project now prevents: a namespace keys.next_key cannot
    # scan issues the same key twice, so capture two fails on item.key.
    first = _audio(tmp_path, name="one.wav")
    capture.capture(conn, first, voice=config.Voice(), transcriber=_stub("wash the car"))
    second = _audio(tmp_path, name="two.wav")
    result = capture.capture(
        conn, second, voice=config.Voice(), transcriber=_stub("mow the lawn"))
    assert result.item_keys == ("INBOX-2",)


def test_a_failure_before_any_row_lands_does_not_claim_a_partial_write(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = _audio(tmp_path)

    def boom(*args: object, **kwargs: object) -> None:
        raise sqlite3.IntegrityError("no such table: note")

    monkeypatch.setattr(capture.docs, "create_note", boom)
    with pytest.raises(capture.CaptureError, match="nothing was filed") as caught:
        capture.capture(
            conn, audio, voice=config.Voice(), transcriber=_stub("wash the car"))
    assert "partially written" not in str(caught.value)
    assert audio.exists()


def test_ctrl_c_during_recording_keeps_what_was_captured(tmp_path: Path) -> None:
    """Ctrl-C must mean "stop and file it", not "throw it away".

    It arrives here as KeyboardInterrupt, which is a BaseException — so
    `except Exception` does not catch it and the whole capture died with a
    traceback, leaving the audio in the drop folder unfiled.
    """
    dest = tmp_path / "memo.wav"

    def interrupted(template: str, subs: dict[str, str], timeout: int) -> str:
        Path(subs["audio"]).write_bytes(b"RIFFdata")
        raise KeyboardInterrupt

    assert capture.record(dest, voice=config.Voice(), runner=interrupted) == dest
    assert dest.read_bytes() == b"RIFFdata"


def test_ctrl_c_before_any_audio_is_still_an_error(tmp_path: Path) -> None:
    dest = tmp_path / "memo.wav"

    def interrupted(template: str, subs: dict[str, str], timeout: int) -> str:
        raise KeyboardInterrupt

    with pytest.raises(capture.CaptureError, match="recording failed"):
        capture.record(dest, voice=config.Voice(), runner=interrupted)


def test_sigint_is_the_recorders_during_a_recording() -> None:
    """Ctrl-C must stop the recorder without killing the capture.

    Catching KeyboardInterrupt around the recorder was not enough: the flag is
    set by a C-level handler and the exception surfaces at the next bytecode
    boundary, which in practice was after the recorder returned, inside the
    transcription subprocess — so the recording was made and then discarded
    with a traceback.
    """
    import signal

    before = signal.getsignal(signal.SIGINT)
    with capture._sigint_belongs_to_the_recorder():
        assert signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    assert signal.getsignal(signal.SIGINT) is before


def test_the_sigint_handler_is_restored_after_a_failure() -> None:
    import signal

    before = signal.getsignal(signal.SIGINT)
    with pytest.raises(RuntimeError):
        with capture._sigint_belongs_to_the_recorder():
            raise RuntimeError("boom")
    assert signal.getsignal(signal.SIGINT) is before


@pytest.mark.parametrize(
    ("transcript", "kind", "body"),
    [
        # What a real transcriber produces: capitalised, with the comma the
        # speaker's pause implies. A whitespace-only boundary sent every one
        # of these down the task path.
        ("Note to self, I am wanting to build a planner.", "note",
         "I am wanting to build a planner."),
        ("Note to self: the API is flaky.", "note", "the API is flaky."),
        ("Todo, wash the car.", "task", "wash the car."),
        ("Goal — ship the release.", "goal", "ship the release."),
        # Still works unpunctuated.
        ("note to self the API is flaky", "note", "the API is flaky"),
    ],
)
def test_a_punctuated_spoken_prefix_still_routes(
    tmp_path: Path, transcript: str, kind: str, body: str
) -> None:
    audio = tmp_path / "memo.wav"
    assert capture.route(audio, transcript, prefixes=PREFIXES) == (kind, body)


def test_punctuation_does_not_loosen_the_word_boundary(tmp_path: Path) -> None:
    # "Notebook" must not match a "note"-style prefix just because the looser
    # boundary now admits punctuation.
    audio = tmp_path / "memo.wav"
    kind, body = capture.route(
        audio, "Notebook shopping, and a new desk.", prefixes=PREFIXES
    )
    assert kind == "task"
    assert body == "Notebook shopping, and a new desk."


def test_a_prefix_followed_only_by_punctuation_leaves_empty_text(
    tmp_path: Path,
) -> None:
    assert capture.route(tmp_path / "m.wav", "Note to self.", prefixes=PREFIXES) == (
        "note", "",
    )
