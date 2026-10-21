import hashlib
import os
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from onigiri import cli, db
from onigiri.evaluation import (
    METHODS,
    Answer,
    Question,
    Row,
    answer,
    load_questions,
    run_cli,
    snapshot_home,
)

EXAMPLE = Path(__file__).resolve().parents[1] / "docs/eval/questions.example.toml"

VALID = 'id = "q1"\nproject = "AUTH"\ntext = "why?"\nexpect = ["AUTH-1"]\n'


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "questions.toml"
    path.write_text(body, encoding="utf-8")
    return path


def _table(**replace: str | None) -> str:
    """The VALID table with some lines replaced, or dropped when None."""
    lines = {line.split(" =")[0]: line for line in VALID.splitlines()}
    for key, line in replace.items():
        if line is None:
            lines.pop(key)
        else:
            lines[key] = line
    return "[[question]]\n" + "\n".join(lines.values()) + "\n"


def test_load_questions_parses_all_fields(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        '[[question]]\nid = "q1"\nproject = "AUTH"\ntext = "why sessions?"\n'
        'expect = ["AUTH-2", "session-notes"]\nlatest = "AUTH-9"\n'
        'decision = "use-jwt"\n\n'
        "[[question]]\n" + VALID.replace('"q1"', '"q2"'),
    )
    full, bare = load_questions(path)
    assert full == Question(
        id="q1",
        project="AUTH",
        text="why sessions?",
        expect=("AUTH-2", "session-notes"),
        latest="AUTH-9",
        decision="use-jwt",
    )
    assert bare == Question(
        id="q2", project="AUTH", text="why?", expect=("AUTH-1",),
        latest=None, decision=None,
    )
    assert isinstance(bare.expect, tuple)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (None, "PATH: No such file or directory"),
        ("# nothing here\n", "PATH: no \\[\\[question\\]\\] tables"),
        (
            _table(id=None),
            "question '\\?': id must be a non-blank string",
        ),
        (
            _table(id='id = "  "'),
            "question '  ': id must be a non-blank string",
        ),
        (
            _table(project=None),
            "question 'q1': project must be a non-blank string",
        ),
        (
            _table(project='project = ""'),
            "question 'q1': project must be a non-blank string",
        ),
        (
            _table(text=None),
            "question 'q1': text must be a non-blank string",
        ),
        (
            _table(text='text = " "'),
            "question 'q1': text must be a non-blank string",
        ),
        (
            _table(expect=None),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect="expect = []"),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect='expect = "AUTH-1"'),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table(expect='expect = ["AUTH-1", 2]'),
            "question 'q1': expect must be a non-empty list of strings",
        ),
        (
            _table() + "latest = 7\n",
            "question 'q1': latest must be a string",
        ),
        (
            _table() + "decision = true\n",
            "question 'q1': decision must be a string",
        ),
        (
            _table() + 'expected = ["AUTH-1"]\n',
            "question 'q1': unknown key 'expected'",
        ),
        (_table() + _table(), "question 'q1': duplicate id"),
    ],
)
def test_load_questions_rejects_each_problem(
    tmp_path: Path, body: str | None, message: str
) -> None:
    path = tmp_path / "questions.toml" if body is None else _write(tmp_path, body)
    with pytest.raises(ValueError, match=message.replace("PATH", re.escape(str(path)))):
        load_questions(path)


def test_load_questions_rejects_a_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=re.escape(f"{tmp_path}: Is a directory")):
        load_questions(tmp_path)


@pytest.mark.parametrize(
    ("raw", "cause"),
    [
        (b"[[question", tomllib.TOMLDecodeError),
        (b'[[question]]\nid = "\xff\xfe"\n', UnicodeDecodeError),
    ],
)
def test_load_questions_names_the_file_on_a_decode_error(
    tmp_path: Path, raw: bytes, cause: type[Exception]
) -> None:
    path = tmp_path / "questions.toml"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match=re.escape(f"{path}: ")) as caught:
        load_questions(path)
    assert isinstance(caught.value.__cause__, cause)


def test_example_file_loads() -> None:
    questions = load_questions(EXAMPLE)
    assert len(questions) == 2
    assert {q.project for q in questions} == {"AUTH"}


def _oni(*argv: str) -> None:
    assert cli.main(list(argv)) == 0, argv


def _seed() -> None:
    """AUTH (epic, story, task, a linked note, a decision), BILL, and an empty project."""
    _oni("add", "--kind", "project", "--title", "Auth", "--slug", "AUTH")
    _oni("add", "--kind", "project", "--title", "Billing", "--slug", "BILL")
    _oni("add", "--kind", "project", "--title", "Empty", "--slug", "EMPTY")
    _oni("add", "--kind", "epic", "--title", "v1", "--parent", "AUTH")
    _oni("add", "--kind", "story", "--title", "session expiry", "--parent", "AUTH-1")
    _oni("add", "--kind", "task", "--title", "wire expiry", "--parent", "AUTH-2")
    _oni("add", "--kind", "epic", "--title", "launch", "--parent", "BILL")
    _oni("add", "--kind", "story", "--title", "session billing", "--parent", "BILL-1")
    _oni("note", "new", "--title", "Rotation notes", "--body", "rotate tokens")
    _oni("link", "rotation-notes", "documents", "AUTH-2")
    _oni("memory", "record", "--project", "AUTH", "--kind", "decision",
         "--title", "Rotate refresh tokens", "--excerpt", "ship it", "--session", "S1")


def _freeze(tmp_path: Path) -> Path:
    snap = tmp_path / "snap.db"
    _oni("backup", str(snap))
    return snap


@pytest.fixture
def snapshot(tmp_path: Path) -> Path:
    """A frozen small store, taken with ``oni backup``."""
    _seed()
    return _freeze(tmp_path)


def _answer(snap: Path, method: str, question: Question) -> Answer:
    with snapshot_home(snap) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            return answer(conn, method, question)
        finally:
            conn.close()


def _idents(got: Answer) -> list[str]:
    return [row.ident for row in got.rows]


SESSION = Question(id="q1", project="AUTH", text="session", expect=("AUTH-2",))


def test_a_orders_search_then_next_then_context(snapshot: Path) -> None:
    got = _answer(snapshot, "A", SESSION)
    assert got.method == "A" and got.question == "q1"
    assert got.commands == (
        ("search", "session", "--json"),
        ("next", "--under", "AUTH", "--json"),
        ("context", "AUTH-3", "--json"),
    )
    assert got.rows == (
        Row("AUTH-2", "story"),
        Row("BILL-2", "story"),
        Row("AUTH-3", "task"),
        Row("AUTH", "project"),
        Row("AUTH-1", "epic"),
        Row("rotate-refresh-tokens", "note"),
    )
    assert got.chars > 0 and got.expansions is None


def test_d_includes_every_project_item_and_note(snapshot: Path) -> None:
    got = _answer(snapshot, "D", SESSION)
    assert got.commands == (("tree", "AUTH", "--json"),)
    assert got.rows[:4] == (
        Row("AUTH", "project"),
        Row("AUTH-1", "epic"),
        Row("AUTH-2", "story"),
        Row("AUTH-3", "task"),
    )
    assert set(got.rows[4:]) == {
        Row("rotation-notes", "note"),
        Row("rotate-refresh-tokens", "note"),
    }
    assert len(got.rows) == 6 and got.expansions is None


def test_d_includes_full_note_bodies(tmp_path: Path) -> None:
    _seed()
    _oni("note", "new", "--title", "Long", "--body", "x" * 20_000)
    _oni("link", "long", "documents", "AUTH-2")
    got = _answer(_freeze(tmp_path), "D", SESSION)
    assert Row("long", "note") in got.rows
    assert got.chars > 20_000


def test_recall_adds_live_memories_and_expands_when_needed(snapshot: Path) -> None:
    deep = Question(id="q1", project="AUTH", text="session expiry", expect=("AUTH-3",))
    got = _answer(snapshot, "recall", deep)
    assert got.commands == (
        ("recall", "session expiry", "--project", "AUTH", "--json"),
        ("memory", "ls", "--project", "AUTH", "--state", "live", "--json"),
        ("recall", "--expand", "AUTH-2", "--json"),
    )
    assert got.expansions == 1
    assert got.rows == (
        Row("AUTH-2", "story"),
        Row("AUTH-1", "epic"),
        Row("rotate-refresh-tokens", "note"),
        Row("AUTH-3", "task"),
        Row("rotation-notes", "note"),
    )

    direct = Question(id="q2", project="AUTH", text="session expiry", expect=("AUTH-2",))
    got = _answer(snapshot, "recall", direct)
    assert got.expansions == 0
    assert not any("--expand" in argv for argv in got.commands)


def test_recall_caps_expansions_at_five_and_reports_a_miss(tmp_path: Path) -> None:
    _seed()
    for n in range(6):
        _oni("add", "--kind", "story", "--title", f"session extra {n}", "--parent", "AUTH-1")
    miss = Question(id="q1", project="AUTH", text="session", expect=("NOPE-1",))
    got = _answer(_freeze(tmp_path), "recall", miss)
    expands = [argv for argv in got.commands if "--expand" in argv]
    assert len(expands) == 5
    assert got.expansions is None


def test_chars_sum_every_commands_stdout(snapshot: Path) -> None:
    for method in ("A", "recall"):
        got = _answer(snapshot, method, SESSION)
        with snapshot_home(snapshot):
            assert got.chars == sum(len(run_cli(list(argv))[1]) for argv in got.commands)


def test_answers_are_reproducible(snapshot: Path) -> None:
    for method in METHODS:
        assert _answer(snapshot, method, SESSION) == _answer(snapshot, method, SESSION)


def _recall_log_rows(path: Path) -> int:
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT count(*) FROM recall_log").fetchone()[0]


def test_run_leaves_snapshot_untouched(snapshot: Path) -> None:
    before = (hashlib.sha256(snapshot.read_bytes()).hexdigest(), _recall_log_rows(snapshot))
    for method in METHODS:
        _answer(snapshot, method, SESSION)
    with snapshot_home(snapshot) as home:
        conn = db.connect(home / "onigiri.db")
        try:
            answer(conn, "recall", SESSION)
            logged = conn.execute("SELECT count(*) FROM recall_log").fetchone()[0]
        finally:
            conn.close()
    assert logged > 0  # recall logs into the copy, as an agent's call would
    assert (hashlib.sha256(snapshot.read_bytes()).hexdigest(), _recall_log_rows(snapshot)) == before


def test_home_restored_after_failure(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = os.environ.get("ONIGIRI_HOME")

    def boom(argv: list[str]) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "main", boom)
    with pytest.raises(RuntimeError, match="boom"):
        _answer(snapshot, "A", SESSION)
    assert os.environ.get("ONIGIRI_HOME") == before


def test_home_unset_before_is_unset_after(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ONIGIRI_HOME")
    with snapshot_home(snapshot) as home:
        assert os.environ["ONIGIRI_HOME"] == str(home)
    assert "ONIGIRI_HOME" not in os.environ


def test_snapshot_home_rejects_a_missing_snapshot(tmp_path: Path) -> None:
    missing = tmp_path / "nope.db"
    before = os.environ.get("ONIGIRI_HOME")
    with pytest.raises(ValueError, match=re.escape(f"snapshot does not exist: {missing}")):
        with snapshot_home(missing):
            pass
    assert os.environ.get("ONIGIRI_HOME") == before


def test_methods_answer_on_empty_project(snapshot: Path) -> None:
    empty = Question(id="q1", project="EMPTY", text="session", expect=("AUTH-2",))
    a = _answer(snapshot, "A", empty)
    assert _idents(a) == ["AUTH-2", "BILL-2"]  # search is unscoped; nothing else
    assert a.commands == (
        ("search", "session", "--json"),
        ("next", "--under", "EMPTY", "--json"),
    )
    assert _idents(_answer(snapshot, "D", empty)) == ["EMPTY"]
    got = _answer(snapshot, "recall", empty)
    assert got.rows == () and got.expansions is None
    assert got.commands == (("recall", "session", "--project", "EMPTY", "--json"),)


def test_unknown_method_rejected(snapshot: Path) -> None:
    with pytest.raises(ValueError, match="unknown method 'Z'"):
        _answer(snapshot, "Z", SESSION)


def test_failed_command_names_method_question_and_exit_code(snapshot: Path) -> None:
    bad = Question(id="q9", project="NOPE", text="x", expect=("AUTH-1",))
    with pytest.raises(ValueError, match=re.escape("D q9: `oni tree NOPE --json` exited 2")):
        _answer(snapshot, "D", bad)
